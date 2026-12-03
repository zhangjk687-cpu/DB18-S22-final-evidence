"""第三阶段总运行器：依次运行 P1～P7 实验脚本（各为独立子进程），
保存完整 stdout、每项退出码、运行环境信息，汇总生成 summary.json。

运行：python3 run_all.py <workdir>
退出码：0=全部实验脚本通过（DEFER 项不计入失败）；非 0=有失败。
"""
import json
import os
import platform
import sqlite3
import subprocess
import sys

SCRIPTS = [
    ("P1", "exp_p1_claim_lease_fencing.py"),
    ("P2", "exp_p2_mutex_paths.py"),
    ("P3", "exp_p3_e_steps.py"),
    ("P4", "exp_p4_clock.py"),
    ("P5", "exp_p5_liveness.py"),
    ("P6", "exp_p6_alert.py"),
    ("P7", "exp_p7_backup_wal.py"),
]


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    workdir = sys.argv[1] if len(sys.argv) > 1 else "/tmp/s23v2_p3"
    outdir = os.path.join(here, "logs")
    os.makedirs(workdir, exist_ok=True)
    os.makedirs(outdir, exist_ok=True)
    env = {
        "python": sys.version.split()[0],
        "python_full": sys.version,
        "sqlite": sqlite3.sqlite_version,
        "platform": platform.platform(),
    }
    print("== S23-V2 第三阶段总运行 ==")
    print("python=%s sqlite=%s" % (env["python"], env["sqlite"]))
    print("platform=%s" % env["platform"])
    print("workdir=%s" % workdir)
    summary = {"environment": env, "workdir": workdir, "packages": {}}
    overall_fail = 0
    for pkg, script in SCRIPTS:
        log_path = os.path.join(outdir, "%s_stdout.log" % script.replace(".py", ""))
        print("--- 运行 %s (%s) ---" % (pkg, script), flush=True)
        proc = subprocess.run(
            [sys.executable, os.path.join(here, script), workdir],
            capture_output=True, text=True, timeout=600)
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(proc.stdout)
            if proc.stderr:
                f.write("\n--- stderr ---\n")
                f.write(proc.stderr)
        n_pass = proc.stdout.count("[PASS]")
        n_fail = proc.stdout.count("[FAIL]")
        n_defer = proc.stdout.count("[DEFER]")
        print("%s 退出码=%d PASS=%d FAIL=%d DEFER=%d 日志=%s" % (
            pkg, proc.returncode, n_pass, n_fail, n_defer, log_path), flush=True)
        summary["packages"][pkg] = {
            "script": script, "exit_code": proc.returncode,
            "pass": n_pass, "fail": n_fail, "defer": n_defer,
            "stdout_log": os.path.basename(log_path),
        }
        if proc.returncode != 0:
            overall_fail += 1
    totals = {k: sum(v[k] for v in summary["packages"].values())
              for k in ("pass", "fail", "defer")}
    summary["totals"] = totals
    with open(os.path.join(outdir, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2, ensure_ascii=False)
    print("== 总计：PASS=%d FAIL=%d DEFER=%d，失败脚本 %d 个 ==" % (
        totals["pass"], totals["fail"], totals["defer"], overall_fail), flush=True)
    return 0 if overall_fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
