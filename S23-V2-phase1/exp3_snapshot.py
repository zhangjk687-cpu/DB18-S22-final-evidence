"""实验3：确认实验2b 失败者的扩展错误码（SQLITE_BUSY=5 还是 SQLITE_BUSY_SNAPSHOT=517）。
环境：Linux，Python sqlite3 3.45.1，WAL 模式。"""
import os, sqlite3, time, multiprocessing as mp

DB = "/tmp/s23v2_sqlite_exp/snap.db"
for suf in ("", "-wal", "-shm"):
    if os.path.exists(DB + suf): os.remove(DB + suf)
c = sqlite3.connect(DB, timeout=30.0, isolation_level=None)
c.execute("PRAGMA journal_mode=WAL")
c.execute("CREATE TABLE claims (approval_id TEXT PRIMARY KEY, run_id TEXT NOT NULL)")
c.close()

def worker(i, q):
    try:
        conn = sqlite3.connect(DB, timeout=5.0, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("BEGIN")  # DEFERRED
        conn.execute("SELECT approval_id FROM claims WHERE approval_id='X'").fetchone()
        time.sleep(0.3)
        t0 = time.time()
        try:
            conn.execute("INSERT INTO claims VALUES ('X','R%d')" % i)
            conn.execute("COMMIT")
            q.put(("claimed", i, round(time.time() - t0, 3)))
        except sqlite3.Error as e:
            code = getattr(e, "sqlite_errorcode", None)
            name = getattr(e, "sqlite_errorname", None)
            try: conn.execute("ROLLBACK")
            except sqlite3.Error: pass
            q.put(("refused", i, type(e).__name__, str(e), code, name, round(time.time() - t0, 3)))
        conn.close()
    except Exception as e:
        q.put(("error", i, repr(e)))

if __name__ == "__main__":
    q = mp.Queue()
    ps = [mp.Process(target=worker, args=(i, q)) for i in (1, 2)]
    for p in ps: p.start()
    for p in ps: p.join(timeout=30)
    for _ in range(2):
        print(q.get(timeout=10))
    print("rows:", sqlite3.connect(DB).execute("SELECT * FROM claims").fetchall())
