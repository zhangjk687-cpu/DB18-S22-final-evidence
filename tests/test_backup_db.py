#!/usr/bin/env python3
"""backup_db.py 测试套件（DB-18 S22 主方法）。

全部测试只在独立开发测试库副本上做，绝不碰正式交付数据库：
- 测试库 = test-data/baseline-copy.db 的副本（每测一份新副本）
- 正式交付基线库 ~/workspace/v1.3-phase1/02-数据库/kaige_b2b_leads.db
  只在 setUpModule / tearDownModule 做只读 SHA-256 核对，测试前后必须一致
- 测试内容：
  T1  S22 三条记录无 checkpoint 测试（服务连接保持打开）
  T2  .done 内容与 SHA-256 对照、独立打开 + 完整性检查
  T3  CLI 成功路径
  T4  故障：备份目标路径不可写
  T5  故障：备份过程中发生异常（注入）
  T6  故障：完整性检查失败（注入损坏）
  T7  故障：.done 写入失败（.done 路径被预占为目录）
  T8  故障：Event Log 告警写入失败（Linux 上走独立失败记录分支）
  T9  拒绝覆盖已存在的正式备份文件 / .done
  T10 中文+空格路径（URI 只读打开）
  T11 单实例锁：第二任务并发启动时干净失败（跨进程持锁）
  T12 原子禁止覆盖：链接步骤前目标文件出现时不覆盖、原文件原样保留
  T13 原子禁止覆盖：链接步骤前 .done 出现时不覆盖、正式备份文件一并清理
  T14 WAL 检查点失败不发布（busy/log 非 0 即停止、不生成 .done）
  T15 只读 URI（pathlib as_uri，中文+空格路径，只读打开、写被拒）
  T16 integrity_check 全量核验（多行/零行/非 ok 均失败）
  T17 fsync：成功路径调用点（文件+目录）、文件/目录同步失败均不发布
  T18 backup_name 防路径穿越（../、分隔符、盘符均拒绝；合法名可用）
  T19 清理失败告警（附属文件清理失败阻止发布；清理失败告警且不掩盖原始原因；成功路径临时删除失败告警）

运行：python3 tests/test_backup_db.py   （3.12.3 与 3.14.7 各跑一遍）
"""

import hashlib
import json
import os
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "..", "backend"))
import backup_db  # noqa: E402

DEV_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE_DB = os.path.join(
    os.path.expanduser("~"), "workspace", "v1.3-phase1", "02-数据库",
    "kaige_b2b_leads.db")
BASELINE_DB = os.getenv("KAIGE_TEST_BASELINE", BASELINE_DB)
BASELINE_COPY = os.path.join(DEV_DIR, "test-data", "baseline-copy.db")
SCRIPT = os.path.join(DEV_DIR, "backend", "backup_db.py")

BASELINE_SHA_BEFORE = None
BASELINE_MTIME_BEFORE = None


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def setUpModule():
    global BASELINE_SHA_BEFORE, BASELINE_MTIME_BEFORE
    BASELINE_SHA_BEFORE = _sha256_file(BASELINE_DB)
    BASELINE_MTIME_BEFORE = os.path.getmtime(BASELINE_DB)
    print("BASELINE_SHA_BEFORE=%s" % BASELINE_SHA_BEFORE)
    print("BASELINE_MTIME_BEFORE=%s" % BASELINE_MTIME_BEFORE)


def tearDownModule():
    after = _sha256_file(BASELINE_DB)
    mtime = os.path.getmtime(BASELINE_DB)
    print("BASELINE_SHA_AFTER=%s" % after)
    print("BASELINE_MTIME_AFTER=%s" % mtime)
    assert after == BASELINE_SHA_BEFORE, (
        "正式交付基线库 SHA-256 变了！测试前 %s，测试后 %s"
        % (BASELINE_SHA_BEFORE, after))
    assert mtime == BASELINE_MTIME_BEFORE, "正式交付基线库 mtime 变了！"


def _utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _make_test_db(workdir, subdir="测试库 A", journal_mode="wal"):
    """从基线副本建一份测试库，写入 3 条已提交记录，不做检查点。

    journal_mode="wal"（默认）：WAL 模式，记录进 -wal；
    journal_mode="delete"：非 WAL 模式（默认回滚日志），无 -wal。
    返回 (conn, db_path, log_ids)；conn 保持打开（模拟 S22 服务运行中）。
    """
    db_dir = os.path.join(workdir, subdir)
    os.makedirs(db_dir)
    db_path = os.path.join(db_dir, "test.db")
    sha_before = _sha256_file(BASELINE_COPY)
    shutil.copyfile(BASELINE_COPY, db_path)
    assert _sha256_file(db_path) == sha_before, "测试库副本与基线副本不一致"
    conn = sqlite3.connect(db_path, timeout=30)
    mode = conn.execute("PRAGMA journal_mode=%s" % journal_mode).fetchone()[0]
    assert mode == journal_mode, "测试库不是 %s 模式：%s" % (journal_mode, mode)
    log_ids = []
    for i in (1, 2, 3):
        log_id = "LOG_" + uuid.uuid4().hex[:24]
        log_ids.append(log_id)
        conn.execute(
            "INSERT INTO audit_logs "
            "(log_id, actor, action, entity_type, entity_id, detail,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (log_id, "backup-test", "S22-test", "test", "T%d" % i,
             "backup_db S22 test record %d" % i, _utc_now_iso()))
    conn.commit()
    if journal_mode == "wal":
        wal_path = db_path + "-wal"
        assert os.path.exists(wal_path), "写记录后 -wal 文件不存在（未进 WAL）"
        assert os.path.getsize(wal_path) > 0, "-wal 文件为空（记录未进 WAL）"
        print("TEST_DB=%s WAL_SIZE=%d LOG_IDS=%s"
              % (db_path, os.path.getsize(wal_path), log_ids))
    else:
        assert not os.path.exists(db_path + "-wal"), \
            "非 WAL 库不应有 -wal 文件"
        print("TEST_DB=%s NON_WAL LOG_IDS=%s" % (db_path, log_ids))
    return conn, db_path, log_ids


def _read_done(done_path):
    data = {}
    with open(done_path, "r", encoding="utf-8") as f:
        for line in f:
            if ": " in line:
                key, value = line.rstrip("\n").split(": ", 1)
                data[key] = value
    return data


def _alert_failure_path(target_dir):
    """独立告警失败记录文件位置：目标目录内（incoming\\，GT 2026-11-30
    整改后位置；旧位置目标目录的父目录已废除）。"""
    return os.path.join(os.path.abspath(target_dir),
                        backup_db.ALERT_FAILURE_FILENAME)


def _lock_path(target_dir):
    return os.path.join(target_dir, backup_db.LOCK_FILENAME)


def _no_temp_files(target_dir):
    return [n for n in os.listdir(target_dir) if ".tmp" in n]


class _FakeCheckpointConn:
    """模拟检查点连接：journal_mode 查返回给定模式，检查点查返回给定行。

    用于 _wal_checkpoint() 的单元测试（T14、T20、T21）。
    mode 为 None 时 journal_mode 查返回 None（模拟无返回）。
    """

    def __init__(self, mode, row):
        self._mode = mode
        self._row = row
        self._sql = ""

    def execute(self, sql):
        self._sql = sql
        return self

    def fetchone(self):
        if "journal_mode" in self._sql:
            return None if self._mode is None else (self._mode,)
        return self._row

    def close(self):
        pass


class BackupDbTest(unittest.TestCase):
    def setUp(self):
        self.workdir = tempfile.mkdtemp(prefix="backup_db_test_")
        self.target_dir = os.path.join(self.workdir, "incoming")
        os.makedirs(self.target_dir)

    def tearDown(self):
        shutil.rmtree(self.workdir, ignore_errors=True)

    # -- T1/T2：S22 三条记录无 checkpoint + .done/SHA/独立验证 --------
    def test_T1_T2_s22_three_records_no_checkpoint(self):
        conn, db_path, log_ids = _make_test_db(self.workdir)
        try:
            result = backup_db.run_backup(db_path, self.target_dir)
            # 源库未做检查点：备份返回时源连接仍打开，-wal 仍在且非空
            # （须在关闭源连接前断言——关闭最后一个连接会触发检查点
            # 并删除 -wal，那是连接关闭行为，不是备份行为）
            wal_path = db_path + "-wal"
            self.assertTrue(os.path.exists(wal_path)
                            and os.path.getsize(wal_path) > 0,
                            "备份后源库 -wal 消失/变空（不应做检查点）")
        finally:
            conn.close()
        final_path = result["backup_path"]
        # 成功返回后立即断言：目标目录只有正式备份 + .done + 常驻单实例
        # 锁文件，无临时文件、无 -shm / -wal 附属文件（备份是单一完整
        # .db 文件）
        self.assertEqual(sorted(os.listdir(self.target_dir)),
                         sorted([result["backup_filename"],
                                 result["backup_filename"] + ".done",
                                 backup_db.LOCK_FILENAME]))
        # .done 存在且内容五项齐全
        done_path = result["done_path"]
        self.assertTrue(os.path.isfile(done_path), ".done 不存在")
        done = _read_done(done_path)
        self.assertEqual(done["backup_file"], result["backup_filename"])
        self.assertEqual(done["sha256"], result["sha256"])
        self.assertEqual(done["utc_time"], result["utc_time"])
        self.assertEqual(done["source_db"], os.path.abspath(db_path))
        self.assertEqual(done["integrity_check"], "ok")
        # SHA-256 对照：.done 里的值 = 重算正式备份文件的值
        self.assertEqual(_sha256_file(final_path), result["sha256"])
        # 独立打开备份文件：完整性 ok，3 条记录都在（只读打开会在库旁
        # 创建 -shm / -wal，这是读者的副作用，验证后清理）
        vfy = sqlite3.connect("file:%s?mode=ro" % final_path, uri=True)
        try:
            self.assertEqual(
                vfy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            found = [r[0] for r in vfy.execute(
                "SELECT log_id FROM audit_logs ORDER BY log_id")]
        finally:
            vfy.close()
            for suffix in ("-shm", "-wal"):
                try:
                    os.unlink(final_path + suffix)
                except OSError:
                    pass
        self.assertEqual(sorted(found), sorted(log_ids),
                         "备份里 3 条测试记录不全")
        print("T1/T2 PASS backup=%s sha256=%s"
              % (result["backup_filename"], result["sha256"]))

    # -- T3：CLI 成功路径 ---------------------------------------------
    def test_T3_cli_success(self):
        conn, db_path, log_ids = _make_test_db(self.workdir)
        try:
            proc = subprocess.run(
                [sys.executable, SCRIPT, "--source", db_path,
                 "--target-dir", self.target_dir],
                capture_output=True, text=True, timeout=120)
        finally:
            conn.close()
        self.assertEqual(proc.returncode, 0, "CLI 退出码非 0：%s" % proc.stderr)
        result = json.loads(proc.stdout)
        self.assertTrue(os.path.isfile(result["done_path"]))
        self.assertEqual(result["integrity_check"], "ok")
        print("T3 PASS cli stdout=%s" % proc.stdout.strip()[:200])

    # -- T4：故障：备份目标路径不可写 ----------------------------------
    def test_T4_fault_unwritable_target(self):
        # /proc 是只读文件系统，root 也写不进去（真实不可写路径）：
        # 单实例锁文件都建不起来，应在第 0 步干净失败。告警失败记录
        # 文件在目标目录内（/proc 写不进去），此时只剩 stderr。
        conn, db_path, _ = _make_test_db(self.workdir)
        try:
            proc = subprocess.run(
                [sys.executable, SCRIPT, "--source", db_path,
                 "--target-dir", "/proc"],
                capture_output=True, text=True, timeout=120)
        finally:
            conn.close()
        self.assertNotEqual(proc.returncode, 0, "不可写目标应失败")
        self.assertIn("BACKUP FAILED", proc.stderr)
        self.assertTrue(sys.platform == "win32" or "数据库备份失败" in proc.stderr,
                      "告警内容应出现在 stderr（目标目录内写不进告警文件）")
        self.assertFalse(os.path.exists("/proc/" + backup_db.LOCK_FILENAME),
                         "不可写目标不应留下锁文件")
        print("T4 PASS returncode=%d" % proc.returncode)

    # -- T5：故障：备份过程中发生异常（注入） ---------------------------
    @mock.patch.object(backup_db, "_report_event_log", return_value=False)
    def test_T5_fault_backup_exception(self, event_report):
        conn, db_path, _ = _make_test_db(self.workdir)

        def fail_before_backup(stage, temp_path):
            if stage == "before_backup":
                raise RuntimeError("injected fault: backup API")

        try:
            with self.assertRaises(backup_db.BackupError):
                backup_db.run_backup(db_path, self.target_dir,
                                     _test_hook=fail_before_backup)
        finally:
            conn.close()
        self.assertEqual(
            [n for n in os.listdir(self.target_dir) if n.endswith(".done")],
            [], "故障后不得留有效 .done")
        self.assertEqual(_no_temp_files(self.target_dir), [],
                         "故障后不得留临时文件")
        # 告警失败记录文件在目标目录内；故障后目标目录只应有锁文件与它
        alert_path = _alert_failure_path(self.target_dir)
        self.assertTrue(os.path.isfile(alert_path), "告警失败记录文件不存在")
        self.assertEqual(sorted(os.listdir(self.target_dir)),
                         sorted([backup_db.LOCK_FILENAME,
                                 backup_db.ALERT_FAILURE_FILENAME]))
        with open(alert_path, "r", encoding="utf-8") as f:
            self.assertIn("injected fault", f.read())
        # 告警失败记录文件限定在目标目录内（incoming\），不得写到父目录
        self.assertFalse(
            os.path.exists(os.path.join(
                self.workdir, backup_db.ALERT_FAILURE_FILENAME)),
            "告警失败记录文件不得写到目标目录的父目录")
        print("T5 PASS")

    # -- T6：故障：完整性检查失败（注入损坏） ---------------------------
    @mock.patch.object(backup_db, "_report_event_log", return_value=False)
    def test_T6_fault_integrity_failure(self, event_report):
        conn, db_path, _ = _make_test_db(self.workdir)

        def corrupt(stage, temp_path):
            if stage == "after_backup":
                with open(temp_path, "r+b") as f:
                    f.truncate(512)  # 截断临时备份文件，破坏完整性

        try:
            with self.assertRaises(backup_db.BackupError):
                backup_db.run_backup(db_path, self.target_dir,
                                     _test_hook=corrupt)
        finally:
            conn.close()
        self.assertEqual(
            [n for n in os.listdir(self.target_dir) if n.endswith(".done")],
            [], "完整性失败后不得留有效 .done")
        # 完整性失败后目标目录只应有常驻锁文件与告警失败记录文件
        #（临时文件已清理；告警失败记录文件本身不是临时文件）
        self.assertEqual(sorted(os.listdir(self.target_dir)),
                         sorted([backup_db.LOCK_FILENAME,
                                 backup_db.ALERT_FAILURE_FILENAME]),
                         "完整性失败后目标目录应只剩锁文件与告警记录")
        print("T6 PASS")

    # -- T7：故障：.done 写入失败 --------------------------------------
    @mock.patch.object(backup_db, "_report_event_log", return_value=False)
    def test_T7_fault_done_write_failure(self, event_report):
        conn, db_path, _ = _make_test_db(self.workdir)
        name = "kaige_b2b_leads-fault7.db"
        os.makedirs(os.path.join(self.target_dir, name + ".done"))
        try:
            with self.assertRaises(backup_db.BackupError):
                backup_db.run_backup(db_path, self.target_dir,
                                     backup_name=name)
        finally:
            conn.close()
        done_path = os.path.join(self.target_dir, name + ".done")
        self.assertFalse(os.path.isfile(done_path),
                         ".done 写入失败后不得有有效 .done 文件")
        self.assertTrue(os.path.isdir(done_path),
                        "预占 .done 的目录应原样保留，不得被删改")
        self.assertFalse(os.path.exists(os.path.join(self.target_dir, name)),
                         ".done 失败后正式备份文件应一并清理")
        alert_path = _alert_failure_path(self.target_dir)
        self.assertTrue(os.path.isfile(alert_path), "告警失败记录文件不存在")
        print("T7 PASS")

    # -- T8：故障：Event Log 告警写入失败 -------------------------------
    def test_T8_fault_event_log_failure(self):
        result = backup_db._report_event_log("test alert message")
        if sys.platform == "win32":
            # Windows 上能调通即算通过；真实 Event Log 证据须在 Windows
            # 本机（Codex）运行时补，见交付说明缺口。
            self.assertIsInstance(result, bool)
            with mock.patch.object(backup_db, "_report_event_log",
                                   return_value=True) as report:
                backup_db._alert_failure(self.target_dir, "event success")
                report.assert_called_once_with("event success")
            self.assertFalse(os.path.exists(_alert_failure_path(self.target_dir)))
            print("T8 PASS (win32) report_event_log=%s" % result)
            return
        self.assertFalse(result, "Linux 上 Event Log 应走失败分支")
        backup_db._alert_failure(self.target_dir, "test alert failure")
        alert_path = _alert_failure_path(self.target_dir)
        self.assertTrue(os.path.isfile(alert_path), "告警失败记录文件不存在")
        with open(alert_path, "r", encoding="utf-8") as f:
            content = f.read()
        self.assertIn("test alert failure", content)
        self.assertIn("Event Log", content)
        print("T8 PASS (linux fallback) alert_file=%s" % alert_path)

    # -- T9：拒绝覆盖 ---------------------------------------------------
    def test_T9_refuse_overwrite(self):
        conn, db_path, _ = _make_test_db(self.workdir)
        try:
            first = backup_db.run_backup(
                db_path, self.target_dir,
                backup_name="kaige_b2b_leads-dup.db")
            self.assertTrue(os.path.isfile(first["done_path"]))
            with self.assertRaises(backup_db.BackupError):
                backup_db.run_backup(
                    db_path, self.target_dir,
                    backup_name="kaige_b2b_leads-dup.db")
        finally:
            conn.close()
        print("T9 PASS")

    # -- T11：单实例锁：第二任务并发启动时干净失败 ---------------------
    def test_T11_single_instance_lock(self):
        # 子进程先抢到锁并持有 8 秒；主进程的备份应立即干净失败，
        # 不留有效 .done、不留临时文件。跨进程验证（flock 是按打开
        # 文件描述符计的，同一进程内线程测不出跨进程互斥）。
        backend_dir = os.path.join(DEV_DIR, "backend")
        holder_code = (
            "import sys, time; sys.path.insert(0, %r); "
            "import backup_db; fd = backup_db._acquire_lock(%r); "
            "time.sleep(8); backup_db._release_lock(fd)"
            % (backend_dir, self.target_dir))
        holder = subprocess.Popen(
            [sys.executable, "-c", holder_code],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            time.sleep(1.5)  # 等子进程抢到锁
            self.assertIsNone(holder.poll(), "持锁子进程意外退出了")
            conn, db_path, _ = _make_test_db(self.workdir)
            try:
                with self.assertRaises(backup_db.BackupError) as cm:
                    backup_db.run_backup(db_path, self.target_dir)
            finally:
                conn.close()
            self.assertIn("正在运行", str(cm.exception),
                          "并发被拒的错误信息应说明已有任务正在运行")
            self.assertEqual(
                [n for n in os.listdir(self.target_dir)
                 if n.endswith(".done")], [],
                "并发被拒后不得留有效 .done")
            self.assertEqual(_no_temp_files(self.target_dir), [],
                             "并发被拒后不得留临时文件")
            print("T11 PASS lock_error=%s" % str(cm.exception)[:80])
        finally:
            holder.wait(timeout=15)

    # -- T12：原子禁止覆盖：链接步骤前目标文件出现时不覆盖 --------------
    def test_T12_atomic_no_overwrite_final(self):
        conn, db_path, _ = _make_test_db(self.workdir)
        name = "kaige_b2b_leads-race12.db"
        sentinel = b"SENTINEL-FINAL-EXISTS"

        def plant_after_backup(stage, temp_path):
            if stage == "after_backup":
                # 模拟竞态：前置检查通过后、链接步骤前，目标文件出现
                with open(os.path.join(self.target_dir, name), "wb") as f:
                    f.write(sentinel)

        try:
            with self.assertRaises(backup_db.BackupError) as cm:
                backup_db.run_backup(db_path, self.target_dir,
                                     backup_name=name,
                                     _test_hook=plant_after_backup)
        finally:
            conn.close()
        self.assertIn("拒绝覆盖", str(cm.exception))
        planted = os.path.join(self.target_dir, name)
        self.assertTrue(os.path.isfile(planted))
        with open(planted, "rb") as f:
            self.assertEqual(f.read(), sentinel, "已存在的正式备份文件被覆盖了")
        self.assertFalse(os.path.exists(planted + ".done"),
                         "不得留有效 .done")
        self.assertEqual(_no_temp_files(self.target_dir), [],
                         "不得留临时文件")
        print("T12 PASS")

    # -- T13：原子禁止覆盖：链接步骤前 .done 出现时不覆盖 ---------------
    def test_T13_atomic_no_overwrite_done(self):
        conn, db_path, _ = _make_test_db(self.workdir)
        name = "kaige_b2b_leads-race13.db"
        sentinel = b"SENTINEL-DONE-EXISTS"

        def plant_after_backup(stage, temp_path):
            if stage == "after_backup":
                # 模拟竞态：前置检查通过后、.done 链接步骤前，.done 出现
                with open(os.path.join(self.target_dir, name + ".done"),
                          "wb") as f:
                    f.write(sentinel)

        try:
            with self.assertRaises(backup_db.BackupError) as cm:
                backup_db.run_backup(db_path, self.target_dir,
                                     backup_name=name,
                                     _test_hook=plant_after_backup)
        finally:
            conn.close()
        self.assertIn("拒绝覆盖", str(cm.exception))
        done_path = os.path.join(self.target_dir, name + ".done")
        with open(done_path, "rb") as f:
            self.assertEqual(f.read(), sentinel, "已存在的 .done 被覆盖了")
        # 原子失败：已链接的正式备份文件一并清理
        self.assertFalse(os.path.exists(os.path.join(self.target_dir, name)),
                         ".done 失败后正式备份文件应一并清理")
        self.assertEqual(_no_temp_files(self.target_dir), [],
                         "不得留临时文件")
        print("T13 PASS")

    # -- T10：中文+空格路径 ---------------------------------------------
    def test_T10_chinese_space_path(self):
        conn, db_path, log_ids = _make_test_db(
            self.workdir, subdir="测试库 B 带空格")
        target = os.path.join(self.workdir, "备份目标 C")
        os.makedirs(target)
        try:
            result = backup_db.run_backup(db_path, target)
        finally:
            conn.close()
        self.assertTrue(os.path.isfile(result["done_path"]))
        vfy = sqlite3.connect("file:%s?mode=ro" % result["backup_path"],
                              uri=True)
        try:
            found = [r[0] for r in vfy.execute(
                "SELECT log_id FROM audit_logs")]
        finally:
            vfy.close()
        self.assertEqual(sorted(found), sorted(log_ids))
        print("T10 PASS")

    # -- T14：WAL 检查点失败不发布 --------------------------------------
    def test_T14_wal_checkpoint_failure(self):
        # 辅助函数本身（WAL 模式）：(0,0,0) 通过；busy 或 log 非 0 失败；
        # (0,-1,-1) 在 WAL 模式下也不接受（fail-closed：-1 只在非 WAL
        # 模式是“无 WAL”哨兵值）；检查点无返回失败；journal_mode 无返回失败
        backup_db._wal_checkpoint(_FakeCheckpointConn("wal", (0, 0, 0)))
        for bad in ((1, 5, 3), (0, 4, 10), (1, 0, 0), (0, -1, -1)):
            with self.assertRaises(backup_db.BackupError):
                backup_db._wal_checkpoint(_FakeCheckpointConn("wal", bad))
        with self.assertRaises(backup_db.BackupError):
            backup_db._wal_checkpoint(_FakeCheckpointConn("wal", None))
        with self.assertRaises(backup_db.BackupError):
            backup_db._wal_checkpoint(_FakeCheckpointConn(None, (0, 0, 0)))

        # 全流程：检查点失败 → 不发布、不留 .done、不留临时文件
        conn, db_path, _ = _make_test_db(self.workdir)
        orig = backup_db._wal_checkpoint

        def fail_checkpoint(c):
            raise backup_db.BackupError("injected wal_checkpoint failure")

        try:
            backup_db._wal_checkpoint = fail_checkpoint
            with self.assertRaises(backup_db.BackupError) as cm:
                backup_db.run_backup(db_path, self.target_dir,
                                     backup_name="kaige_b2b_leads-t14.db")
        finally:
            backup_db._wal_checkpoint = orig
            conn.close()
        self.assertIn("wal_checkpoint", str(cm.exception))
        self.assertFalse(os.path.exists(os.path.join(
            self.target_dir, "kaige_b2b_leads-t14.db")))
        self.assertEqual(
            [n for n in os.listdir(self.target_dir) if n.endswith(".done")],
            [], "检查点失败后不得留有效 .done")
        self.assertEqual(_no_temp_files(self.target_dir), [],
                         "检查点失败后不得留临时文件")
        print("T14 PASS")

    # -- T15：只读 URI（pathlib as_uri，中文+空格路径）-------------------
    def test_T15_ro_uri_chinese_path(self):
        conn, db_path, log_ids = _make_test_db(
            self.workdir, subdir="测试库 C 中文 带空格")
        try:
            uri = backup_db._ro_uri(db_path)
        finally:
            conn.close()
        self.assertTrue(uri.startswith("file:///"),
                        "as_uri() 应生成 file:///… 形式：%s" % uri)
        self.assertIn("%E6%B5%8B", uri, "中文应 percent-encode：%s" % uri)
        self.assertIn("%20", uri, "空格应 percent-encode 为 %%20：%s" % uri)
        self.assertTrue(uri.endswith("?mode=ro"), "应带 mode=ro：%s" % uri)
        v = sqlite3.connect(uri, uri=True)
        try:
            found = [r[0] for r in v.execute(
                "SELECT log_id FROM audit_logs")]
            self.assertEqual(sorted(found), sorted(log_ids))
            with self.assertRaises(sqlite3.OperationalError):
                v.execute(
                    "INSERT INTO audit_logs (log_id, actor, action,"
                    " entity_type, entity_id, detail, created_at)"
                    " VALUES ('LOG_x', 't', 't', 't', 't', 't',"
                    " '2026-01-01T00:00:00Z')")
        finally:
            v.close()
        # 相对路径也应解析为绝对 file:/// URI
        rel_uri = backup_db._ro_uri("relative-name.db")
        self.assertTrue(rel_uri.startswith("file:///"))
        self.assertTrue(rel_uri.endswith("relative-name.db?mode=ro"))
        print("T15 PASS uri=%s" % uri)

    # -- T16：integrity_check 全量核验 -----------------------------------
    def test_T16_integrity_all_rows(self):
        class _FakeVerifyConn:
            def __init__(self, rows):
                self._rows = rows

            def execute(self, sql):
                return self

            def fetchall(self):
                return self._rows

            def close(self):
                pass

        cases = [
            ([("ok",)], "ok"),
            ([("ok",), ("ok",)], None),
            ([("*** in database main ***",),
              ("row 5 missing from index",)], None),
            ([], None),
            ([("not ok",)], None),
        ]
        for rows, expected in cases:
            with mock.patch.object(backup_db.sqlite3, "connect",
                                   return_value=_FakeVerifyConn(rows)):
                if expected == "ok":
                    self.assertEqual(
                        backup_db._verify_backup("/tmp/fake.db"), "ok")
                else:
                    with self.assertRaises(backup_db.BackupError):
                        backup_db._verify_backup("/tmp/fake.db")
        print("T16 PASS")

    # -- T17：fsync 调用点与同步失败 -------------------------------------
    @mock.patch.object(backup_db, "_report_event_log", return_value=False)
    def test_T17_fsync_points_and_failure(self, event_report):
        conn, db_path, _ = _make_test_db(self.workdir)
        orig_file = backup_db._fsync_file
        orig_dir = backup_db._fsync_dir
        calls = {"file": 0, "dir": 0}

        def counting_file(path):
            calls["file"] += 1
            return orig_file(path)

        def counting_dir(path):
            calls["dir"] += 1
            return orig_dir(path)

        # (a) 成功路径：临时备份文件与 .done 临时文件各 fsync 一次
        #（文件），目录至少 fsync 两次
        try:
            backup_db._fsync_file = counting_file
            backup_db._fsync_dir = counting_dir
            try:
                result = backup_db.run_backup(db_path, self.target_dir)
            finally:
                backup_db._fsync_file = orig_file
                backup_db._fsync_dir = orig_dir
        finally:
            conn.close()
        self.assertGreaterEqual(calls["file"], 2,
                                "临时备份与 .done 临时文件各应 fsync 一次")
        self.assertGreaterEqual(calls["dir"], 2, "目录应至少 fsync 两次")
        self.assertTrue(os.path.isfile(result["done_path"]))

        # (b) 文件 fsync 失败（真实 os.fsync 抛 OSError，经 _fsync_file
        # 转换为 BackupError）→ 不发布、不留 .done、不留临时文件
        target_b = os.path.join(self.workdir, "incoming-b")
        os.makedirs(target_b)
        conn, db_path, _ = _make_test_db(self.workdir, subdir="测试库 B2")

        def fail_file_fsync(fd):
            raise OSError("injected file fsync failure")

        try:
            with mock.patch.object(os, "fsync", side_effect=fail_file_fsync):
                with self.assertRaises(backup_db.BackupError) as cm:
                    backup_db.run_backup(db_path, target_b,
                                         backup_name="kaige_b2b_leads-t17b.db")
        finally:
            conn.close()
        self.assertIn("文件同步失败", str(cm.exception))
        self.assertFalse(os.path.exists(os.path.join(
            target_b, "kaige_b2b_leads-t17b.db")))
        self.assertEqual(
            [n for n in os.listdir(target_b) if n.endswith(".done")], [])
        self.assertEqual(_no_temp_files(target_b), [])
        alert_b = _alert_failure_path(target_b)
        self.assertTrue(os.path.isfile(alert_b))
        with open(alert_b, "r", encoding="utf-8") as f:
            self.assertIn("文件同步失败", f.read())

        # (c) 目录 fsync 失败（真实 os.fsync 对目录 fd 抛 OSError，经
        # _fsync_dir 转换为 BackupError）→ 同样不发布、不留 .done
        target_c = os.path.join(self.workdir, "incoming-c")
        os.makedirs(target_c)
        conn, db_path, _ = _make_test_db(self.workdir, subdir="测试库 C2")
        orig_fsync = os.fsync

        def fail_dir_fsync(fd):
            if stat.S_ISDIR(os.fstat(fd).st_mode):
                raise OSError("injected dir fsync failure")
            return orig_fsync(fd)

        if sys.platform == "win32":
            fault = mock.patch.object(
                backup_db, "_fsync_windows_dir",
                side_effect=backup_db.BackupError("目录同步失败：injected"))
        else:
            fault = mock.patch.object(os, "fsync", side_effect=fail_dir_fsync)
        try:
            with fault:
                with self.assertRaises(backup_db.BackupError) as cm:
                    backup_db.run_backup(db_path, target_c,
                                         backup_name="kaige_b2b_leads-t17c.db")
        finally:
            conn.close()
        self.assertIn("目录同步失败", str(cm.exception))
        self.assertFalse(os.path.exists(os.path.join(
            target_c, "kaige_b2b_leads-t17c.db")))
        self.assertEqual(
            [n for n in os.listdir(target_c) if n.endswith(".done")], [])
        self.assertEqual(_no_temp_files(target_c), [])
        alert_c = _alert_failure_path(target_c)
        self.assertTrue(os.path.isfile(alert_c))
        with open(alert_c, "r", encoding="utf-8") as f:
            self.assertIn("目录同步失败", f.read())
        print("T17 PASS file_calls=%d dir_calls=%d"
              % (calls["file"], calls["dir"]))

    # -- T18：backup_name 防路径穿越 -------------------------------------
    def test_T18_backup_name_traversal(self):
        bad = ["../evil.db", "sub/evil.db", "..\\evil.db", "/tmp/evil.db",
               "C:\\evil.db", "C:evil.db", "", ".", ".."]
        conn, db_path, _ = _make_test_db(self.workdir)
        try:
            for name in bad:
                with self.assertRaises(backup_db.BackupError, msg=name):
                    backup_db.run_backup(db_path, self.target_dir,
                                         backup_name=name)
        finally:
            conn.close()
        # 非法名字不得在目标目录内外留下任何 .db / .done
        self.assertEqual(
            [n for n in os.listdir(self.target_dir)
             if n.endswith(".db") or n.endswith(".done")],
            [], "非法 backup_name 不得留下备份或 .done")
        for root, _dirs, files in os.walk(self.workdir):
            self.assertNotIn("evil.db", files,
                             "路径穿越：evil.db 落到了 %s" % root)
        # 含 .. 但无分隔符的普通文件名是合法单文件名，允许
        conn, db_path, _ = _make_test_db(self.workdir, subdir="测试库 D")
        try:
            result = backup_db.run_backup(
                db_path, self.target_dir,
                backup_name="kaige_b2b_leads-..db")
        finally:
            conn.close()
        self.assertTrue(os.path.isfile(result["done_path"]))
        print("T18 PASS")

    # -- T19：清理失败告警与附属文件清理失败阻止发布 -------------------
    @mock.patch.object(backup_db, "_report_event_log", return_value=False)
    def test_T19_cleanup_failure_alert_and_sidecar_block(self, event_report):
        conn, db_path, _ = _make_test_db(self.workdir)
        orig_remove = backup_db._remove_quietly
        try:
            # (a) 附属文件（-wal）清理失败 → 阻止发布，不留 .done
            target_a = os.path.join(self.workdir, "incoming-a")
            os.makedirs(target_a)

            def fail_wal(path):
                if path and path.endswith("-wal"):
                    return False
                return orig_remove(path)

            try:
                backup_db._remove_quietly = fail_wal
                with self.assertRaises(backup_db.BackupError) as cm:
                    backup_db.run_backup(
                        db_path, target_a,
                        backup_name="kaige_b2b_leads-t19a.db")
            finally:
                backup_db._remove_quietly = orig_remove
            self.assertIn("附属文件清理失败", str(cm.exception))
            self.assertFalse(os.path.exists(os.path.join(
                target_a, "kaige_b2b_leads-t19a.db")))
            self.assertEqual(
                [n for n in os.listdir(target_a) if n.endswith(".done")],
                [], "附属文件清理失败后不得留有效 .done")
            alert_a = _alert_failure_path(target_a)
            self.assertTrue(os.path.isfile(alert_a))
            with open(alert_a, "r", encoding="utf-8") as f:
                self.assertIn("删除失败", f.read(),
                              "附属文件清理失败应有告警记录")

            # (b) 失败清理时删除失败 → 告警，但不掩盖原始失败原因
            target_b = os.path.join(self.workdir, "incoming-b")
            os.makedirs(target_b)

            def fail_all(path):
                return False

            def fail_before_backup(stage, temp_path):
                if stage == "before_backup":
                    raise RuntimeError("injected fault: t19b")

            try:
                backup_db._remove_quietly = fail_all
                with self.assertRaises(backup_db.BackupError) as cm:
                    backup_db.run_backup(
                        db_path, target_b,
                        backup_name="kaige_b2b_leads-t19b.db",
                        _test_hook=fail_before_backup)
            finally:
                backup_db._remove_quietly = orig_remove
            self.assertIn("injected fault", str(cm.exception),
                          "原始失败原因不得被清理失败掩盖")
            self.assertEqual(
                [n for n in os.listdir(target_b) if n.endswith(".done")],
                [])
            alert_b = _alert_failure_path(target_b)
            self.assertTrue(os.path.isfile(alert_b))
            with open(alert_b, "r", encoding="utf-8") as f:
                content_b = f.read()
            self.assertIn("injected fault", content_b)
            self.assertIn("删除失败", content_b)

            # (c) 成功路径上临时文件删除失败 → 告警，备份本身仍成功
            target_c = os.path.join(self.workdir, "incoming-c")
            os.makedirs(target_c)

            def fail_tmp(path):
                if path and path.endswith(".tmp"):
                    return False
                return orig_remove(path)

            try:
                backup_db._remove_quietly = fail_tmp
                result = backup_db.run_backup(
                    db_path, target_c,
                    backup_name="kaige_b2b_leads-t19c.db")
            finally:
                backup_db._remove_quietly = orig_remove
            self.assertTrue(os.path.isfile(result["done_path"]),
                            "临时删除失败不应推翻已成功的备份")
            self.assertTrue(_no_temp_files(target_c),
                            "删除失败的临时文件应残留（模拟删除失败）")
            alert_c = _alert_failure_path(target_c)
            self.assertTrue(os.path.isfile(alert_c))
            with open(alert_c, "r", encoding="utf-8") as f:
                content_c = f.read()
            self.assertIn("临时备份文件删除失败", content_c)
            self.assertIn("临时 .done 标记删除失败", content_c)
            print("T19 PASS")
        finally:
            conn.close()


    # -- T20：非 WAL 模式备份成功 ---------------------------------------
    def test_T20_nonwal_backup_success(self):
        # 辅助函数层面：非 WAL 模式直接跳过核验、不抛错（即使检查点
        # 返回值是实测的 (0, -1, -1) 哨兵形态）
        backup_db._wal_checkpoint(
            _FakeCheckpointConn("delete", (0, -1, -1)))

        # 全流程：非 WAL 源库 → 备份成功、.done 有效、记录齐全、无 -wal 残留
        conn, db_path, log_ids = _make_test_db(
            self.workdir, subdir="测试库 T20 非 WAL", journal_mode="delete")
        try:
            result = backup_db.run_backup(
                db_path, self.target_dir,
                backup_name="kaige_b2b_leads-t20.db")
        finally:
            conn.close()
        self.assertTrue(os.path.isfile(result["done_path"]))
        done = _read_done(result["done_path"])
        self.assertEqual(done["sha256"],
                         _sha256_file(result["backup_path"]))
        vfy = sqlite3.connect("file:%s?mode=ro" % result["backup_path"],
                              uri=True)
        try:
            self.assertEqual(
                vfy.execute("PRAGMA journal_mode").fetchone()[0], "delete",
                "非 WAL 源库的备份文件也应为非 WAL 模式")
            self.assertEqual(
                vfy.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            found = [r[0] for r in vfy.execute(
                "SELECT log_id FROM audit_logs")]
        finally:
            vfy.close()
        self.assertEqual(sorted(found), sorted(log_ids))
        self.assertFalse(os.path.exists(result["backup_path"] + "-wal"),
                         "非 WAL 备份旁不应残留 -wal")
        self.assertFalse(os.path.exists(result["backup_path"] + "-shm"),
                         "非 WAL 备份旁不应残留 -shm")
        self.assertEqual(_no_temp_files(self.target_dir), [])
        print("T20 PASS")

    # -- T21：WAL 模式检查点失败仍阻止发布 ------------------------------
    def test_T21_wal_checkpoint_failure_blocks_publish(self):
        # 辅助函数层面（WAL 模式）：busy 非 0、log 非 0 均失败
        for bad in ((1, 5, 3), (0, 4, 10)):
            with self.assertRaises(backup_db.BackupError):
                backup_db._wal_checkpoint(_FakeCheckpointConn("wal", bad))

        # 全流程：WAL 源库，检查点返回 busy 非 0 / log 非 0
        # → 不发布、不留 .done、不留临时文件（两种形态各跑一次）
        orig = backup_db._wal_checkpoint
        for i, bad in enumerate(((1, 5, 3), (0, 4, 10))):
            conn, db_path, _ = _make_test_db(
                self.workdir, subdir="测试库 T21-%d" % i)
            name = "kaige_b2b_leads-t21-%d.db" % i

            def fail_with_real_helper(c, _bad=bad):
                return orig(_FakeCheckpointConn("wal", _bad))

            try:
                backup_db._wal_checkpoint = fail_with_real_helper
                with self.assertRaises(backup_db.BackupError) as cm:
                    backup_db.run_backup(db_path, self.target_dir,
                                         backup_name=name)
            finally:
                backup_db._wal_checkpoint = orig
                conn.close()
            self.assertIn("wal_checkpoint", str(cm.exception))
            self.assertFalse(os.path.exists(os.path.join(
                self.target_dir, name)))
            self.assertEqual(
                [n for n in os.listdir(self.target_dir)
                 if n.endswith(".done")],
                [], "检查点失败后不得留有效 .done（bad=%s）" % (bad,))
            self.assertEqual(_no_temp_files(self.target_dir), [],
                             "检查点失败后不得留临时文件（bad=%s）" % (bad,))
        print("T21 PASS")


@unittest.skipUnless(sys.platform == "win32", "Windows API only")
class WindowsDirectoryFaultTest(unittest.TestCase):
    def check_api_failure(self, api_name, error):
        kernel = backup_db.ctypes.WinDLL("kernel32", use_last_error=True)

        def fail(*args):
            if api_name == "CloseHandle":
                # Close the real handle, then inject failure at the API boundary.
                self.assertTrue(real_close(*args))
            backup_db.ctypes.set_last_error(error)
            return backup_db.ctypes.c_void_p(-1).value if api_name == "CreateFileW" else 0

        real_close = kernel.CloseHandle
        with tempfile.TemporaryDirectory() as workdir:
            conn, source, _ = _make_test_db(workdir)
            target = os.path.join(workdir, "incoming")
            os.mkdir(target)
            try:
                with mock.patch.object(kernel, api_name, side_effect=fail):
                    with mock.patch.object(backup_db.ctypes, "WinDLL",
                                           return_value=kernel):
                        with mock.patch.object(backup_db, "_report_event_log",
                                               return_value=False):
                            with self.assertRaisesRegex(
                                    backup_db.BackupError,
                                    r"%s WinError %d" % (api_name, error)):
                                backup_db.run_backup(source, target)
                self.assertEqual(sorted(os.listdir(target)),
                                 sorted([backup_db.LOCK_FILENAME,
                                         backup_db.ALERT_FAILURE_FILENAME]))
                print("INJECTED", api_name, error, "no published backup or marker")
            finally:
                conn.close()

    def test_create_file_failure(self):
        self.check_api_failure("CreateFileW", 2)

    def test_flush_file_buffers_failure(self):
        self.check_api_failure("FlushFileBuffers", 5)

    def test_close_handle_failure(self):
        self.check_api_failure("CloseHandle", 6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
