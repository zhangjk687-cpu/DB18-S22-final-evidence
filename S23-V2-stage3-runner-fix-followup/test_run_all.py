import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import run_all


class EvidenceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.work = self.root / "work"
        self.work.mkdir()
        self.logs = self.root / "evidence"
        self.scripts = [("P1", "fake.py")]
        self.fake = self.root / "fake.py"
        self.fake.write_text("print('[PASS] fictional')", encoding="utf-8")

    def run_fake(self, key="first"):
        return run_all.run(self.work, self.logs, key, self.scripts, self.root)

    def data(self, name, key="first"):
        return json.loads((self.logs / key / name).read_text(encoding="utf-8"))

    def test_R1_generated_ids(self):
        seen = []
        run_original = run_all.run
        argv = ["run_all.py", str(self.work), "--evidence", str(self.logs)]
        with patch.object(sys, "argv", argv), patch.object(
            run_all, "run", side_effect=lambda w, e, key: seen.append(key) or run_original(w, e, key, self.scripts, self.root)
        ):
            self.assertEqual(run_all.main(), 0)
            self.assertEqual(run_all.main(), 0)
        self.assertEqual(len(set(seen)), 2)
        for key in seen:
            self.assertEqual(self.data("start.json", key)["run_id"], key)
            self.assertTrue(self.data("start.json", key)["started"].endswith("+00:00"))

    def test_R2_separate_directories(self):
        for key in ("one", "two", "three"):
            self.assertEqual(self.run_fake(key), 0)
            self.assertEqual(self.data("P1-result.json", key)["exit_code"], 0)
            self.assertIn(b"[PASS]", (self.logs / key / "P1-stdout.log").read_bytes())

    def test_R3_conflict(self):
        (self.logs / "first").mkdir(parents=True)
        with self.assertRaises(FileExistsError):
            self.run_fake()
        self.assertEqual(list((self.logs / "first").iterdir()), [])

    def test_R4_failed_evidence_retained(self):
        self.fake.write_text("print('first fail', flush=True); raise SystemExit(7)", encoding="utf-8")
        self.assertEqual(self.run_fake(), 1)
        self.assertEqual(self.data("P1-result.json")["exit_code"], 7)
        old = run_all.inventory(self.logs / "first")
        self.fake.write_text("print('[PASS] recovered')", encoding="utf-8")
        self.assertEqual(self.run_fake("second"), 0)
        self.assertEqual(run_all.inventory(self.logs / "first"), old)

    def test_R5_before_hash(self):
        (self.work / "sample").write_bytes(b"abc")
        self.assertEqual(self.run_fake(), 0)
        self.assertEqual(self.data("before.json")["sample"],
                         "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")

    def test_R6_classifies_changes(self):
        for name in ("changed", "deleted"):
            (self.work / name).write_bytes(b"before")
        self.fake.write_text(
            "from pathlib import Path\nimport sys\np=Path(sys.argv[1])\n"
            "(p/'changed').write_bytes(b'after')\n(p/'deleted').unlink()\n"
            "(p/'added').write_bytes(b'new')\n", encoding="utf-8")
        self.assertEqual(self.run_fake(), 0)
        self.assertEqual(self.data("changes.json"),
                         {"modified": ["changed"], "deleted": ["deleted"], "added": ["added"]})

    def test_R7_repeat_same_id(self):
        self.assertEqual(self.run_fake(), 0)
        old = run_all.inventory(self.logs)
        with self.assertRaises(FileExistsError):
            self.run_fake()
        self.assertEqual(run_all.inventory(self.logs), old)

    def test_R8_exclusive_log_writes(self):
        self.logs.mkdir()
        historical = self.logs / "run3"
        historical.mkdir()
        original = historical / "stdout.log"
        original.write_bytes(b"historical fictional evidence")
        old = run_all.inventory(historical)
        with self.assertRaises(FileExistsError):
            run_all.record(original, {"overwrite": True})
        self.assertEqual(self.run_fake(), 0)
        self.assertEqual(run_all.inventory(historical), old)

    def test_R9_preserves_failure_progress(self):
        self.scripts = [("P1", "fake.py"), ("P2", "fake.py")]
        original = Path.open

        def fail_log(path, *args, **kwargs):
            if path.name == "P2-stdout.log":
                raise PermissionError("fictional log write failure")
            return original(path, *args, **kwargs)

        with patch.object(Path, "open", fail_log), contextlib.redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(self.run_fake(), 1)
        self.assertIn("fictional log write failure", errors.getvalue())
        result = self.data("summary.json")
        self.assertEqual(result["last_stage"], "P2")
        self.assertEqual(result["exit_code"], 1)
        self.assertEqual(result["packages"]["P1"]["exit_code"], 0)
        self.assertTrue(result["started"])
        self.assertTrue((self.logs / "first" / "P1-stdout.log").exists())

    def test_R10_fixture_only_and_crashing_child(self):
        self.fake.write_text("print('partial', flush=True); raise RuntimeError('fictional')",
                             encoding="utf-8")
        self.assertEqual(self.run_fake(), 1)
        self.assertEqual(self.data("P1-result.json")["exit_code"], 1)
        self.assertIn(b"partial", (self.logs / "first" / "P1-stdout.log").read_bytes())
        self.assertIn(b"fictional", (self.logs / "first" / "P1-stderr.log").read_bytes())
        with self.assertRaises(ValueError):
            run_all.run(self.logs, self.logs, "overlap", self.scripts, self.root)



    def test_default_layout_runs_all_seven_fixtures(self):
        runner = self.root / "S23-V2-stage3-runner-fix-followup" / "run_all.py"
        scripts = self.root / "S23-V2-phase3"
        scripts.mkdir()
        for _, name in run_all.SCRIPTS:
            (scripts / name).write_text("print('[PASS] fictional')", encoding="utf-8")
        with patch.object(run_all, "__file__", str(runner)):
            self.assertEqual(run_all.run(self.work, self.logs, "first"), 0)
        self.assertEqual(list(self.data("summary.json")["packages"]),
                         [f"P{i}" for i in range(1, 8)])

    def test_incomplete_layout_rejects_before_launch(self):
        runner = self.root / "S23-V2-stage3-runner-fix-followup" / "run_all.py"
        (self.root / "S23-V2-phase3").mkdir()
        with patch.object(run_all, "__file__", str(runner)), patch.object(
            run_all.subprocess, "run"
        ) as launch:
            self.assertEqual(run_all.run(self.work, self.logs, "first"), 1)
        launch.assert_not_called()
        self.assertEqual(self.data("summary.json")["last_stage"], "preflight")

    def test_R8_same_account_external_write_and_delete_are_possible(self):
        self.assertEqual(self.run_fake(), 0)
        target = self.logs / "first" / "P1-stdout.log"
        with self.assertRaises(FileExistsError):
            self.run_fake()
        self.assertIn(b"[PASS]", target.read_bytes())
        child = run_all.subprocess.run(
            [sys.executable, "-B", "-c",
             "from pathlib import Path; import sys; p=Path(sys.argv[1]); "
             "p.write_bytes(b'external'); assert p.read_bytes() == b'external'; p.unlink()",
             str(target)], capture_output=True)
        self.assertEqual(child.returncode, 0, child.stderr)
        self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)

