from contextlib import closing
from datetime import datetime
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import time
import uuid
import _winapi

import s23_guard as g

d = Path(os.environ["KAIGE_RUN_ROOT"]).resolve(strict=True)
logs = d / "06-日志与原始输出"
db = g.checked_db(g.APPROVED_DB)
prod = d.parents[1] / "02-数据库" / "REDACTED_PRODUCTION.db"
config = g.APP.parent.parent / "config" / "auth_config.json"
expected_main = "REDACTED_PRODUCTION_SHA256"


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def state(path):
    st = path.stat()
    return dict(bytes=st.st_size, mtime_ns=st.st_mtime_ns, sha256=digest(path))


def source_state():
    return {p.name: state(p) for p in (prod, Path(str(prod)+"-wal"), Path(str(prod)+"-shm")) if p.exists()}


def save(path, obj):
    with path.open("x",encoding="utf-8") as f:
        json.dump(obj,f,ensure_ascii=False,indent=2)


def within():
    if not g.START <= datetime.now(g.CST) < g.END:
        raise RuntimeError("Outside approved test window")


def listeners():
    result = subprocess.run(["powershell.exe","-NoProfile","-Command",
        "Get-NetTCPConnection -LocalPort 18767 -State Listen -ErrorAction SilentlyContinue | Select-Object LocalAddress,LocalPort,OwningProcess | ConvertTo-Json -Compress"],
        capture_output=True,text=True,timeout=12)
    raw = result.stdout.strip()
    value=json.loads(raw) if raw else []
    return [value] if isinstance(value,dict) else value


def request(method,path,body=None,token=None):
    c=http.client.HTTPConnection("127.0.0.1",18767,timeout=3)
    hdr={"Content-Type":"application/json"}
    if token:
        hdr["Cookie"]="session_token="+token
    with closing(c):
        c.request(method,path,json.dumps(body) if body else None,hdr)
        r=c.getresponse()
        b=r.read()
        if r.status!=200:
            raise RuntimeError(f"{path} HTTP {r.status}")
        if path=="/":
            return len(b)
        return json.loads(b)


def start():
    within()
    if listeners():
        raise RuntimeError("Approved port occupied")
    env=os.environ.copy()
    env["WORKBENCH_DEV_DB"]=str(db)
    p=subprocess.Popen([sys.executable,"-B",str(g.STAGE/"s23_supervisor.py")],cwd=g.STAGE,env=env)
    try:
        until=time.monotonic()+14
        while time.monotonic()<until:
            within()
            if p.poll() is not None:
                raise RuntimeError(f"Supervisor exited {p.returncode}")
            matches=sorted(logs.glob("S23-supervisor-*.log"),key=lambda x:x.stat().st_mtime_ns,reverse=True)
            for match in matches:
                contents=match.read_text(encoding="utf-8")
                if f"supervisor pid={p.pid} " not in contents:
                    continue
                hit=re.search(r"resumed pid=(\d+)",contents)
                if hit:
                    pid=int(hit[1])
                    rows=listeners()
                    if rows:
                        assert len(rows)==1 and rows[0]==dict(LocalAddress="127.0.0.1",LocalPort=18767,OwningProcess=pid),rows
                        print("LISTENER",rows,"supervisor",p.pid,"HTTP bytes",request("GET","/"),flush=True)
                        return p,pid
            time.sleep(.15)
        raise RuntimeError("Listener did not become ready")
    except BaseException:
        p.terminate()
        p.wait(timeout=8)
        raise


def stop(pair):
    p,pid=pair
    handle=_winapi.OpenProcess(0x101000,False,pid)
    try:
        if p.poll() is None:
            p.terminate()
        sup=p.wait(timeout=8)
        assert _winapi.WaitForSingleObject(handle,5000)==0
        print("STOP",datetime.now(g.CST).isoformat(),"supervisor",p.pid,sup,"child",pid,_winapi.GetExitCodeProcess(handle),flush=True)
    finally:
        _winapi.CloseHandle(handle)
    assert not listeners()


def sample_rows(c, marker):
    return [
        c.execute("SELECT company_id,company_name,country FROM companies WHERE company_id=?",(marker,)).fetchone(),
        c.execute("SELECT log_id,actor,action,entity_id FROM audit_logs WHERE log_id=?",(marker,)).fetchone(),
    ]


def main():
    within()
    source=source_state()
    assert source[prod.name]["sha256"]==expected_main
    assert digest(db)=="49dc6854787b22df5b9ab3459e27e3363d930b33167ecf1334e83a98e980d344"
    save(d/"00-审批与基线"/"S23实际正式库前.json",source)
    assert config.resolve(strict=True).is_relative_to(g.STAGE)
    original=config.read_bytes()
    cfg=json.loads(original)
    user="s23_isolation_"+secrets.token_hex(5)
    secret=secrets.token_urlsafe(32)
    salt=secrets.token_hex(16)
    iterations=cfg.get("pbkdf2_iterations",200000)
    role=cfg["users"]["admin"]["role"]
    cfg["users"]={user:dict(role=role,salt=salt,password_hash=hashlib.pbkdf2_hmac("sha256",secret.encode(),bytes.fromhex(salt),iterations).hex(),must_change_password=False)}
    pair=None
    try:
        config.write_text(json.dumps(cfg,ensure_ascii=False),encoding="utf-8")
        pair=start()
        marker="S23-"+uuid.uuid4().hex
        stamp=datetime.now(g.CST).isoformat()
        with closing(sqlite3.connect(db)) as c:
            mode=c.execute("PRAGMA journal_mode=WAL").fetchone()
            assert mode==("wal",),mode
            with c:
                c.execute("INSERT INTO companies(company_id,company_name,country,created_at,updated_at) VALUES(?,?,?,?,?)",(marker,marker,"S23-TEST",stamp,stamp))
                c.execute("INSERT INTO audit_logs(log_id,actor,action,entity_type,entity_id,created_at) VALUES(?,?,?,?,?,?)",(marker,"S23","ISOLATION_TEST","company",marker,stamp))
            expected=sample_rows(c,marker)
            count=c.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
            login=request("POST","/api/login",dict(username=user,password=secret))
            overview=request("GET","/api/overview",token=login["token"])
            print("LIVE OVERVIEW",overview,flush=True)
            # Use authenticated overview while the approved copy contains the uniquely inserted sample.
            print("ISOLATED SAMPLE",marker,"company count",count,flush=True)
            stop(pair)
            pair=None
        within()
        with closing(sqlite3.connect(db,timeout=3)) as ck:
            raw=ck.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        wal=Path(str(db)+"-wal")
        size=wal.stat().st_size if wal.exists() else None
        print("WAL checkpoint raw",raw,"after closing WAL bytes",size,flush=True)
        save(d/"03-WAL检查"/"S23检查点.json",dict(columns=["busy","log","checkpointed"],values=raw,wal_after_close_bytes=size))
        assert raw is not None and raw[0]==0 and raw[1]==0 and raw[2]==raw[1] and size in (None,0)
        within()
        backup=d/"04-备份与恢复"/"S23备份.db"
        restored=d/"04-备份与恢复"/"S23恢复验证.db"
        for src,dest in ((db,backup),(backup,restored)):
            with src.open("rb") as inp,dest.open("xb") as out:
                shutil.copyfileobj(inp,out)
                out.flush()
                os.fsync(out.fileno())
            assert digest(src)==digest(dest)
        with closing(sqlite3.connect(restored.as_uri()+"?mode=ro&immutable=1",uri=True)) as v:
            integrity=v.execute("PRAGMA integrity_check").fetchone()
            actual=sample_rows(v,marker)
        evidence=dict(integrity=integrity,expected=expected,actual=actual,backup=state(backup),restored=state(restored))
        save(d/"05-完整性验证"/"S23恢复结果.json",evidence)
        assert integrity==("ok",) and actual==expected and all(actual)
        print("RESTORE",evidence,flush=True)
        pair=start()
        stop(pair)
        pair=None
    finally:
        if pair:
            stop(pair)
        config.write_bytes(original)
        end=source_state()
        save(d/"00-审批与基线"/"S23实际正式库后.json",end)
        assert source==end,"Formal database or sidecar changed"
        print("FORMAL BASELINE MATCH",end,flush=True)
    print("S23 CORE PASS; no production release authorized",flush=True)


if __name__=="__main__":
    main()
