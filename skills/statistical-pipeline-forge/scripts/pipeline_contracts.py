"""Standard-library, local output contracts for declarative pipelines.

``validate_contract`` validates configuration without reading products and returns
a defensive copy. ``validate_product`` returns metadata or raises ContractError
(a ValueError). No product contents or executable plugins are returned/imported.
"""

import csv
import hashlib
import io
import json
import math
import os
import stat
from pathlib import Path


MAX_STRUCTURED_BYTES = 64 * 1024 * 1024


class ContractError(ValueError):
    """A product or its declared contract is invalid."""


class ArtifactRefused(ContractError):
    artifact_refused = True


_FIELDS = {
    "scientific-v1": {"type"},
    "file-v1": {"type"},
    "json-v1": {"type", "required_keys"},
    "table-v1": {"type", "required_columns", "min_rows"},
}


def validate_contract(contract):
    """Return a validated copy; unknown types/fields and malformed options fail.

    Required names are lists of strings (empty lists are permitted). Names are
    exact and case-sensitive. Duplicate requirements are rejected. ``min_rows``
    is a nonnegative integer, excluding booleans; its default is zero.
    """
    if not isinstance(contract, dict):
        raise ContractError("contract must be an object")
    kind = contract.get("type")
    if not isinstance(kind, str) or kind not in _FIELDS:
        raise ContractError("unknown contract type")
    if set(contract) - _FIELDS[kind]:
        raise ContractError("unknown contract field")
    result = dict(contract)
    for field in ("required_keys", "required_columns"):
        if field not in contract:
            continue
        names = contract[field]
        if not isinstance(names, list) or any(not isinstance(name, str) for name in names):
            raise ContractError(field + " must be a list of strings")
        if len(set(names)) != len(names):
            raise ContractError(field + " must contain unique names")
        result[field] = list(names)
    if "min_rows" in contract:
        count = contract["min_rows"]
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise ContractError("min_rows must be a nonnegative integer")
    return result


def _relative_parts(relative_path):
    try:
        raw = os.fspath(relative_path)
    except TypeError as exc:
        raise ContractError("product path must be a relative filesystem path") from exc
    if not isinstance(raw, str) or not raw or "\x00" in raw:
        raise ContractError("product path must be a nonempty relative text path")
    path = Path(raw)
    if path.is_absolute() or not path.parts or ".." in path.parts:
        raise ContractError("product path must remain inside its directory")
    return path.parts


def _read_product(directory, relative_path, collect):
    """Open each component without following symlinks, anchored to directory.

    Descriptor traversal also prevents parent-link replacement between checking
    containment and opening the file. O_NONBLOCK prevents a malicious FIFO from
    blocking before the regular-file check. This module targets the POSIX runner.
    """
    parts = _relative_parts(relative_path)
    descriptors = []
    try:
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        descriptor = os.open(directory, flags)
        descriptors.append(descriptor)
        for part in parts[:-1]:
            descriptor = os.open(part, flags, dir_fd=descriptor)
            descriptors.append(descriptor)
        product = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                          dir_fd=descriptor)
        descriptors.append(product)
        if not stat.S_ISREG(os.fstat(product).st_mode):
            raise ArtifactRefused("product must be a regular non-symlink file")
        # Read once: validation, byte count, and digest describe the same bytes.
        # Arbitrary file products may be large; do not materialize their contents.
        digest = hashlib.sha256()
        count = 0
        chunks = [] if collect else None
        with os.fdopen(product, "rb", closefd=False) as stream:
            while True:
                chunk = stream.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                count += len(chunk)
                if collect:
                    if count > MAX_STRUCTURED_BYTES:
                        raise ContractError("structured product exceeds 64 MiB parser budget")
                    chunks.append(chunk)
        return b"".join(chunks) if collect else None, digest.hexdigest(), count
    except (OSError, TypeError, ValueError) as exc:
        if isinstance(exc, ContractError):
            raise
        raise ArtifactRefused("product must be an accessible regular file inside its directory") from exc
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ContractError("JSON contains a duplicate object key")
        result[key] = value
    return result


def _constant(_value):
    raise ContractError("JSON contains a nonfinite number")


def _float(value):
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ContractError("JSON number exceeds finite float range")
    return parsed


def validate_product(directory, relative_path, contract):
    """Validate a regular file beneath directory and return content metadata.

    All products return ``sha256``, ``bytes``, and ``media_type``. ``file-v1``
    permits any bytes, including an empty file. ``json-v1`` requires a UTF-8 JSON
    object, rejects duplicate keys at every depth and nonfinite numbers, and adds
    ``keys``. ``table-v1`` accepts UTF-8 CSV/TSV (optional BOM) according to the
    filename extension, requires a nonempty unique header and rectangular rows,
    and adds ``columns``, ``n_columns``, ``n_rows``. Header-only tables are valid
    unless ``min_rows`` requires data. No output is created or changed.
    """
    declared = validate_contract(contract)
    kind = declared["type"]
    raw, digest, count = _read_product(directory, relative_path, collect=kind != "file-v1")
    metadata = {"sha256": digest, "bytes": count,
                "media_type": "application/octet-stream"}
    if kind == "file-v1":
        return metadata
    try:
        if kind in ("json-v1", "scientific-v1"):
            value = json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                               parse_constant=_constant, parse_float=_float)
            if not isinstance(value, dict):
                raise ContractError("JSON product must be an object")
            if any(key not in value for key in declared.get("required_keys", [])):
                raise ContractError("JSON product is missing required keys")
            metadata.update(media_type="application/json", keys=list(value))
            if kind == "scientific-v1":
                from scientific_contract import validate
                metadata["scientific_declaration"] = validate(value)
        else:
            suffix = Path(relative_path).suffix.lower()
            if suffix not in (".csv", ".tsv"):
                raise ContractError("table product must use a .csv or .tsv extension")
            delimiter = "\t" if suffix == ".tsv" else ","
            reader = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""),
                                delimiter=delimiter, strict=True)
            header = next(reader, None)
            if (not header or any(not name.strip() for name in header)
                    or len(set(header)) != len(header)):
                raise ContractError("table requires a nonempty unique header")
            if any(name not in header for name in declared.get("required_columns", [])):
                raise ContractError("table is missing required columns")
            rows = 0
            for row in reader:
                if len(row) != len(header):
                    raise ContractError("table contains a ragged record")
                rows += 1
            if rows < declared.get("min_rows", 0):
                raise ContractError("table has fewer than min_rows data records")
            metadata.update(media_type=("text/tab-separated-values" if suffix == ".tsv"
                                        else "text/csv"),
                            columns=header, n_columns=len(header), n_rows=rows)
    except (UnicodeError, json.JSONDecodeError, csv.Error, ValueError, RecursionError) as exc:
        if isinstance(exc, ContractError):
            raise
        raise ContractError("product is invalid for its declared contract") from exc
    return metadata
