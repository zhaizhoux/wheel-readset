"""Run a smoke script in a disposable CPython process and snapshot observed data paths."""

import fnmatch
import hashlib
import json
import os
import runpy
import stat
import sys
from pathlib import Path

CODE = {".py", ".pyc", ".pyo", ".pyi", ".so", ".pyd"}


def stamp(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def trace(root, script, argv, patterns):
    observed = {}
    active = True

    def observe(event, args):
        if not active or event != "open":
            return
        raw, _mode, flags = args
        if not isinstance(raw, (str, bytes)) or flags & (
            os.O_WRONLY | os.O_RDWR | os.O_TRUNC | os.O_CREAT | os.O_APPEND
        ):
            return
        try:
            requested = Path(os.fsdecode(raw))
            path = Path(os.path.abspath(requested))
            if path.suffix.lower() in CODE:
                return
            # A runner or IDE may spell an ancestor using a short name or directory alias.
            resolved = requested.resolve(strict=True)
            if not resolved.is_relative_to(root):
                return
            logical = (
                path if path.is_relative_to(root) and ".." not in requested.parts else resolved
            )
            relative = logical.relative_to(root)
            name = relative.as_posix()
            if any(
                part == "__pycache__" or part.endswith((".egg-info", ".dist-info"))
                for part in relative.parts
            ) or (patterns and not any(fnmatch.fnmatchcase(name, pat) for pat in patterns)):
                return
            info = resolved.stat()
        except (OSError, RuntimeError, ValueError):
            return
        if stat.S_ISREG(info.st_mode):
            observed.setdefault(name, stamp(info))

    sys.argv = [str(script), *argv]
    sys.path[:1] = [str(script.parent), str(root)]
    sys.addaudithook(observe)
    try:
        runpy.run_path(str(script), run_name="__main__")
    except SystemExit as exit_request:
        if exit_request.code not in (None, 0):
            raise
    finally:
        active = False

    if not observed:
        raise ValueError(
            "no qualifying data files observed; check the import root and smoke inputs"
        )
    resources = []
    for name, initial in sorted(observed.items()):
        path = root / name
        if not path.resolve(strict=True).is_relative_to(root):
            raise ValueError(f"resource moved outside the import root: {name!r}")
        with path.open("rb") as stream:
            if stamp(os.fstat(stream.fileno())) != initial:
                raise ValueError(f"resource changed during the smoke run: {name!r}")
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if stamp(os.fstat(stream.fileno())) != initial:
                raise ValueError(f"resource changed during hashing: {name!r}")
        resources.append({"path": name, "bytes": initial[2], "sha256": digest})
    return {"version": 1, "resources": resources}


if __name__ == "__main__":
    root, output, script, patterns, *argv = sys.argv[1:]
    try:
        result = trace(Path(root), Path(script), argv, json.loads(patterns))
        Path(output).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except (ValueError, OSError) as error:
        sys.exit(f"wheel-readset: {error}")
