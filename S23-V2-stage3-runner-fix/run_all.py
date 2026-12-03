"""Run P1–P7 and retain separate, write-once evidence for each invocation."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import sqlite3
import subprocess
import sys
import traceback
import uuid

SCRIPTS = [
    ("P1", "exp_p1_claim_lease_fencing.py"),
    ("P2", "exp_p2_mutex_paths.py"),
    ("P3", "exp_p3_e_steps.py"),
    ("P4", "exp_p4_clock.py"),
    ("P5", "exp_p5_liveness.py"),
    ("P6", "exp_p6_alert.py"),
    ("P7", "exp_p7_backup_wal.py"),
]


def now():
    return datetime.now(timezone.utc).isoformat()


def record(path, data):
    with path.open("x", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")


def inventory(root):
    result = {}
    for directory, dirs, files in os.walk(root, followlinks=False, onerror=_raise):
        for name in dirs + files:
            path = Path(directory, name)
            if path.is_symlink() or getattr(path.lstat(), "st_file_attributes", 0) & 1024:
                raise ValueError(f"Reparse point in work directory: {path}")
        for name in files:
            path = Path(directory, name)
            with path.open("rb") as handle:
                result[path.relative_to(root).as_posix()] = hashlib.file_digest(handle, "sha256").hexdigest()
    return result


def _raise(error):
    raise error


def run(workdir, evidence, run_id, scripts=SCRIPTS, here=None):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", run_id):
        raise ValueError("Invalid run ID")
    scripts_dir = here if here is not None else Path(__file__).resolve().parent.parent / "S23-V2-phase3"
    workdir, evidence = workdir.resolve(), evidence.resolve()
    if workdir == evidence or workdir in evidence.parents or evidence in workdir.parents:
        raise ValueError("Work and evidence directories must be separate")
    evidence.mkdir(parents=True, exist_ok=True)
    out = evidence / run_id
    out.mkdir()  # Atomic reservation; no existing directory is opened for writing.
    state = {"run_id": run_id, "started": now(), "workdir": str(workdir),
             "environment": {"python": sys.version, "sqlite": sqlite3.sqlite_version,
                             "platform": platform.platform()}, "packages": {}}
    record(out / "start.json", state)
    before = None
    stage = "preflight"
    exit_code = 1
    try:
        missing = [name for _, name in scripts if not (scripts_dir / name).is_file()]
        if missing:
            raise FileNotFoundError(f"Missing experiment scripts in {scripts_dir}: {', '.join(missing)}")
        workdir.mkdir(parents=True, exist_ok=True)
        before = inventory(workdir)
        record(out / "before.json", before)
        for pkg, script in scripts:
            stage = pkg
            record(out / f"{pkg}-start.json", {"script": script, "at": now()})
            stdout = out / f"{pkg}-stdout.log"
            stderr = out / f"{pkg}-stderr.log"
            with stdout.open("xb") as output, stderr.open("xb") as errors:
                proc = subprocess.run([sys.executable, str(scripts_dir / script), str(workdir)],
                                      stdout=output, stderr=errors, timeout=600)
            output_text = stdout.read_bytes()
            entry = {"script": script, "exit_code": proc.returncode,
                     "stdout_log": stdout.name, "stderr_log": stderr.name}
            entry.update({label.lower(): output_text.count(f"[{label}]".encode())
                          for label in ("PASS", "FAIL", "DEFER")})
            state["packages"][pkg] = entry
            record(out / f"{pkg}-result.json", entry)
            print(f"{run_id} {pkg} exit={proc.returncode} stdout={stdout}", flush=True)
        exit_code = int(any(p["exit_code"] or p["fail"] for p in state["packages"].values()))
        stage = "complete"
    except (Exception, KeyboardInterrupt):
        state["error"] = traceback.format_exc()
        print(state["error"], file=sys.stderr)
    finally:
        state.update(last_stage=stage, finished=now())
        if before is not None:
            try:
                after = inventory(workdir)
                record(out / "after.json", after)
                record(out / "changes.json", {
                    "added": sorted(after.keys() - before.keys()),
                    "deleted": sorted(before.keys() - after.keys()),
                    "modified": sorted(k for k in before.keys() & after.keys() if before[k] != after[k]),
                })
            except Exception:
                exit_code = 1
                state["inventory_error"] = traceback.format_exc()
        state["exit_code"] = exit_code
        state["totals"] = {k: sum(p[k] for p in state["packages"].values())
                           for k in ("pass", "fail", "defer")}
        record(out / "summary.json", state)
    return exit_code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workdir", type=Path)
    parser.add_argument("--evidence", type=Path, default=Path(__file__).resolve().parent / "logs")
    parser.add_argument("--run-id")
    args = parser.parse_args()
    run_id = args.run_id if args.run_id is not None else (
        datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex)
    try:
        return run(args.workdir, args.evidence, run_id)
    except (OSError, ValueError) as error:
        print(f"{run_id}: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

