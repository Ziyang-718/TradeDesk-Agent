"""HTTP-level tests for sandbox catalog/remove/restore (stdlib unittest)."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from demo import dashboard_server, sandbox_pages as sp  # noqa: E402


class SandboxApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name)
        self.db = root / "demo.db"
        sqlite3.connect(self.db).close()
        self.sandbox = root / "sandbox"
        self.sandbox.mkdir()

        self._old_dir = dashboard_server.SANDBOX_DIR
        self._old_log = dashboard_server.DashboardHandler.log_message
        dashboard_server.SANDBOX_DIR = self.sandbox
        dashboard_server.DashboardHandler.log_message = lambda *args, **kwargs: None
        self.addCleanup(self._restore)

        self.server = dashboard_server.DashboardServer(0, self.db)
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def _restore(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        dashboard_server.SANDBOX_DIR = self._old_dir
        dashboard_server.DashboardHandler.log_message = self._old_log

    def call(self, method: str, path: str, payload=None, *, origin=True,
             content_type: str = "application/json", raw: bytes | None = None):
        data = raw if raw is not None else (json.dumps(payload).encode("utf-8") if payload is not None else None)
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method)
        if origin:
            request.add_header("Origin", f"http://127.0.0.1:{self.port}")
        if data is not None:
            request.add_header("Content-Type", content_type)
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, response.read(), dict(response.headers)
        except urllib.error.HTTPError as error:
            return error.code, error.read(), dict(error.headers)

    def body(self, status, raw, headers) -> dict:
        self.assertEqual(headers.get("Content-Type", "").split(";")[0], "application/json")
        return json.loads(raw)

    def publish(self) -> dict:
        return sp.publish(self.db, "market-review", "市场风险", "<title>市场风险</title><p>fixture</p>")

    def test_lists_published_pages(self) -> None:
        page = self.publish()
        status, raw, headers = self.call("GET", "/api/sandbox/pages")
        self.assertEqual(status, 200)
        items = self.body(status, raw, headers)["items"]
        self.assertEqual([item["id"] for item in items], [page["id"]])
        self.assertIn("revision_token", items[0])

    def test_preview_and_export(self) -> None:
        page = self.publish()
        status, _, headers = self.call("GET", f"/sandbox-content/{page['id']}/preview")
        self.assertEqual(status, 200)
        self.assertIn("sandbox allow-scripts", headers.get("Content-Security-Policy", ""))
        self.assertIn("nosniff", headers.get("X-Content-Type-Options", ""))
        status, _, headers = self.call("GET", f"/sandbox-content/{page['id']}/export")
        self.assertEqual(status, 200)
        self.assertIn("attachment", headers.get("Content-Disposition", ""))

    def test_write_endpoints_require_same_origin(self) -> None:
        page = self.publish()
        items = [{"id": str(page["id"]), "revision_token": ""}]
        self.assertEqual(self.call("POST", "/api/sandbox/pages/batch-delete",
                                   {"items": items}, origin=False)[0], 403)
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/sandbox/pages/batch-delete",
            data=json.dumps({"items": items}).encode(), method="POST")
        request.add_header("Origin", "http://evil.example")
        request.add_header("Content-Type", "application/json")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(request, timeout=5)
        self.assertEqual(caught.exception.code, 403)

    def test_remove_and_restore_round_trip(self) -> None:
        page = self.publish()
        items = [{"id": str(page["id"]), "revision_token": ""}]
        status, raw, headers = self.call("POST", "/api/sandbox/pages/batch-delete", {"items": items})
        self.assertEqual(status, 200)
        result = self.body(status, raw, headers)
        self.assertTrue(result["removed"])
        self.assertEqual(result["count"], 1)
        self.assertEqual(self.body(*self.call("GET", "/api/sandbox/pages"))["items"], [])
        self.assertEqual(self.call("GET", f"/sandbox-content/{page['id']}/preview")[0], 404)

        status, raw, headers = self.call("POST", "/api/sandbox/pages/batch-restore", {"items": items})
        self.assertEqual(status, 200)
        self.assertEqual(self.body(status, raw, headers)["count"], 1)
        self.assertEqual(len(self.body(*self.call("GET", "/api/sandbox/pages"))["items"]), 1)
        self.assertEqual(self.call("GET", f"/sandbox-content/{page['id']}/preview")[0], 200)

    def test_stale_remove_conflicts(self) -> None:
        page = self.publish()
        items = [{"id": str(page["id"]), "revision_token": ""}]
        self.assertEqual(self.call("POST", "/api/sandbox/pages/batch-delete", {"items": items})[0], 200)
        self.assertEqual(self.call("POST", "/api/sandbox/pages/batch-delete", {"items": items})[0], 409)
        self.assertEqual(self.call("POST", "/api/sandbox/pages/batch-restore", {"items": items})[0], 200)
        self.assertEqual(self.call("POST", "/api/sandbox/pages/batch-restore", {"items": items})[0], 409)

    def test_rejects_bad_content_type(self) -> None:
        page = self.publish()
        status, _, _ = self.call(
            "POST", "/api/sandbox/pages/batch-delete",
            {"items": [{"id": str(page["id"]), "revision_token": ""}]},
            content_type="text/plain")
        self.assertEqual(status, 400)

    def test_rejects_oversize_body(self) -> None:
        try:
            status = self.call(
                "POST", "/api/sandbox/pages/batch-delete", raw=b"x" * 262_145)[0]
        except (ConnectionAbortedError, urllib.error.URLError):
            status = 413  # server closes before draining an oversized body
        self.assertEqual(status, 413)

    def test_rejects_more_than_200_entries(self) -> None:
        items = [{"id": str(i), "revision_token": ""} for i in range(201)]
        self.assertEqual(self.call("POST", "/api/sandbox/pages/batch-delete", {"items": items})[0], 400)

    def test_single_delete_endpoint(self) -> None:
        page = self.publish()
        self.assertEqual(self.call("DELETE", f"/api/sandbox/pages/{page['id']}")[0], 200)
        self.assertEqual(self.body(*self.call("GET", "/api/sandbox/pages"))["items"], [])

    def test_folder_file_preview_and_remove(self) -> None:
        filename = "专题 报告.html"
        (self.sandbox / filename).write_text(
            "<title>专题报告</title><p>fixture</p>", encoding="utf-8")
        items = self.body(*self.call("GET", "/api/sandbox/pages"))["items"]
        self.assertEqual(items[0]["id"], f"file:{filename}")
        quoted = urllib.parse.quote(filename)
        self.assertEqual(self.call("GET", f"/sandbox-content/file/{quoted}/preview")[0], 200)
        self.assertEqual(self.call("DELETE", f"/api/sandbox/pages/file/{quoted}")[0], 200)
        self.assertEqual(self.body(*self.call("GET", "/api/sandbox/pages"))["items"], [])


if __name__ == "__main__":
    unittest.main()
