# Wheel Readset

Check that the prompt files, schemas and templates your Python agent opened in a local smoke test actually ship in its wheel.

A source checkout can load a template chosen from a task name or language while the published package leaves that file out. Wheel Readset records those runtime paths and compares their bytes with the built artifact. It works offline with CPython 3.11+ and has no third-party runtime dependencies.

## Try it

```sh
python -m pip install https://github.com/zhaizhoux/wheel-readset/releases/download/v0.1.0/wheel_readset-0.1.0-py3-none-any.whl
```

Run `wheel-readset demo` for an offline example. It starts a local smoke script that chooses a prompt by name, records the lookup, then checks two small example archives.

```text
Before including the prompt
0/1 observed resources match
  missing  "agent/prompts/review.md"
After including the prompt
1/1 observed resources match
```

## Check your own wheel

1. Choose a trusted Python smoke script that exercises the loader from your checkout. Supply the arguments your agent uses. For a project with `src/my_agent/`, the import root is `src`.

   ```sh
   wheel-readset record --root src --out reads.json tests/smoke_prompts.py review
   ```

2. Build your wheel normally. For projects using the `build` frontend:

   ```sh
   python -m build --wheel
   ```

3. Compare the recorded paths against the resulting wheel. Substitute your actual filename.

   ```sh
   wheel-readset check reads.json dist/my_agent-0.1.0-py3-none-any.whl --json
   ```

`missing` identifies a resource absent from the wheel's installed package paths. `changed` identifies a size or SHA-256 mismatch, including same-length edits. The check accounts for wheel members that install from `.data/purelib` or `.data/platlib`. It opens the ZIP directly without importing the wheel.

The `check` exit codes are **0** for a match, **1** for missing or changed resources and **2** for invalid inputs. In CI, run `check` only after `record` succeeds. A successful recording atomically replaces a prior readset at the same path. A failed recording leaves it intact.

## What gets recorded

- The recorder runs your script in a child Python process with the script directory and the selected import root on the import path. It observes read-only `open` attempts for existing regular files within that root. A successful smoke script must actually exercise the behavior you care about.
- Only package-relative paths, byte counts and SHA-256 digests enter the manifest. Smoke-script output goes to the usual stdout and stderr. Hashes are taken when the script finishes, so keep the source assets stable during the run.
- Python code, bytecode, native modules and packaging metadata directories are excluded. Narrow the data set with repeated filters such as `--include "my_agent/prompts/*.md"` before the script argument. Globs match the full relative path and `*` can span directories.
- Coverage is limited to paths exercised in that interpreter. Native-library I/O, child processes, descriptor-only opens, reads during interpreter shutdown and lookups relative to a separate directory descriptor are outside its scope. An empty readset is an error.

## A real packaging regression

The SkillOpt 0.2.0 prompt loader could read `analyst_error.md` from its tagged source. Checking that trace against the wheel released on PyPI reported the file as missing. This is a reproduction on that specific historical version. [Upstream issue](https://github.com/microsoft/SkillOpt/issues/117)

## Development

```sh
python -m unittest discover -s tests -v
ruff check .
ruff format --check .
python -m build
```
