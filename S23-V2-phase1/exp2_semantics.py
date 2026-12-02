"""实验2（修正版）：busy_timeout / BEGIN DEFERRED 竞态 / kill -9 回滚 / 提交后耐久 / 读不阻塞写。
环境：Linux，Python sqlite3 3.45.1。"""
import os, sqlite3, subprocess, sys, threading, time, multiprocessing as mp

D = "/tmp/s23v2_sqlite_exp"
DB2 = D + "/busy.db"
DB3 = D + "/crash.db"
DB4 = D + "/commit.db"

def fresh(path):
    for suf in ("", "-wal", "-shm"):
        if os.path.exists(path + suf): os.remove(path + suf)
    c = sqlite3.connect(path, timeout=30.0, isolation_level=None)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS claims (approval_id TEXT PRIMARY KEY, run_id TEXT NOT NULL)")
    return c

# --- 2a: 写者持 BEGIN IMMEDIATE；第二写者 busy_timeout=0 立即 BUSY；busy_timeout=5000 在第一写者 1s 后提交时等待成功
c1 = sqlite3.connect(DB2, timeout=30.0, isolation_level=None, check_same_thread=False)
c1.execute("PRAGMA journal_mode=WAL")
c1.execute("BEGIN IMMEDIATE")
c1.execute("INSERT INTO claims VALUES ('A','R1')")
c2 = sqlite3.connect(DB2, timeout=0, isolation_level=None)
c2.execute("PRAGMA busy_timeout=0")
try:
    c2.execute("BEGIN IMMEDIATE")
    print("2a busy_timeout=0: UNEXPECTED success")
except sqlite3.OperationalError as e:
    print("2a busy_timeout=0: OperationalError:", e)
c2.close()
def commit_c1():
    time.sleep(1.0)
    # 跨线程提交：用 check_same_thread=False 的同一连接对象提交
    c1.execute("COMMIT")
    c1.close()
threading.Thread(target=commit_c1, daemon=True).start()
c3 = sqlite3.connect(DB2, timeout=30.0, isolation_level=None)
c3.execute("PRAGMA busy_timeout=5000")
t0 = time.time()
c3.execute("BEGIN IMMEDIATE")
print("2a busy_timeout=5000: waited %.2fs for lock, then acquired (c1 committed at ~1.0s)" % (time.time() - t0))
c3.execute("INSERT INTO claims VALUES ('B','R3')")
c3.execute("COMMIT"); c3.close()
print("2a rows:", sqlite3.connect(DB2).execute("SELECT * FROM claims ORDER BY 1").fetchall())

# --- 2b: BEGIN DEFERRED 下先 SELECT 再 INSERT，两个并发写者
c = fresh(DB2)
def deferred_worker(i, q):
    try:
        conn = sqlite3.connect(DB2, timeout=5.0, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("BEGIN")  # DEFERRED
        row = conn.execute("SELECT approval_id FROM claims WHERE approval_id='X'").fetchone()
        time.sleep(0.3)
        try:
            conn.execute("INSERT INTO claims VALUES ('X','R%d')" % i)
            conn.execute("COMMIT")
            q.put(("claimed", i))
        except sqlite3.Error as e:
            try: conn.execute("ROLLBACK")
            except sqlite3.Error: pass
            q.put(("refused", i, type(e).__name__, str(e)))
        conn.close()
    except Exception as e:
        q.put(("error", i, repr(e)))
q = mp.Queue()
ps = [mp.Process(target=deferred_worker, args=(i, q)) for i in (1, 2)]
for p in ps: p.start()
for p in ps: p.join(timeout=30)
print("2b deferred SELECT-then-INSERT:", [q.get(timeout=10) for _ in range(2)])
print("2b rows:", sqlite3.connect(DB2).execute("SELECT * FROM claims WHERE approval_id='X'").fetchall())

# --- 2c: kill -9 事务中途（未提交）→ 重开后行不存在（回滚）
c = fresh(DB3)
c.execute("BEGIN IMMEDIATE")
c.execute("INSERT INTO claims VALUES ('K','R-KILL')")
c.execute("COMMIT")
c.close()
code = '''
import sqlite3, os, time
c = sqlite3.connect("/tmp/s23v2_sqlite_exp/crash.db", timeout=30.0, isolation_level=None)
c.execute("PRAGMA journal_mode=WAL")
c.execute("BEGIN IMMEDIATE")
c.execute("INSERT INTO claims VALUES ('K2','R-KILL2')")
open("/tmp/s23v2_sqlite_exp/victim_ready", "w").write("ready")
time.sleep(30)
'''
open(D + "/victim.py", "w").write(code)
if os.path.exists(D + "/victim_ready"): os.remove(D + "/victim_ready")
p = subprocess.Popen([sys.executable, D + "/victim.py"])
for _ in range(100):
    if os.path.exists(D + "/victim_ready"): break
    time.sleep(0.1)
p.kill(); p.wait()
chk = sqlite3.connect(DB3)
print("2c kill -9 mid-transaction rows:", chk.execute("SELECT * FROM claims ORDER BY 1").fetchall(), "(expect only K)")
chk.close()

# --- 2d: COMMIT 后 kill -9（WAL 未 checkpoint）→ 重开后行仍在
code2 = '''
import sqlite3, time
c = sqlite3.connect("/tmp/s23v2_sqlite_exp/commit.db", timeout=30.0, isolation_level=None)
c.execute("PRAGMA journal_mode=WAL")
c.execute("BEGIN IMMEDIATE")
c.execute("INSERT INTO claims VALUES ('C','R-COMMIT')")
c.execute("COMMIT")
open("/tmp/s23v2_sqlite_exp/victim2_ready", "w").write("ready")
time.sleep(30)
'''
open(D + "/victim2.py", "w").write(code2)
if os.path.exists(D + "/victim2_ready"): os.remove(D + "/victim2_ready")
c = fresh(DB4); c.close()
p = subprocess.Popen([sys.executable, D + "/victim2.py"])
for _ in range(100):
    if os.path.exists(D + "/victim2_ready"): break
    time.sleep(0.1)
p.kill(); p.wait()
chk = sqlite3.connect(DB4)
print("2d kill -9 after COMMIT rows:", chk.execute("SELECT * FROM claims").fetchall(), "(expect C)")
print("2d journal_mode:", chk.execute("PRAGMA journal_mode").fetchone())
chk.close()

# --- 2e: 写事务进行中，读连接不阻塞、读到旧快照
c = fresh(DB2)
c.execute("BEGIN IMMEDIATE")
c.execute("INSERT INTO claims VALUES ('W','R-W')")
r = sqlite3.connect(DB2, timeout=5.0, isolation_level=None)
t0 = time.time()
rows = r.execute("SELECT * FROM claims WHERE approval_id='W'").fetchall()
print("2e reader during writer txn: rows=%s waited=%.2fs (expect [] without blocking)" % (rows, time.time() - t0))
r.close()
c.execute("ROLLBACK"); c.close()
print("2e default synchronous:", sqlite3.connect(DB2).execute("PRAGMA synchronous").fetchone())
print("2e python sqlite3 default isolation_level check:")
cc = sqlite3.connect(DB2)
print("   default isolation_level =", repr(cc.isolation_level), "(empty string = implicit BEGIN before DML)")
cc.close()
