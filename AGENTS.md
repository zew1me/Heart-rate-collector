# AGENTS.md

Guidance for coding agents and humans working in this repository.

## Project

Heart Rate Collector records heart rate, RR intervals, and ECG from a Polar H10
sensor over Bluetooth Low Energy. It has two front ends: a PyQt5 GUI (`app.py`)
and a Typer CLI (`lib/cli.py`). Python 3.10 or later.

## Fork and upstream

- This repository is a fork of
  [mmuramatsu/Heart-rate-collector](https://github.com/mmuramatsu/Heart-rate-collector).
  The git remote `upstream` points there. The fork is maintained at
  `zew1me/Heart-rate-collector`, which the remote `origin` points to. `master`
  tracks `origin/master`.
- The maintainer is happy to add support for things in this fork, but requests
  should also go upstream. When a change is not specific to this fork, keep it
  self-contained so it can be proposed upstream: a branch based on
  `upstream/master` (or cherry-picked commits) with a focused commit. Say in the
  PR description that it is a fork-derived change.
- Fork-only changes, such as local tooling or fork-specific docs, stay in this
  fork and are not proposed upstream.
- Do not push to `upstream`, open or comment on issues or PRs on either remote,
  or push branches to `origin`, unless the user asks for that action in the
  current request. These are externally visible actions.

## Setup and commands

- Install with `uv sync --locked`. Run everything through `uv run --locked`.
  Do not use pip or `requirements.txt`; that file was removed in favour of
  `pyproject.toml` and `uv.lock`.
- Before committing, run the same checks as CI (`.github/workflows/ci.yml`):

  ```bash
  uv run --locked ruff check .
  uv run --locked pytest
  ```

- To add or remove a dependency, use `uv add` or `uv remove` so that
  `pyproject.toml` and `uv.lock` change together. Do not edit `uv.lock` by hand.
- Ruff is configured in `ruff.toml` with the Pyflakes, unused-argument, and
  stale-`noqa` rules. Prefix intentionally unused callback arguments with `_`.
- No pre-commit, lefthook, Make, or task runner is configured. Do not add one
  without asking.

## Architecture

- `app.py` and the GUI modules in `lib/` (`Data_collector.py`,
  `Collect_window.py`, `Tapping_thread.py`, and others) form the PyQt5 GUI.
- `lib/cli.py` is the Typer CLI. It must not import PyQt5, so it works on
  headless machines.
- `lib/recording.py` owns the recording workflow: session, timing, one sample
  per RR interval, and sdNN. Its outbound ports are in
  `lib/recording_ports.py`.
- The adapters are `lib/ble.py` (Bleak), `lib/polar_packets.py` (packet
  decoding), and `lib/csv_output.py` (file naming and CSV writing).
- `lib/wiring.py` selects the adapters for both the CLI and the Qt worker.
- Architectural decisions are recorded as ADRs in `docs/decisions/`. Add a new
  numbered ADR for a significant decision. To change an accepted decision, write
  a new ADR that supersedes it; do not rewrite the old one.

## Conventions

- Use Conventional Commits, as the existing history does: `feat:`, `fix(rr):`,
  `docs:`, `ci:`, `chore:`, and so on.
- Tests must not need a Polar H10 or Bluetooth hardware. Use fakes, as in
  `tests/test_ble.py` and `tests/test_recording.py`. Real-device checks are
  manual; see `docs/bleak-macos-debug.md`.
- BLE RR intervals arrive in 1/1024-second units. Convert them to milliseconds
  before sdNN calculation or export.
- Record every RR interval of a notification as its own sample. Averaging them
  was removed from this fork
  ([ADR-003](docs/decisions/ADR-003-no-rr-averaging.md)); do not reintroduce it,
  including when merging upstream.
- Keep the CSV output stable (file names and columns). The GUI and CLI write the
  same files.
- Do not commit recordings, CSV or SVG output, `config.json`, `.venv/`, caches,
  or local tool state such as `.pi/`.
