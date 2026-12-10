# Changelog

All notable changes to this project are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses
[Semantic Versioning](https://semver.org/). Nothing has been published to PyPI.

## [Unreleased]

## [0.3.1] - 2026-12-10

### Changed

- Packaging only: `project.license` is now the SPDX expression `Apache-2.0` with `license-files`, replacing the deprecated table form and license classifier (setuptools 77 or later is required to build).
- Releases are published to PyPI from GitHub Actions with trusted publishing (no stored token); the publish job needs the maintainer's approval. The old manual `release.yml`, which targeted a self-hosted runner, is removed.

## [0.3.0] - 2026-12-10

### Changed

- Renamed from `py-agentic-eval` to `tool-call-eval` (repository, package and import package `tool_call_eval`). GitHub redirects the old repository URL.

### Added

- `--retries N` for subprocess start failures and error exits, with retry counts
  in report detail; allow, deny and timeout are never retried (#11, @amirplop).
- `--fail-under ACCURACY` and `--max-false-allow N` exit-status thresholds for CI.
- `--junit PATH` JUnit XML output (`Report.to_junit_xml()`).
- `--jobs N` thread-pool runner; results keep case-file order (`evaluate(..., jobs=N)`).
- `Report.summary` property.
- An `mcp-guard-cli` policy for the example cases, and a test that runs them through a
  real `mcp-guard-cli` binary when one is on PATH (skipped otherwise).
- Deterministic hostile-input tests (fixed-seed xorshift, 10,000 random and mutated case lines).
- CI on Ubuntu, Windows and macOS with Python 3.10 and 3.13 (plus 3.14 on Ubuntu); Dependabot.

### Fixed

- Subprocess requests now use unique increasing JSON-RPC ids per guard instance,
  including parallel runs; report detail identifies the request id (#10, @amirplop).
- A case file with an escaped unpaired surrogate (`"\ud800"`) was accepted and then crashed
  the subprocess guard; it is now rejected with a `file:line:` message.
- Printing a report with characters the console encoding cannot represent (for example a
  non-ASCII case id piped on Windows) raised `UnicodeEncodeError`; such characters are now
  backslash-escaped.

## [0.2.0] - 2026-12-10 (not tagged)

Rewrite. The 0.1 code was a placeholder (a `langgraph_guard` module with no working
integration) and was removed.

### Added

- Strict JSONL case files (`id`, `tool`, `arguments`, `expected`, `tags`) with `file:line:`
  errors.
- Python callable guards (`--guard module:function`) and subprocess guards (`--guard-cmd`)
  using the exit-code convention of `mcp-guard-cli` (0 allow, 2 deny), with a timeout.
- Text and JSON reports: confusion matrix, accuracy, false allows and denies, errors,
  timeouts, per-tag breakdown.
- Apache-2.0 `LICENSE`, CI with ruff and pytest on Ubuntu.

### Removed

- The placeholder module and its test. There is no agent-framework integration.

## [0.1.0] - 2026-12-06

- Initial placeholder repository.

[Unreleased]: https://github.com/gchaitanyabharath9/tool-call-eval/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/gchaitanyabharath9/tool-call-eval/releases/tag/v0.3.0
[0.1.0]: https://github.com/gchaitanyabharath9/tool-call-eval/releases/tag/v0.1.0
