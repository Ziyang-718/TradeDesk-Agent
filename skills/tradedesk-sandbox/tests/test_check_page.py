"""check_page.py 的确定性测试（标准库 unittest）。"""
from __future__ import annotations

import importlib.util
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts" / "check_page.py"
spec = importlib.util.spec_from_file_location("check_page", SCRIPT)
check_page = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_page)


class CheckPageTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def write(self, text: str, name: str = "report.html", *, encoding: str = "utf-8") -> Path:
        path = self.root / name
        path.write_text(text, encoding=encoding)
        return path

    def test_valid_page_passes(self) -> None:
        path = self.write(
            "<!doctype html><title>风险简报</title><p>fixture 样例数据</p>")
        result = check_page.check_page(path)
        self.assertTrue(result["ok"])
        self.assertEqual(result["errors"], [])

    def test_missing_title_fails(self) -> None:
        result = check_page.check_page(self.write("<p>no title</p>"))
        self.assertFalse(result["ok"])
        self.assertTrue(any("title" in error for error in result["errors"]))

    def test_external_subresource_fails(self) -> None:
        result = check_page.check_page(self.write(
            "<title>x</title><script src='https://cdn.example/x.js'></script>"))
        self.assertFalse(result["ok"])
        self.assertTrue(any("外部" in error for error in result["errors"]))

    def test_fetch_and_websocket_fail(self) -> None:
        for snippet in ("<script>fetch('/api')</script>", "<script>new WebSocket('ws://x')</script>"):
            with self.subTest(snippet=snippet):
                result = check_page.check_page(self.write(f"<title>x</title>{snippet}"))
                self.assertFalse(result["ok"])

    def test_oversize_fails(self) -> None:
        path = self.write("<title>x</title>" + "a" * 100)
        result = check_page.check_page(path, max_bytes=50)
        self.assertFalse(result["ok"])

    def test_invalid_utf8_fails(self) -> None:
        path = self.root / "bad.html"
        path.write_bytes(b"<title>bad</title>\xff")
        result = check_page.check_page(path)
        self.assertFalse(result["ok"])
        self.assertTrue(any("UTF-8" in error for error in result["errors"]))

    def test_missing_data_mode_is_warning_only(self) -> None:
        result = check_page.check_page(self.write("<title>x</title><p>data</p>"))
        self.assertTrue(result["ok"])
        self.assertTrue(any("数据模式" in warning for warning in result["warnings"]))

    def test_inner_html_is_warning(self) -> None:
        result = check_page.check_page(self.write(
            "<title>x</title><p>fixture</p><script>el.innerHTML = name</script>"))
        self.assertTrue(result["ok"])
        self.assertTrue(any("innerHTML" in warning for warning in result["warnings"]))

    def test_cli_exit_codes(self) -> None:
        good = self.write("<title>x</title><p>fixture</p>", name="good.html")
        bad = self.write("<p>no title</p>", name="bad.html")
        with redirect_stdout(io.StringIO()):
            self.assertEqual(check_page.main([str(good)]), 0)
            self.assertEqual(check_page.main([str(bad)]), 1)
        buffer = io.StringIO()
        with redirect_stdout(buffer):
            self.assertEqual(check_page.main([str(good), "--json"]), 0)
        payload = json.loads(buffer.getvalue())
        self.assertTrue(payload["ok"])


if __name__ == "__main__":
    unittest.main()
