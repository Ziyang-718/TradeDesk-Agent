"""回归：Windows/cp1252 控制台不得再出现 UnicodeEncodeError。"""
from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts" / "insight.py"


class EncodingTests(unittest.TestCase):
    def _run(self, args: list[str]) -> subprocess.CompletedProcess[str]:
        env = {**os.environ, "PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
        env.pop("PYTHONIOENCODING_OVERRIDE", None)
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace", env=env,
        )

    def test_help_under_cp1252(self) -> None:
        proc = self._run(["--help"])
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("doctor", proc.stdout)
        self.assertNotIn("UnicodeEncodeError", proc.stderr)

    def test_missing_db_is_env_error_without_traceback(self) -> None:
        proc = self._run(["--db", "definitely-missing.db", "doctor"])
        self.assertEqual(proc.returncode, 2, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)


if __name__ == "__main__":
    unittest.main()
