import hashlib
import json
import re
from pathlib import PurePosixPath
from zipfile import ZipFile


def read_manifest(path):
    doc = json.loads(path.read_bytes())
    if not isinstance(doc, dict) or type(doc.get("version")) is not int or doc["version"] != 1:
        raise ValueError("expected a version 1 readset")
    rows = doc.get("resources")
    if not isinstance(rows, list) or not rows:
        raise ValueError("readset must contain at least one resource")
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("invalid resource record")
        name = row.get("path")
        if not isinstance(name, str) or not name or any(c in name for c in ("\\", ":", "\0")):
            raise ValueError("invalid resource path")
        parts = name.split("/")
        if any(part in {"", ".", ".."} for part in parts) or name in result:
            raise ValueError("duplicate or non-relative resource path")
        if type(row.get("bytes")) is not int or row["bytes"] < 0:
            raise ValueError("invalid resource size")
        if not isinstance(row.get("sha256"), str) or not re.fullmatch(
            "[0-9a-f]{64}", row["sha256"]
        ):
            raise ValueError("invalid SHA-256 digest")
        result[name] = row
    return result


def verify(manifest, wheel):
    expected = read_manifest(manifest)
    findings = []
    with ZipFile(wheel) as archive:
        markers = [
            p for p in archive.namelist() if p.count("/") == 1 and p.endswith(".dist-info/WHEEL")
        ]
        if len(markers) != 1:
            raise ValueError("expected one top-level .dist-info/WHEEL marker")
        data = markers[0].removesuffix(".dist-info/WHEEL") + ".data"
        members = {}
        for info in archive.infolist():
            parts = PurePosixPath(info.filename).parts
            if info.is_dir() or not parts:
                continue
            logical = info.filename
            if parts[0] == data:
                if len(parts) < 3 or parts[1] not in {"purelib", "platlib"}:
                    continue
                logical = "/".join(parts[2:])
            if logical in expected:
                if logical in members:
                    raise ValueError(f"ambiguous installed path: {logical!r}")
                members[logical] = info
        for name, row in sorted(expected.items()):
            info = members.get(name)
            if info is None:
                findings.append({"path": name, "status": "missing"})
                continue
            if info.file_size == row["bytes"]:
                with archive.open(info) as stream:
                    if hashlib.file_digest(stream, "sha256").hexdigest() == row["sha256"]:
                        continue
            findings.append({"path": name, "status": "changed"})
    return {
        "checked": len(expected),
        "matched": len(expected) - len(findings),
        "findings": findings,
    }
