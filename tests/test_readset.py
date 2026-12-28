import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from wheel_readset.check import read_manifest, verify
from wheel_readset.cli import capture

PROJECT = Path(__file__).resolve().parents[1]


class ReadsetTests(unittest.TestCase):
    def setUp(self):
        sandbox = tempfile.TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.base = Path(sandbox.name)
        self.root = self.base / "src"
        self.pkg = self.root / "test_agent"
        self.pkg.mkdir(parents=True)
        (self.pkg / "__init__.py").write_bytes(b"")
        self.resource = self.pkg / "review prompt.md"
        self.resource.write_bytes(b"review this\n")
        self.out = self.base / "observed.json"
        self.script = self.base / "smoke.py"
        self.script.write_text(
            "from importlib.resources import files\nimport sys\n"
            "p = files('test_agent').joinpath(sys.argv[1] + ' prompt.md')\n"
            "assert p.read_bytes() == p.read_bytes()\n",
            encoding="utf-8",
        )

    def record(self, patterns=()):
        return capture(self.root, self.out, self.script, ["review"], list(patterns))

    def wheel(self, resources):
        path = self.base / "test_agent-0.1-py3-none-any.whl"
        with ZipFile(path, "w") as archive:
            archive.writestr("test_agent-0.1.dist-info/WHEEL", "Wheel-Version: 1.0\n")
            for name, data in resources.items():
                archive.writestr(name, data)
        return path

    def cli(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "wheel_readset.cli", *args],
            cwd=self.base,
            env={**os.environ, "PYTHONPATH": str(PROJECT)},
            capture_output=True,
            text=True,
        )

    def test_dynamic_path_deduplicates_and_receipt_omits_contents(self):
        self.assertEqual(self.record(), 1)
        text = self.out.read_text(encoding="utf-8")
        self.assertNotIn(str(self.base), text)
        self.assertNotIn("review this", text)
        self.assertEqual(
            json.loads(text)["resources"],
            [
                {
                    "path": "test_agent/review prompt.md",
                    "bytes": 12,
                    "sha256": hashlib.sha256(b"review this\n").hexdigest(),
                }
            ],
        )

    def test_missing_changed_and_relocated_resources(self):
        self.record()
        name = "test_agent/review prompt.md"
        for resources, expected in [
            ({}, "missing"),
            ({name: b"same length!"}, "changed"),
            ({name: b"x"}, "changed"),
            ({"test_agent-0.1.data/data/" + name: self.resource.read_bytes()}, "missing"),
            ({name: self.resource.read_bytes()}, None),
            ({"test_agent-0.1.data/purelib/" + name: self.resource.read_bytes()}, None),
            ({"test_agent-0.1.data/platlib/" + name: self.resource.read_bytes()}, None),
        ]:
            with self.subTest(expected=expected, paths=list(resources)):
                result = verify(self.out, self.wheel(resources))
                self.assertEqual(result["checked"], 1)
                self.assertEqual(
                    result["findings"], [{"path": name, "status": expected}] if expected else []
                )

    def test_duplicate_logical_paths_are_ambiguous(self):
        self.record()
        name = "test_agent/review prompt.md"
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            verify(
                self.out, self.wheel({name: b"one", "test_agent-0.1.data/purelib/" + name: b"two"})
            )

    def test_only_existing_readonly_paths_inside_root_are_observed(self):
        (self.base / "outside.txt").write_bytes(b"outside")
        self.script.write_text(
            "import os, sys\nfrom pathlib import Path\n"
            f"os.chdir({str(self.pkg)!r})\n"
            "Path('written.txt').write_text('hello')\n"
            "Path('../../outside.txt').read_bytes()\n"
            "try: Path('absent.txt').read_bytes()\nexcept FileNotFoundError: pass\n"
            "f = os.open('review prompt.md', os.O_RDONLY)\nos.close(f)\nsys.exit(0)\n",
            encoding="utf-8",
        )
        self.assertEqual(self.record(), 1)
        self.assertEqual(list(read_manifest(self.out)), ["test_agent/review prompt.md"])

    def test_filter_controls_noncode_assets(self):
        self.script.write_text(
            self.script.read_text(encoding="utf-8")
            + "files('test_agent').joinpath('extra.json').read_bytes()\n",
            encoding="utf-8",
        )
        (self.pkg / "extra.json").write_bytes(b"{}")
        self.assertEqual(self.record(), 2)
        self.assertEqual(self.record(["*.md"]), 1)

    def test_packaging_metadata_is_excluded(self):
        meta = self.root / "test_agent.egg-info"
        meta.mkdir()
        (meta / "PKG-INFO").write_bytes(b"Name: test-agent")
        self.script.write_text(
            self.script.read_text(encoding="utf-8")
            + "from pathlib import Path\n"
            + f"Path({str(meta / 'PKG-INFO')!r}).read_bytes()\n",
            encoding="utf-8",
        )
        self.assertEqual(self.record(), 1)
        self.assertEqual(list(read_manifest(self.out)), ["test_agent/review prompt.md"])

    def test_import_root_accessed_through_directory_alias(self):
        alias = self.base / "alternative"
        if os.name == "nt":
            import _winapi

            _winapi.CreateJunction(str(self.root), str(alias))
        else:
            alias.symlink_to(self.root, target_is_directory=True)
        self.script.write_text(
            "from pathlib import Path\n"
            + f"Path({str(alias / 'test_agent' / self.resource.name)!r}).read_bytes()\n",
            encoding="utf-8",
        )
        self.assertEqual(self.record(), 1)
        self.assertEqual(list(read_manifest(self.out)), ["test_agent/review prompt.md"])

    def test_failed_smoke_leaves_last_successful_receipt_intact(self):
        self.record()
        old = self.out.read_bytes()
        self.script.write_text("raise SystemExit(4)\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "complete readset"):
            self.record()
        self.assertEqual(self.out.read_bytes(), old)

    def test_mutation_and_empty_runs_fail(self):
        change = self.script.read_text(encoding="utf-8") + "p.write_bytes(b'changed')\n"
        for script in ("pass\n", change, "import os\nos._exit(0)\n"):
            self.script.write_text(script, encoding="utf-8")
            with self.assertRaises(ValueError):
                self.record()
            self.assertFalse(self.out.exists())

    def test_refuses_to_overwrite_an_unrelated_file(self):
        self.out.write_text("keep me", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.record()
        self.assertEqual(self.out.read_text(encoding="utf-8"), "keep me")

    def test_invalid_manifests_fail(self):
        self.record()
        valid = json.loads(self.out.read_bytes())
        original = valid["resources"][0]
        for rows in [
            [],
            [original] * 2,
            [dict(original, path="../away")],
            [dict(original, sha256="x")],
            [dict(original, bytes=True)],
        ]:
            self.out.write_text(json.dumps(dict(valid, resources=rows)), encoding="utf-8")
            with self.assertRaises(ValueError):
                read_manifest(self.out)

    def test_cli_exit_codes_and_json(self):
        rec = self.cli("record", "--root", self.root, "--out", self.out, self.script, "review")
        self.assertEqual(rec.returncode, 0, rec.stderr)
        name = "test_agent/review prompt.md"
        for items, code in [({}, 1), ({name: self.resource.read_bytes()}, 0)]:
            p = self.cli("check", self.out, self.wheel(items), "--json")
            self.assertEqual(p.returncode, code, p.stderr)
            self.assertEqual(json.loads(p.stdout)["checked"], 1)
        p = self.cli("check", self.out, self.base / "missing.whl", "--json")
        self.assertEqual((p.returncode, p.stdout), (2, ""))

    def test_demo(self):
        p = self.cli("demo")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("0/1 observed resources match", p.stdout)
        self.assertIn("1/1 observed resources match", p.stdout)
