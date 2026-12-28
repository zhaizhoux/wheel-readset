import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from .check import read_manifest, verify


def capture(root, output, script, argv, patterns):
    root = root.resolve(strict=True)
    script = script.resolve(strict=True)
    if not root.is_dir() or not script.is_file():
        raise ValueError("expected an import root directory and a Python smoke script")
    if output.is_symlink():
        raise ValueError("choose a regular readset output file")
    if output.exists():
        read_manifest(output)  # Only replace a previous readset.
    with tempfile.TemporaryDirectory(prefix=".readset-", dir=output.parent) as staging:
        draft = Path(staging).resolve() / "captured.json"
        worker = Path(__file__).with_name("worker.py").resolve()
        proc = subprocess.run(
            [
                sys.executable,
                str(worker),
                str(root),
                str(draft),
                str(script),
                json.dumps(patterns),
                *argv,
            ]
        )
        if proc.returncode or not draft.exists():
            raise ValueError("smoke run did not produce a complete readset")
        resources = read_manifest(draft)
        os.replace(draft, output)
        return len(resources)


def render(result):
    print(f"{result['matched']}/{result['checked']} observed resources match")
    for row in result["findings"]:
        print(f"  {row['status']}  {json.dumps(row['path'], ensure_ascii=True)}")


def demo():
    with tempfile.TemporaryDirectory(prefix="wheel-readset-demo-") as temp:
        base = Path(temp)
        root = base / "src"
        prompt_dir = root / "agent/prompts"
        prompt_dir.mkdir(parents=True)
        prompt = prompt_dir / "review.md"
        prompt.write_bytes(b"Summarize the changes in one paragraph.\n")
        script = base / "smoke.py"
        script.write_text(
            "import sys\nfrom pathlib import Path\n"
            "p = Path(sys.argv[1]) / (sys.argv[2] + '.md')\n"
            "assert p.read_text(encoding='utf-8').strip()\n",
            encoding="utf-8",
        )
        manifest = base / "reads.json"
        capture(root, manifest, script, [str(prompt_dir), "review"], [])
        wheel = base / "fixture.whl"
        with ZipFile(wheel, "w") as bundle:
            bundle.writestr("demo_agent-0.1.dist-info/WHEEL", "Wheel-Version: 1.0\n")
        print("Before including the prompt")
        missing = verify(manifest, wheel)
        render(missing)
        with ZipFile(wheel, "a") as bundle:
            bundle.write(prompt, "agent/prompts/review.md")
        print("After including the prompt")
        fixed = verify(manifest, wheel)
        render(fixed)
        if (
            missing["findings"] != [{"path": "agent/prompts/review.md", "status": "missing"}]
            or fixed["matched"] != 1
        ):
            raise ValueError("unexpected demo result")


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Check data observed during a smoke run against a wheel."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    rec = commands.add_parser("record", help="run a local Python smoke script and save its readset")
    rec.add_argument("--root", type=Path, required=True, help="source import root, for example src")
    rec.add_argument("--out", type=Path, required=True, help="destination JSON manifest")
    rec.add_argument(
        "--include",
        action="append",
        default=[],
        help="optional case-sensitive path glob; repeatable",
    )
    rec.add_argument("script", type=Path)
    rec.add_argument("args", nargs=argparse.REMAINDER)
    check = commands.add_parser("check", help="compare a readset with a built wheel")
    check.add_argument("manifest", type=Path)
    check.add_argument("wheel", type=Path)
    check.add_argument("--json", action="store_true")
    commands.add_parser("demo", help="try a missing prompt followed by a matching archive")
    args = parser.parse_args(argv)
    try:
        if args.command == "record":
            count = capture(args.root, args.out, args.script, args.args, args.include)
            print(f"Recorded {count} data resource(s)")
        elif args.command == "demo":
            demo()
        else:
            result = verify(args.manifest, args.wheel)
            if args.json:
                print(json.dumps(result, indent=2))
            else:
                render(result)
            return int(bool(result["findings"]))
        return 0
    except (OSError, ValueError, BadZipFile, RuntimeError, EOFError) as exc:
        print(f"wheel-readset: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
