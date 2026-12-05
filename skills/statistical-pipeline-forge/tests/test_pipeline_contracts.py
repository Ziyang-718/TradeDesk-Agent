import hashlib
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from pipeline_contracts import ContractError, validate_contract, validate_product


class PipelineContracts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def product(self, text, name="product.json", **contract):
        (self.root / name).write_text(text, encoding="utf-8")
        return validate_product(self.root, name, contract)

    def test_binary_file_hash_and_empty_file(self):
        raw = b"\x00\xff\x01"
        (self.root / "file").write_bytes(raw)
        self.assertEqual(validate_product(self.root, "file", {"type": "file-v1"}),
                         {"sha256": hashlib.sha256(raw).hexdigest(), "bytes": 3,
                          "media_type": "application/octet-stream"})
        self.assertEqual(self.product("", "empty", type="file-v1")["bytes"], 0)

    def test_file_digest_spans_multiple_streaming_chunks(self):
        raw = b"a" * (2 * 1024 * 1024 + 17)
        (self.root / "large").write_bytes(raw)
        metadata = validate_product(self.root, "large", {"type": "file-v1"})
        self.assertEqual(metadata["sha256"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(metadata["bytes"], len(raw))

    def test_fail_closed_contracts(self):
        bad = [None, [], {}, {"type": []}, {"type": "plugin:custom"},
               {"type": "file-v1", "required_keys": []},
               {"type": "json-v1", "min_rows": 0},
               {"type": "table-v1", "delimiter": ","}]
        for contract in bad:
            with self.subTest(contract=contract), self.assertRaises(ContractError):
                validate_contract(contract)

    def test_required_names_and_min_rows_have_strict_types(self):
        for field, kind in (("required_keys", "json-v1"),
                            ("required_columns", "table-v1")):
            for value in ("a", None, ("a",), [1], ["a", "a"]):
                with self.subTest(field=field, value=value), self.assertRaises(ContractError):
                    validate_contract({"type": kind, field: value})
        for count in (-1, True, False, 1.0, "1", None):
            with self.subTest(count=count), self.assertRaises(ContractError):
                validate_contract({"type": "table-v1", "min_rows": count})

    def test_contract_copy_is_defensive(self):
        source = {"type": "json-v1", "required_keys": ["a"]}
        result = validate_contract(source)
        result["required_keys"].append("b")
        self.assertEqual(source["required_keys"], ["a"])

    def test_paths_cannot_escape_or_reference_directory(self):
        for name in ("", ".", "..", "../outside", "inner/../file",
                     str(self.root / "file"), "a\x00b", b"file"):
            with self.subTest(name=name), self.assertRaises(ContractError):
                validate_product(self.root, name, {"type": "file-v1"})
        (self.root / "directory").mkdir()
        with self.assertRaises(ContractError):
            validate_product(self.root, "directory", {"type": "file-v1"})

    def test_symlinks_rejected_for_file_and_parent_even_if_inside(self):
        (self.root / "actual").mkdir()
        (self.root / "actual" / "data").write_bytes(b"x")
        (self.root / "link").symlink_to("actual/data")
        (self.root / "parent").symlink_to("actual", target_is_directory=True)
        (self.root / "broken").symlink_to("absent")
        for name in ("link", "parent/data", "broken"):
            with self.subTest(name=name), self.assertRaises(ContractError):
                validate_product(self.root, name, {"type": "file-v1"})

    def test_fifo_rejected_without_blocking(self):
        os.mkfifo(self.root / "pipe")
        with self.assertRaises(ContractError):
            validate_product(self.root, "pipe", {"type": "file-v1"})

    def test_nested_regular_file_works(self):
        (self.root / "nested").mkdir()
        (self.root / "nested" / "data").write_bytes(b"a")
        self.assertEqual(validate_product(self.root, "nested/data", {"type": "file-v1"})["bytes"], 1)

    def test_json_required_keys_and_metadata(self):
        raw = '{"b": 1, "a": null}'
        meta = self.product(raw, type="json-v1", required_keys=["a"])
        self.assertEqual(meta["keys"], ["b", "a"])
        self.assertEqual(meta["media_type"], "application/json")
        self.assertEqual(meta["sha256"], hashlib.sha256(raw.encode()).hexdigest())
        self.assertEqual((self.root / "product.json").read_text(), raw)
        with self.assertRaises(ContractError):
            self.product(raw, type="json-v1", required_keys=["missing"])

    def test_json_duplicate_keys_at_all_depths_rejected(self):
        for raw in ('{"a":1,"a":2}', '{"nested":{"a":1,"a":2}}',
                    '{"items":[{"a":1,"a":2}]}', '{"a":1,"\\u0061":2}'):
            with self.subTest(raw=raw), self.assertRaises(ContractError):
                self.product(raw, type="json-v1")

    def test_json_bad_numbers_rejected_at_all_depths(self):
        for value in ("NaN", "Infinity", "-Infinity", "1e999", "-1e999"):
            for raw in ('{"a":' + value + '}', '{"nested":[' + value + ']}'):
                with self.subTest(raw=raw), self.assertRaises(ContractError):
                    self.product(raw, type="json-v1")
        self.product('{"number":1.25e30,"text":"NaN"}', type="json-v1")

    def test_json_invalid_syntax_and_non_object_rejected(self):
        for raw in ("", "[]", "null", "1", '"object"', '{"a":1,}',
                    '{"a":1} {"b":2}', '\ufeff{"a":1}'):
            with self.subTest(raw=raw), self.assertRaises(ContractError):
                self.product(raw, type="json-v1")

    def test_invalid_utf8_rejected_for_structured_contracts(self):
        for name, kind in (("file.json", "json-v1"), ("file.csv", "table-v1")):
            (self.root / name).write_bytes(b"\xff")
            with self.subTest(kind=kind), self.assertRaises(ContractError):
                validate_product(self.root, name, {"type": kind})

    def test_csv_and_tsv_metadata_required_columns_and_quoted_records(self):
        for name, raw, media in (("data.csv", 'a,b\n"x\ny",2\n', "text/csv"),
                                 ("data.tsv", "\ufeffa\tb\n1\t2\n", "text/tab-separated-values")):
            with self.subTest(name=name):
                meta = self.product(raw, name, type="table-v1", required_columns=["b"], min_rows=1)
                self.assertEqual((meta["columns"], meta["n_columns"], meta["n_rows"]), (["a", "b"], 2, 1))
                self.assertEqual(meta["media_type"], media)

    def test_empty_duplicate_and_blank_headers_rejected(self):
        for raw in ("", "\n", "a,a\n1,2\n", ",b\n1,2\n", " ,b\n1,2\n"):
            with self.subTest(raw=raw), self.assertRaises(ContractError):
                self.product(raw, "data.csv", type="table-v1")

    def test_ragged_blank_and_bad_quoted_records_rejected(self):
        for raw in ("a,b\n1\n", "a,b\n1,2,3\n", "a,b\n\n", 'a,b\n"unclosed,2\n',
                    'a,b\n"x"bad,2\n'):
            with self.subTest(raw=raw), self.assertRaises(ContractError):
                self.product(raw, "data.csv", type="table-v1")

    def test_table_min_rows_and_missing_columns(self):
        meta = self.product("a,b\n", "data.csv", type="table-v1", min_rows=0)
        self.assertEqual(meta["n_rows"], 0)
        for contract in ({"min_rows": 1}, {"required_columns": ["c"]}):
            with self.subTest(contract=contract), self.assertRaises(ContractError):
                self.product("a,b\n", "data.csv", type="table-v1", **contract)
        with self.assertRaises(ContractError):
            self.product("a,b\n1,2\n", "data.txt", type="table-v1")


if __name__ == "__main__":
    unittest.main()
