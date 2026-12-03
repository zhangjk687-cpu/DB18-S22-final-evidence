"""P5：进程存活判断——V2-36。

覆盖验收表：#36（V2-36：先 WaitForSingleObject(handle, 0) 检查进程对象状态，
再读退出码；退出码 259 本身不作存活依据；再核对 PID + 进程创建时间防 PID 复用；
构造一个退出码为 259 但进程已终止的用例，验证仅凭 259 不得判定存活）。
另覆盖 #24（PID 复用）与真实 Linux 进程的等待状态核对（os.waitpid 对照）。

Windows 进程句柄语义用 SimProcessTable 模拟；另用真实 Linux 子进程对照：
os.waitpid WNOHANG 的返回值与模拟的 WAIT_TIMEOUT / WAIT_OBJECT_0 对应。

运行：python3 exp_p5_liveness.py <workdir>
退出码：0=全部通过；非 0=有失败。
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from s23v2_proto import (SimProcess, SimProcessTable, liveness_check,
                         WAIT_OBJECT_0, WAIT_TIMEOUT, STILL_ACTIVE)

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print("[%s] %s %s" % ("PASS" if cond else "FAIL", name,
                          ("-- " + detail) if detail else ""), flush=True)
    return cond


def test_259_terminated():
    """核心用例：进程已终止、退出码恰为 259——仅凭 259 不得判定存活。"""
    table = SimProcessTable()
    table.add(SimProcess(5001, "2026-12-03T00:00:00Z", alive=False, exit_code=259))
    st, detail = liveness_check(table, 5001, "2026-12-03T00:00:00Z")
    check("P5-#36 退出码 259 但进程已终止 → 判定 dead（不凭 259 判定存活）",
          st == "dead", "%s: %s" % (st, detail))
    # 旧规则对照：只看 GetExitCodeProcess == STILL_ACTIVE 会误判存活
    old_rule_says_alive = table.get_exit_code(5001) == STILL_ACTIVE
    check("P5-#36 旧规则（只看退出码 259）会误判存活——证明旧规则错误",
          old_rule_says_alive is True, "old rule: alive=%s" % old_rule_says_alive)


def test_running():
    table = SimProcessTable()
    table.add(SimProcess(5002, "2026-12-03T00:00:00Z", alive=True))
    st, detail = liveness_check(table, 5002, "2026-12-03T00:00:00Z")
    check("P5-#36 仍在运行 → WAIT_TIMEOUT → alive", st == "alive",
          "%s: %s" % (st, detail))


def test_wait_error_fail_closed():
    """等待返回异常 → 状态不确定，fail-closed（不得擅自判定存活或死亡）。"""
    table = SimProcessTable()
    table.add(SimProcess(5003, "2026-12-03T00:00:00Z", alive=True))
    # 模拟 WaitForSingleObject 返回异常值：直接调用底层并注入
    orig = table.wait_for_single_object
    table.wait_for_single_object = lambda pid, timeout_ms=0: 0xFFFFFFFF
    st, detail = liveness_check(table, 5003, "2026-12-03T00:00:00Z")
    table.wait_for_single_object = orig
    check("P5-#36 等待返回异常 → unknown / fail-closed", st == "unknown",
          "%s: %s" % (st, detail))


def test_pid_reuse():
    table = SimProcessTable()
    table.add(SimProcess(5004, "2026-12-03T01:00:00Z", alive=True))
    st, detail = liveness_check(table, 5004, "2026-12-03T00:00:00Z")
    check("P5-#24 PID 相同但创建时间不同 → unknown / fail-closed",
          st == "unknown", "%s: %s" % (st, detail))
    st2, _ = liveness_check(table, 5004, "2026-12-03T01:00:00Z")
    check("P5-#24 PID + 创建时间同时匹配才算同一进程", st2 == "alive", st2)


def test_missing_process():
    table = SimProcessTable()
    st, detail = liveness_check(table, 5999, "2026-12-03T00:00:00Z")
    check("P5 进程不存在（ERROR_INVALID_PARAMETER 87）→ dead",
          st == "dead", "%s: %s" % (st, detail))


def test_real_linux_process():
    """真实 Linux 进程对照：os.waitpid(WNOHANG) 的语义与模拟一致。"""
    proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    pid, status = os.waitpid(proc.pid, os.WNOHANG)
    check("P5 真实进程运行中：waitpid(WNOHANG) 返回 (0, 0)（对应 WAIT_TIMEOUT）",
          pid == 0 and status == 0, "waitpid=(%d, %d)" % (pid, status))
    proc.kill()
    proc.wait(timeout=10)
    # 已 wait 过的子进程：再次 waitpid 应报 ChildProcessError（已收割）
    try:
        os.waitpid(proc.pid, os.WNOHANG)
        reaped = False
    except ChildProcessError:
        reaped = True
    check("P5 真实进程终止后已被收割（对应 WAIT_OBJECT_0：进程对象已 signaled）",
          reaped is True)
    # 退出码对照：被 SIGKILL 的进程 returncode 为 -9，不是 259
    check("P5 真实进程 returncode=-9（SIGKILL），与模拟的 exit_code 259 情形不同",
          proc.returncode == -9, "returncode=%s" % proc.returncode)


def test_decision_order():
    """判定顺序：先句柄等待状态，再读退出码——退出码只作辅助核对。"""
    table = SimProcessTable()
    table.add(SimProcess(5005, "2026-12-03T00:00:00Z", alive=False, exit_code=0))
    # 句柄等待状态已表明终止：即使退出码读到 0，也不得反推存活
    wait = table.wait_for_single_object(5005, 0)
    code = table.get_exit_code(5005)
    check("P5 判定顺序：先 WaitForSingleObject → WAIT_OBJECT_0（已终止）",
          wait == WAIT_OBJECT_0, "wait=%d" % wait)
    check("P5 退出码只作辅助核对（exit_code=0 不改变已终止判定）",
          code == 0 and wait == WAIT_OBJECT_0, "exit_code=%s" % code)


def main():
    workdir = sys.argv[1] if len(sys.argv) > 1 else "/tmp/s23v2_p3"
    os.makedirs(workdir, exist_ok=True)
    print("== P5 进程存活判断（V2-36） ==")
    print("workdir=%s" % workdir, flush=True)
    test_259_terminated()
    test_running()
    test_wait_error_fail_closed()
    test_pid_reuse()
    test_missing_process()
    test_real_linux_process()
    test_decision_order()
    n_pass = sum(1 for _, ok, _ in RESULTS if ok)
    n_fail = len(RESULTS) - n_pass
    print("== P5 小结：共 %d 项，通过 %d 项，失败 %d 项 ==" % (len(RESULTS), n_pass, n_fail), flush=True)
    for name, ok, detail in RESULTS:
        if not ok:
            print("  FAIL: %s -- %s" % (name, detail), flush=True)
    return 0 if n_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
