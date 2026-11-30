#!/usr/bin/env python3
"""V1.3 工作台数据库备份脚本（DB-18，S22 主方法：SQLite Backup API）.

部署位置：07-工作台\\backend\\backup_db.py
运行身份：KaigeWorkbench（计划任务），只用 Python 标准库。
兼容：Python 3.12 / 3.13 / 3.14。

严格 8 步顺序（任何一步失败都不得生成 .done，并清理临时文件）：
  0. 抢单实例锁（目标目录内 `kaige_b2b_leads-backup.lock`，非阻塞；
     抢不到立即干净失败，绝不排队等待）
  1. 创建临时备份文件（目标目录内，mkstemp 唯一命名）
  2. sqlite3.Connection.backup() 完成备份；WAL 模式目标连接执行
     PRAGMA wal_checkpoint(TRUNCATE) 并核验 (busy, log) 均为 0；
     非 WAL 模式跳过检查点核验（无 WAL 可检查点，见 _wal_checkpoint）
  3. 关闭源连接与目标连接；随后 fsync 临时备份文件 + 目标目录
  4. 独立打开备份文件（新连接，只读）
  5. PRAGMA integrity_check，严格要求恰好一条记录且为 ok；
     附属文件（-wal/-shm/-journal）清理失败即停止发布
  6. 计算备份文件 SHA-256
  7. 原子创建正式备份文件（os.link 硬链接；目标已存在则失败，
     绝不覆盖；不用 os.replace）；链接后 fsync 目标目录
  8. 最后生成 .done 文件（内容：备份文件名、备份文件 SHA-256、UTC 时间、
     源库路径、integrity_check 结果；先写临时标记，fsync 临时标记文件
     + 目标目录，再原子创建，已存在则失败；链接后 fsync 目标目录）

正式备份文件名须通过防路径穿越校验（单个文件名，不含任何路径分隔符）；
临时文件删除失败、附属文件清理失败一律发告警（不静默吞掉），
附属文件清理失败还须阻止发布。

失败告警：写 Windows Event Log（来源名 KaigeBackup），Windows 下用标准库
ctypes 调原生 API（RegisterEventSourceW / ReportEventW /
DeregisterEventSource，三处调用均已显式设置 argtypes / restype，
HANDLE、BOOL、WORD、DWORD、LPCWSTR 类型按 Windows API 签名定义；
库对象取法为 ctypes.WinDLL("advapi32", use_last_error=True)，
use_last_error 须在取库时指定——给函数对象设普通属性无效，
已在 CPython 3.12.3 / 3.14.7 源码与实测中核实；wintypes 用
from ctypes import wintypes as wt 显式导入，仅 import ctypes 时
ctypes.wintypes 未加载）；运行时不要求临时管理员权限，不写注册表。
告警写入失败时走独立错误记录机制：stderr + 目标目录内的独立告警失败
记录文件（`<目标目录>/kaigebackup-alert-failures.log`，即 incoming\\ 内；
KaigeWorkbench 在 incoming\\ 有新建文件权限，在 06-备份\\ 根目录只有 RX，
所以告警失败记录绝不能写到父目录），绝不是 .done，绝不为写告警而给
KaigeBackup 工作台 logs 目录写权限。

注意：本脚本只在备份目标目录内写文件（临时文件、正式备份、.done、
单实例锁文件、告警失败记录文件）；正式代码目录设为只读后，服务账户
只需读取和执行本脚本。

Event Log 来源注册说明（Microsoft Learn《Event Sources》）：
未在注册表登记来源时，RegisterEventSource 仍会成功并把事件写入
Application 日志，但事件查看器因无消息文件无法显示描述，只显示
“The description for Event ID (0) in Source (KaigeBackup) cannot be
found”。因此部署时须由管理员一次性注册来源（待批部署步骤，见交付
说明 §九；本脚本不写注册表、不要求临时管理员权限）。注册后事件描
述方可正常显示；注册状态与真实写入证据须在 Windows 10 64 位本机
验证（Codex 执行，见交付说明 §九）。
"""

import argparse
import ctypes
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
from ctypes import wintypes as wt
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------

EVENT_SOURCE_NAME = "KaigeBackup"
ALERT_FAILURE_FILENAME = "kaigebackup-alert-failures.log"
LOCK_FILENAME = "kaige_b2b_leads-backup.lock"
BACKUP_NAME_PREFIX = "kaige_b2b_leads"
DONE_SUFFIX = ".done"
TEMP_SUFFIX = ".tmp"

# Windows Event Log 写入失败时的最近一次 Win32 错误码（诊断用；
# 仅 Windows 下 _report_event_log() 写入，Linux 上恒为 None）。
_LAST_EVENT_LOG_ERROR = None


class BackupError(Exception):
    """备份失败（任一步失败均抛此异常，且不留有效 .done）。"""


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

def _utc_now_iso():
    """UTC 时间，ISO 8601 到秒，带 Z 后缀。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _backup_filename():
    """正式备份文件名：带 UTC 日期时间到秒。"""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return "%s-%s.db" % (BACKUP_NAME_PREFIX, stamp)


def _sha256_file(path):
    """计算文件 SHA-256（分块读，不整文件进内存）。"""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _ro_uri(path):
    """只读 SQLite URI（pathlib.Path.resolve().as_uri()，中文/空格/特殊字符安全）。

    as_uri() 生成 file:///… 形式并做 percent-encode；resolve() 先把路径
    变为绝对路径（含解析符号链接）。Linux 下生成 file:///…；
    Windows 下中文 D 盘路径生成 file:///D:/… 形式，须在 Windows 本机
    实测中文 D 盘路径能打开（见交付说明 §九）。
    """
    return Path(path).resolve().as_uri() + "?mode=ro"


def _remove_quietly(path):
    """安静删除单个文件（不存在或删失败都不抛异常）。

    返回 True 表示文件已不存在或已删除，False 表示删除失败
    （调用方按需决定是否告警）。
    """
    if not path:
        return True
    try:
        os.unlink(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return True


def _remove_db_sidecars(path):
    """删除数据库文件的附属文件：-wal / -shm / -journal。

    只读验证连接会在 WAL 模式库旁创建 -shm / -wal；验证结束、连接已关
    闭后，这些附属文件是 stale 的，必须清理，否则目标目录会残留
    以临时文件名命名的 -shm / -wal。
    返回 True 表示全部已删或本来就不存在，False 表示至少一个删失败。
    """
    if not path:
        return True
    ok = True
    for suffix in ("-wal", "-shm", "-journal"):
        if not _remove_quietly(path + suffix):
            ok = False
    return ok


def _remove_db_sidecars_strict(path):
    """主流程用：附属文件清理失败即抛 BackupError，阻止发布。

    GT 第三轮附加项：附属文件清理失败不要静默吞掉后继续发布。
    """
    if not _remove_db_sidecars(path):
        raise BackupError(
            "附属文件清理失败，停止发布：%s（-wal/-shm/-journal 未删净）"
            % path)


def _remove_or_alert(path, target_dir, what):
    """删除单个文件；删除失败时发告警（不静默吞掉）。

    GT 第三轮附加项：临时文件删除失败应告警。返回 True 表示文件
    已不存在或已删除，False 表示删除失败（已告警）。
    本函数永不抛异常（_alert_failure 本身不抛异常）。
    """
    if not path:
        return True
    if _remove_quietly(path):
        return True
    _alert_failure(target_dir, "%s删除失败：%s" % (what, path))
    return False


def _fsync_file(path):
    """把单个文件的数据刷到磁盘（fsync）；失败抛 BackupError。

    以 O_RDWR 打开：Windows 下 FlushFileBuffers 要求可写句柄，
    O_RDONLY 打开后 fsync 会报访问被拒绝。
    """
    try:
        fd = os.open(path, os.O_RDWR)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as exc:
        raise BackupError("文件同步失败：%s（%s）" % (path, exc))


def _fsync_windows_dir(path):
    """Flush a directory on Windows using a writable directory handle."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID,
                       wt.DWORD, wt.DWORD, wt.HANDLE]
    create.restype = wt.HANDLE
    for function in (kernel.FlushFileBuffers, kernel.CloseHandle):
        function.argtypes = [wt.HANDLE]
        function.restype = wt.BOOL

    generic_write = 0x40000000
    share_read_write_delete = 7
    open_existing = 3
    backup_semantics = 0x02000000
    handle = create(os.fsdecode(path), generic_write, share_read_write_delete,
                    None, open_existing, backup_semantics, None)
    if handle == ctypes.c_void_p(-1).value:
        raise BackupError("目录同步失败：%s (CreateFileW WinError %d)"
                          % (path, ctypes.get_last_error()))
    flush_error = None
    close_error = None
    try:
        if not kernel.FlushFileBuffers(handle):
            flush_error = ctypes.get_last_error()
    finally:
        if not kernel.CloseHandle(handle):
            close_error = ctypes.get_last_error()
    errors = []
    if flush_error is not None:
        errors.append("FlushFileBuffers WinError %d" % flush_error)
    if close_error is not None:
        errors.append("CloseHandle WinError %d" % close_error)
    if errors:
        raise BackupError("目录同步失败：%s (%s)" % (path, "; ".join(errors)))


def _fsync_dir(path):
    """Synchronize directory metadata or fail closed."""
    if sys.platform == "win32":
        _fsync_windows_dir(path)
        return
    try:
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError as exc:
        raise BackupError("目录同步失败：%s（%s）" % (path, exc))


def _wal_checkpoint(conn):
    """对目标连接执行 WAL 检查点并核验结果（仅 WAL 模式）。

    先读 PRAGMA journal_mode，再决定是否执行检查点核验：
    - WAL 模式：执行 PRAGMA wal_checkpoint(TRUNCATE)，返回
      (busy, log, checkpointed)；busy 必须为 0（无其他连接持有写
      锁），log 必须为 0（检查点完成、WAL 已截断）。任一不满足即
      抛 BackupError，停止发布、不生成 .done。
    - 非 WAL 模式（如 delete）：库没有 WAL 文件可检查点，直接跳过
      核验。实测依据（Python 3.12.3 / 3.14.7，SQLite 3.45.1，
      2026-11-30 第四轮实测）：非 WAL 库上
      PRAGMA wal_checkpoint(TRUNCATE) 返回 (0, -1, -1)，其中
      log=-1、checkpointed=-1 是“无 WAL”的哨兵值，不是失败；
      旧代码把 log != 0 一律判失败，会误拒绝非 WAL 模式的正常库。
      注意：旧注释“非 WAL 模式的库返回 (0, 0, 0)”是错的，实测
      为 (0, -1, -1)，第四轮已更正。
    其他异常返回值一律 fail-closed：journal_mode 查不到、WAL 模式
    下检查点无返回、busy 或 log 非 0（含 WAL 模式下返回的 -1），
    全部抛 BackupError。
    """
    mode_row = conn.execute("PRAGMA journal_mode").fetchone()
    if mode_row is None:
        raise BackupError("journal_mode 无返回结果")
    if mode_row[0] != "wal":
        # 非 WAL 模式：无 WAL 可检查点，跳过核验（见上文实测依据）。
        return
    row = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    if row is None:
        raise BackupError("wal_checkpoint 无返回结果")
    busy, log_frames, checkpointed = row[0], row[1], row[2]
    if busy != 0 or log_frames != 0:
        raise BackupError(
            "wal_checkpoint 未完成（busy=%s，WAL 剩余帧 log=%s，"
            "已检查点 checkpointed=%s），停止发布"
            % (busy, log_frames, checkpointed))


def _validate_backup_name(name):
    """正式备份文件名防路径穿越：必须是单个文件名，不含任何路径分隔符。

    拒绝：空串、含 / 或 \\、含 NUL、为 . 或 ..、绝对路径、Windows
    盘符开头（C:…）。生成的文件名（kaige_b2b_leads-YYYYMMDD-HHMMSS.db）
    天然通过；含 .. 但无分隔符的普通文件名（如 kaige_b2b_leads-..db）
    是合法单文件名，允许。
    """
    if not isinstance(name, str) or not name:
        raise BackupError("backup_name 非法：须为非空文件名")
    if "\x00" in name or "/" in name or "\\" in name:
        raise BackupError("backup_name 非法（含路径分隔符或 NUL）：%s" % name)
    if name in (".", "..") or os.path.isabs(name):
        raise BackupError("backup_name 非法：%s" % name)
    if len(name) >= 2 and name[1] == ":" and name[0].isalpha():
        raise BackupError("backup_name 非法（Windows 盘符）：%s" % name)


def _verify_backup(path):
    """独立打开备份文件并执行完整性检查。

    严格要求：integrity_check 必须恰好返回一条记录且为 'ok'，
    否则抛 BackupError。损坏时 SQLite 可能返回多条错误行，只读
    首行会漏掉后面的错误；零行、非 ok 同样失败。
    返回 'ok'。打开方式为只读，不对备份文件做任何写操作。
    """
    conn = sqlite3.connect(_ro_uri(path), uri=True, timeout=30)
    try:
        rows = conn.execute("PRAGMA integrity_check").fetchall()
    finally:
        conn.close()
    if len(rows) != 1 or rows[0][0] != "ok":
        detail = "; ".join(str(r[0]) for r in rows[:5])
        if len(rows) > 5:
            detail += "; …（共 %d 行）" % len(rows)
        raise BackupError(
            "integrity_check 未通过：%s（返回 %d 行：%s）"
            % (path, len(rows), detail))
    return "ok"


# ---------------------------------------------------------------------------
# 失败告警：Windows Event Log（ctypes）+ 独立失败记录
# ---------------------------------------------------------------------------

def _report_event_log(message):
    """尝试把告警写入 Windows Event Log，来源名 KaigeBackup。

    Windows 下用标准库 ctypes 调原生 API（RegisterEventSourceW /
    ReportEventW / DeregisterEventSource）。库对象取法为
    ctypes.WinDLL("advapi32", use_last_error=True)，三处调用均已
    显式设置 argtypes / restype（GT 2026-11-30 第三轮整改）：
    RegisterEventSourceW 返回 HANDLE（64 位上 ctypes 默认 C int 会
    截断句柄，必须显式声明）；ReportEventW / DeregisterEventSource
    返回 BOOL；参数按 Windows API 签名声明（WORD / DWORD /
    LPCWSTR / PSID / LPVOID）。句柄用后在 finally 里正确关闭。
    不写注册表，运行时不要求临时管理员权限。
    返回 True 表示告警已写入 Event Log；返回 False 表示写入失败或
    当前平台不是 Windows（调用方走独立失败记录分支）。
    失败时把 Win32 错误码记入 _LAST_EVENT_LOG_ERROR 供告警原因引用。
    本函数永不抛异常。
    """
    global _LAST_EVENT_LOG_ERROR
    if sys.platform != "win32":
        return False
    try:
        # use_last_error 必须在取库对象时指定：WinDLL("advapi32",
        # use_last_error=True)；给函数对象设普通属性
        #（advapi32.ReportEventW.use_last_error = True）无效——
        # _FuncPtr 的类型字典里没有 use_last_error，赋值只是在实例
        # __dict__ 里放一个普通属性，不影响 C 层标志位（已在 CPython
        # 3.12.3 / 3.14.7 源码与实测中核实：标志位在 CDLL.__init__
        # 时由 use_last_error 参数合入 _func_flags_）。
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        # wintypes 已在模块顶层显式导入（from ctypes import wintypes
        # as wt）：仅 import ctypes 不保证 ctypes.wintypes 已加载
        #（两版本实测均为 AttributeError），不能写 ctypes.wintypes。
        # RegisterEventSourceW(LPCWSTR lpUNCServerName, LPCWSTR lpSourceName)
        #   -> HANDLE
        advapi32.RegisterEventSourceW.restype = wt.HANDLE
        advapi32.RegisterEventSourceW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
        # ReportEventW(HANDLE hEventLog, WORD wType, WORD wCategory,
        #   DWORD dwEventID, PSID lpUserSid, WORD wNumStrings,
        #   DWORD dwDataSize, LPCWSTR *lpStrings, LPVOID lpRawData) -> BOOL
        advapi32.ReportEventW.restype = wt.BOOL
        advapi32.ReportEventW.argtypes = [
            wt.HANDLE, wt.WORD, wt.WORD, wt.DWORD,
            wt.LPVOID, wt.WORD, wt.DWORD,
            ctypes.POINTER(wt.LPCWSTR), wt.LPVOID,
        ]
        # DeregisterEventSource(HANDLE hEventLog) -> BOOL
        advapi32.DeregisterEventSource.restype = wt.BOOL
        advapi32.DeregisterEventSource.argtypes = [wt.HANDLE]

        handle = advapi32.RegisterEventSourceW(None, EVENT_SOURCE_NAME)
        if not handle:
            _LAST_EVENT_LOG_ERROR = ctypes.get_last_error()
            return False
        try:
            # EVENTLOG_ERROR_TYPE = 1；事件 ID 0（未在注册表登记消息资源时
            # 系统仍可记录事件，描述显示为通用文本——见模块 docstring）。
            strings = (wt.LPCWSTR * 1)(message)
            ok = advapi32.ReportEventW(
                handle, 1, 0, 0, None, 1, 0, strings, None
            )
            if not ok:
                _LAST_EVENT_LOG_ERROR = ctypes.get_last_error()
            return bool(ok)
        finally:
            advapi32.DeregisterEventSource(handle)
    except Exception:
        return False


def _record_alert_failure(target_dir, reason, message):
    """告警写入失败时的独立错误记录机制。

    写两处：stderr（立即可见）+ 目标目录内的独立告警失败记录文件
    （`<目标目录>/kaigebackup-alert-failures.log`，即 incoming\\ 内，
    追加写）。该位置是 GT 2026-11-30 P0 整改后的位置：执行脚本的
    KaigeWorkbench 在 incoming\\ 有 (RX,WD)+(OI)(W,D) 可新建文件，
    在 06-备份\\ 根目录只有 RX；旧位置（目标目录的父目录）写不进去，
    已废除。
    绝不是 .done 文件。任一处写失败都不抛异常（stderr 已尽力）。
    返回 True 表示失败记录文件写成功，False 表示只写了 stderr。
    """
    line = "%s [KaigeBackup alert failure] %s | %s\n" % (
        _utc_now_iso(), reason, message.replace("\n", " "))
    try:
        sys.stderr.write(line)
        sys.stderr.flush()
    except Exception:
        pass
    failure_path = os.path.join(os.path.abspath(target_dir),
                                ALERT_FAILURE_FILENAME)
    try:
        with open(failure_path, "a", encoding="utf-8") as f:
            f.write(line)
        return True
    except Exception:
        return False


def _alert_failure(target_dir, message):
    """备份失败时发出告警：先试 Windows Event Log，失败则走独立记录。"""
    if _report_event_log(message):
        return
    reason = "Event Log 写入失败或当前平台非 Windows"
    if sys.platform == "win32" and _LAST_EVENT_LOG_ERROR:
        reason += "（Windows 错误码：%d）" % _LAST_EVENT_LOG_ERROR
    _record_alert_failure(target_dir, reason, message)


# ---------------------------------------------------------------------------
# 单实例锁（GT 2026-11-30 整改：并发保护）
# ---------------------------------------------------------------------------

def _acquire_lock(target_dir):
    """抢单实例锁：目标目录内建锁文件，非阻塞抢占。

    Windows 用 msvcrt.locking（LK_NBLCK），Linux 用 fcntl.flock
    （LOCK_EX | LOCK_NB）。抢不到立即抛 BackupError，不等待、不排队。
    锁随进程持有：进程退出或崩溃时操作系统自动释放；锁文件本身常驻
    目标目录、不删除（删锁文件会引入竞态：两个进程可能各锁各的已删
    索引节点）。返回已打开的文件描述符，调用方负责关闭（_release_lock）。
    锁文件不是临时备份文件：KaigeBackup 的定期任务只处理带 .done 的
    .db 文件，不得把 .lock 当未完成临时文件删除。
    """
    lock_path = os.path.join(target_dir, LOCK_FILENAME)
    try:
        fd = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o644)
    except OSError as exc:
        raise BackupError(
            "无法创建单实例锁文件：%s（%s）" % (lock_path, exc))
    try:
        if sys.platform == "win32":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (OSError, IOError):
        try:
            os.close(fd)
        except OSError:
            pass
        raise BackupError(
            "已有备份任务正在运行（单实例锁被占用：%s），拒绝并发启动"
            % lock_path)
    return fd


def _release_lock(fd):
    """释放单实例锁并关闭文件描述符（锁文件本身保留，不删除）。"""
    if fd is None:
        return
    try:
        if sys.platform == "win32":
            import msvcrt
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        else:
            import fcntl
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# 备份主流程（严格 8 步）
# ---------------------------------------------------------------------------

def run_backup(source_db, target_dir, backup_name=None, _test_hook=None):
    """执行一次备份，严格按 8 步顺序。

    参数：
      source_db    源数据库文件路径（只读打开，绝不写入源库）
      target_dir   备份目标目录（须已存在；临时文件、正式备份、.done 均在此）
      backup_name  可选：固定正式备份文件名（默认按 UTC 时间自动生成；
                   仅供测试使用；须通过防路径穿越校验：单个文件名，
                   不含任何路径分隔符）
      _test_hook   可选：测试专用钩子，签名 _test_hook(stage, temp_path)，
                   在 "before_backup"（备份前）与 "after_backup"（备份
                   完成、验证前）两个时点调用；生产调用一律传 None

    成功返回 dict：backup_filename / backup_path / sha256 / utc_time /
    source_db / integrity_check / done_path。
    任何一步失败抛 BackupError，且不留有效 .done、不留临时文件；
    第 8 步失败时连已创建的正式备份文件一并清理（原子失败）；
    第 8 步链接后若目录同步失败，已链接的 .done 一并清理。
    第 0 步先抢单实例锁（目标目录内 kaige_b2b_leads-backup.lock，
    非阻塞；抢不到立即干净失败）；第 7 步与第 8 步用 os.link 原子
    创建目标文件（已存在则失败，绝不覆盖）。
    """
    temp_path = None
    linked = False
    done_linked = False
    final_path = None
    done_path = None
    lock_fd = None
    src_conn = None
    dst_conn = None
    try:
        if not os.path.isfile(source_db):
            raise BackupError("源数据库不存在或不是文件：%s" % source_db)
        if not os.path.isdir(target_dir):
            raise BackupError("备份目标目录不存在或不是目录：%s" % target_dir)

        final_name = backup_name if backup_name is not None \
            else _backup_filename()
        # 防路径穿越：正式备份文件名必须是单个文件名（校验在抢锁前，
        # 非法名字直接干净失败，不占锁）。
        _validate_backup_name(final_name)
        final_path = os.path.join(target_dir, final_name)
        done_path = final_path + DONE_SUFFIX

        # ⓪ 抢单实例锁（目标目录内；抢不到立即干净失败，不等待）
        lock_fd = _acquire_lock(target_dir)

        if os.path.isfile(final_path):
            raise BackupError("正式备份文件已存在，拒绝覆盖：%s" % final_path)
        if os.path.isfile(done_path):
            raise BackupError(".done 标记已存在，拒绝覆盖：%s" % done_path)

        utc_time = _utc_now_iso()
        # ① 创建临时备份文件（目标目录内，唯一命名）
        fd, temp_path = tempfile.mkstemp(
            prefix=final_name + ".", suffix=TEMP_SUFFIX, dir=target_dir)
        os.close(fd)

        # ② 用 SQLite Backup API 完成备份（源连接只读打开）
        if _test_hook is not None:
            _test_hook("before_backup", temp_path)
        src_conn = sqlite3.connect(_ro_uri(source_db), uri=True, timeout=30)
        dst_conn = sqlite3.connect(temp_path, timeout=30)
        src_conn.backup(dst_conn)
        # 备份写完后把目标连接的 WAL 检查点进主文件，保证备份是单一
        # 完整 .db 文件（关闭后目标目录不应残留 -wal）；WAL 模式下
        # 检查点结果必须核验（busy 与 log 均为 0），否则停止发布；
        # 非 WAL 模式目标连接跳过检查点核验（无 WAL 可检查点，
        # 见 _wal_checkpoint）。
        _wal_checkpoint(dst_conn)

        # ③ 关闭源连接与目标连接
        dst_conn.close()
        dst_conn = None
        src_conn.close()
        src_conn = None

        # 临时备份文件写完后做 fsync（文件 + 目录），同步失败即
        # 停止发布、不生成 .done（GT 第三轮第 6 项）。
        _fsync_file(temp_path)
        _fsync_dir(target_dir)

        # 测试专用钩子：备份完成、验证之前（仅测试注入故障用）
        if _test_hook is not None:
            _test_hook("after_backup", temp_path)

        # ④ 独立打开备份文件（新连接，只读）
        # ⑤ PRAGMA integrity_check，严格要求恰好一条记录且为 ok
        #（_verify_backup 内核验并在不满足时抛 BackupError）。
        integrity = _verify_backup(temp_path)
        # 只读验证会在 WAL 模式库旁创建 -shm / -wal 附属文件，连接已关
        # 闭，立即清理；清理失败即停止发布，不静默吞掉后继续发布
        #（GT 第三轮附加项）。
        _remove_db_sidecars_strict(temp_path)

        # ⑥ 计算备份文件 SHA-256
        sha256 = _sha256_file(temp_path)

        # ⑦ 原子创建正式备份文件：os.link 硬链接（同目录同卷），目标
        # 已存在则 FileExistsError，绝不覆盖（不用 os.replace，避免
        # 检查与重命名之间的竞态窗口被第二个任务利用）。
        try:
            os.link(temp_path, final_path)
        except FileExistsError:
            raise BackupError("正式备份文件已存在，拒绝覆盖：%s" % final_path)
        except OSError as exc:
            raise BackupError(
                "创建正式备份文件失败：%s（%s）" % (final_path, exc))
        # 链接成功后删除临时备份文件；删除失败发告警（不静默吞掉），
        # 不影响已发布的正式备份。
        _remove_or_alert(temp_path, target_dir, "临时备份文件")
        temp_path = None
        linked = True
        # 链接后同步目录（新目录项落盘）；同步失败即清理已发布文件、
        # 不留有效 .done。
        _fsync_dir(target_dir)

        # ⑧ 最后生成 .done 文件（先写临时标记再原子创建，避免写一半；
        # 同样用 os.link，已存在则失败，不覆盖）
        done_content = (
            "backup_file: %s\n"
            "sha256: %s\n"
            "utc_time: %s\n"
            "source_db: %s\n"
            "integrity_check: %s\n" % (
                final_name, sha256, utc_time,
                os.path.abspath(source_db), integrity))
        done_fd, done_temp = tempfile.mkstemp(
            prefix=final_name + ".", suffix=DONE_SUFFIX + TEMP_SUFFIX,
            dir=target_dir)
        try:
            with os.fdopen(done_fd, "w", encoding="utf-8") as f:
                f.write(done_content)
            # .done 临时文件写完后做 fsync（文件 + 目录），再链接。
            _fsync_file(done_temp)
            _fsync_dir(target_dir)
            try:
                os.link(done_temp, done_path)
            except FileExistsError:
                _remove_or_alert(done_temp, target_dir, "临时 .done 标记")
                raise BackupError(
                    ".done 标记已存在，拒绝覆盖：%s" % done_path)
            except OSError as exc:
                _remove_or_alert(done_temp, target_dir, "临时 .done 标记")
                raise BackupError(
                    "生成 .done 标记失败：%s（%s）" % (done_path, exc))
            done_linked = True
            # 链接成功后删除临时标记（os.link 不像 os.replace 那样
            # 消耗临时文件，不删会残留 *.done.tmp）；删除失败发告警。
            _remove_or_alert(done_temp, target_dir, "临时 .done 标记")
            # 链接后同步目录（新目录项落盘）。
            _fsync_dir(target_dir)
        except Exception:
            _remove_or_alert(done_temp, target_dir, "临时 .done 标记")
            raise

        return {
            "backup_filename": final_name,
            "backup_path": final_path,
            "sha256": sha256,
            "utc_time": utc_time,
            "source_db": os.path.abspath(source_db),
            "integrity_check": integrity,
            "done_path": done_path,
        }
    except Exception as exc:
        # 任一步失败：关闭已开连接，清理临时文件（含 -wal/-shm 附属）
        # 与已创建的正式文件（含已链接的 .done），发出告警，绝不留
        # 有效 .done。清理本身失败时另发告警（不静默吞掉），但不掩盖
        # 原始失败原因。
        for conn in (dst_conn, src_conn):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        _remove_or_alert(temp_path, target_dir, "临时备份文件")
        if temp_path:
            for suffix in ("-wal", "-shm", "-journal"):
                _remove_or_alert(temp_path + suffix, target_dir, "附属文件")
        if linked:
            _remove_or_alert(final_path, target_dir, "已发布的正式备份文件")
            for suffix in ("-wal", "-shm", "-journal"):
                _remove_or_alert(final_path + suffix, target_dir, "附属文件")
        if done_linked:
            _remove_or_alert(done_path, target_dir, "已发布的 .done 标记")
        message = "数据库备份失败：源库 %s，目标目录 %s，原因：%s" % (
            os.path.abspath(source_db), os.path.abspath(target_dir), exc)
        _alert_failure(target_dir, message)
        if isinstance(exc, BackupError):
            raise
        raise BackupError(str(exc))
    finally:
        # 释放单实例锁（锁文件本身保留在目标目录，不删除）。
        _release_lock(lock_fd)


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="V1.3 工作台数据库备份（SQLite Backup API，DB-18 S22 主方法）")
    parser.add_argument("--source", required=True, help="源数据库文件路径")
    parser.add_argument("--target-dir", required=True, help="备份目标目录")
    parser.add_argument("--backup-name", default=None,
                        help="固定正式备份文件名（默认按 UTC 时间生成；仅供测试）")
    args = parser.parse_args(argv)
    try:
        result = run_backup(args.source, args.target_dir,
                            backup_name=args.backup_name)
    except BackupError as exc:
        sys.stderr.write("BACKUP FAILED: %s\n" % exc)
        return 1
    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
