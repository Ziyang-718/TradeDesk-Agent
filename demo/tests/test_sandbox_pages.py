"""Sandbox page catalog, tombstones and folder validation (stdlib unittest)."""
from __future__ import annotations

import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from demo import sandbox_pages as sp  # noqa: E402


class SandboxFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.db = self.root / "demo.db"
        sqlite3.connect(self.db).close()
        self.directory = self.root / "sandbox"
        self.directory.mkdir()

    def write_page(self, name: str, body: str = "", *, title: str = "æµ‹è¯•æŠ¥å‘Š") -> Path:
        path = self.directory / name
        path.write_text(
            f"<!doctype html><meta charset='utf-8'><title>{title}</title><p>fixture æ ·ä¾‹æ•°æ®</p>{body}",
            encoding="utf-8",
        )
        return path


class FolderPageTests(SandboxFixture):
    def test_accepts_valid_page(self) -> None:
        path = self.write_page("report.html")
        page = sp.folder_page(self.directory, path.name)
        self.assertEqual(page["title"], "æµ‹è¯•æŠ¥å‘Š")
        self.assertEqual(page["slug"], "report")
        self.assertTrue(page["id"].startswith("file:"))
        self.assertTrue(page["modified_ns"])

    def test_falls_back_to_stem_without_title(self) -> None:
        path = self.directory / "no-title.html"
        path.write_text("<p>no title</p>", encoding="utf-8")
        self.assertEqual(sp.folder_page(self.directory, path.name)["title"], "no-title")

    def test_rejects_traversal_names(self) -> None:
        for name in ("../escape.html", "sub/report.html", "sub\\report.html", ".hidden.html",
                     "report.htm", "x.htm", "C:report.html"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                sp.folder_page_path(self.directory, name)

    def test_rejects_missing_file(self) -> None:
        with self.assertRaises(FileNotFoundError):
            sp.folder_page(self.directory, "missing.html")

    @unittest.skipIf(os.name == "nt", "symlink creation needs privileges on Windows")
    def test_rejects_symlink(self) -> None:
        target = self.write_page("target.html")
        link = self.directory / "link.html"
        link.symlink_to(target)
        with self.assertRaises(FileNotFoundError):
            sp.folder_page(self.directory, link.name)

    def test_rejects_oversize(self) -> None:
        path = self.directory / "big.html"
        path.write_bytes(b"<title>big</title>" + b"a" * sp.MAX_HTML_BYTES)
        with self.assertRaises(ValueError):
            sp.folder_page(self.directory, path.name)

    def test_rejects_invalid_utf8_for_preview(self) -> None:
        path = self.directory / "bad.html"
        path.write_bytes(b"<title>bad</title>\xff\xfe")
        with self.assertRaises(UnicodeDecodeError):
            sp.folder_page(self.directory, path.name, include_html=True)

    def test_list_skips_invalid_files(self) -> None:
        self.write_page("good.html")
        (self.directory / "note.txt").write_text("x", encoding="utf-8")
        names = {page["filename"] for page in sp.list_folder_pages(self.directory)}
        self.assertEqual(names, {"good.html"})


class TombstoneTests(SandboxFixture):
    def test_folder_remove_and_restore(self) -> None:
        path = self.write_page("report.html")
        page = sp.folder_page(self.directory, path.name)
        entry = {"id": page["id"], "revision_token": sp.revision_token(page)}
        self.assertEqual(len(sp.catalog(self.db, self.directory)), 1)

        batch = sp.delete_reports(self.db, self.directory, [entry], actor="tester", reason="duplicate")
        self.assertTrue(batch)
        self.assertEqual(sp.catalog(self.db, self.directory), [])
        with sqlite3.connect(sp.pages_path(self.db)) as db:
            row = db.execute(
                "SELECT deleted_by, reason, restored_at FROM sandbox_report_deletion").fetchone()
        self.assertEqual(row[0], "tester")
        self.assertEqual(row[1], "duplicate")
        self.assertIsNone(row[2])

        self.assertEqual(sp.restore_reports(self.db, [entry]), 1)
        self.assertEqual(len(sp.catalog(self.db, self.directory)), 1)

    def test_tombstone_does_not_touch_business_schema(self) -> None:
        path = self.write_page("report.html")
        page = sp.folder_page(self.directory, path.name)
        sp.delete_reports(self.db, self.directory,
                          [{"id": page["id"], "revision_token": sp.revision_token(page)}])
        with sqlite3.connect(self.db) as db:
            names = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
        self.assertNotIn("sandbox_report_deletion", names)
        with sqlite3.connect(sp.pages_path(self.db)) as db:
            names = {row[0] for row in db.execute("SELECT name FROM sqlite_master")}
        self.assertIn("sandbox_report_deletion", names)

    def test_changed_file_becomes_new_version(self) -> None:
        path = self.write_page("report.html")
        old = sp.folder_page(self.directory, path.name)
        sp.delete_reports(self.db, self.directory,
                          [{"id": old["id"], "revision_token": sp.revision_token(old)}])
        self.assertEqual(sp.catalog(self.db, self.directory), [])
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        self.assertEqual(len(sp.catalog(self.db, self.directory)), 1)

    def test_stale_token_conflicts(self) -> None:
        path = self.write_page("report.html")
        page = sp.folder_page(self.directory, path.name)
        entry = {"id": page["id"], "revision_token": sp.revision_token(page)}
        sp.delete_reports(self.db, self.directory, [entry])
        with self.assertRaises(KeyError):
            sp.delete_reports(self.db, self.directory, [entry])
        self.assertEqual(sp.restore_reports(self.db, [entry]), 1)
        with self.assertRaises(KeyError):
            sp.restore_reports(self.db, [entry])

    def test_entry_limits_and_duplicates(self) -> None:
        path = self.write_page("report.html")
        page = sp.folder_page(self.directory, path.name)
        entry = {"id": page["id"], "revision_token": sp.revision_token(page)}
        with self.assertRaises(ValueError):
            sp.delete_reports(self.db, self.directory, [])
        with self.assertRaises(ValueError):
            sp.delete_reports(self.db, self.directory, [entry] * 201)
        with self.assertRaises(ValueError):
            sp.delete_reports(self.db, self.directory, [entry, entry])
        with self.assertRaises(ValueError):
            sp.delete_reports(self.db, self.directory, [{"id": 1, "revision_token": ""}])

    def test_legacy_tombstone_table_is_migrated(self) -> None:
        path = self.write_page("report.html")
        page = sp.folder_page(self.directory, path.name)
        with sqlite3.connect(sp.pages_path(self.db)) as db:
            db.execute("""CREATE TABLE sandbox_report_deletion (
                report_id TEXT NOT NULL, revision_token TEXT NOT NULL, title TEXT NOT NULL,
                batch_id TEXT NOT NULL, deleted_at TEXT NOT NULL DEFAULT 'legacy',
                PRIMARY KEY (report_id, revision_token))""")
            db.execute("INSERT INTO sandbox_report_deletion VALUES (?,?,?,?,?)",
                       (page["id"], sp.revision_token(page), page["title"], "legacy-batch", "legacy"))
            db.commit()
        self.assertEqual(sp.catalog(self.db, self.directory), [])
        sp.restore_reports(self.db, [{"id": page["id"],
                                      "revision_token": sp.revision_token(page)}])
        self.assertEqual(len(sp.catalog(self.db, self.directory)), 1)
        with sqlite3.connect(sp.pages_path(self.db)) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(sandbox_report_deletion)")}
        self.assertTrue({"deleted_by", "reason", "restored_at"} <= columns)

    def test_published_page_tombstone_by_id(self) -> None:
        published = sp.publish(self.db, "market-review", "å¸‚åœºé£Žé™©", "<title>å¸‚åœºé£Žé™©</title>")
        self.assertEqual(len(sp.list_pages(self.db)), 1)
        entry = {"id": str(published["id"]), "revision_token": ""}
        sp.delete_reports(self.db, self.directory, [entry])
        self.assertEqual(sp.list_pages(self.db)[0]["id"], published["id"])
        self.assertEqual(sp.catalog(self.db, self.directory), [])
        sp.restore_reports(self.db, [entry])
        self.assertEqual(len(sp.catalog(self.db, self.directory)), 1)

        second = sp.publish(self.db, "market-review", "å¸‚åœºé£Žé™© v2", "<title>å¸‚åœºé£Žé™© v2</title>")
        self.assertNotEqual(second["id"], published["id"])
        self.assertEqual(len(sp.catalog(self.db, self.directory)), 2)


if __name__ == "__main__":
    unittest.main()



