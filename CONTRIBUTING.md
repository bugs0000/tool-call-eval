# Contributing

Issues and pull requests are welcome. Please keep changes small and include a test
for any new behaviour.

## Running the checks

The package has no runtime dependencies. You need Python 3.10 or newer, `pytest`
and (optionally) `ruff`:

```console
$ python -m pip install pytest ruff
$ ruff check .
$ python -m pytest -q
```

CI runs the same commands on Ubuntu, Windows and macOS with Python 3.10 and 3.13,
and checks that `pip install .` works.

`tests/test_real_mcp_guard.py` is skipped unless an `mcp-guard-cli` binary is on
PATH. To run it, build [mcp-guard-cli](https://github.com/gchaitanyabharath9/mcp-guard-cli)
with `cargo build --release` and add its `target/release` directory to PATH.

## Guidelines

- No network access in tests; no new runtime dependencies without discussion.
- Keep line endings LF (`.gitattributes` enforces this).
- Describe what the tool does, not what it promises: README claims need a test or
  real command output behind them.
- Add a line to `CHANGELOG.md` under "Unreleased" for user-visible changes.

## Security issues

Please do not open a public issue for a security problem; see [SECURITY.md](SECURITY.md).
