# ADR-001: Recording ports for the GUI and CLI

**Status:** Accepted

**Date:** 2026-12-01

## Context

The GUI and CLI already share one recording workflow, but the workflow itself
opens Bleak clients, parses Bluetooth packets, and writes CSVs. That makes a
workflow test depend on a fake Bleak client as well as on files and CSV schemas.

## Decision

Use ports and adapters for recording, without reorganizing the whole app.
`lib/recording.py` owns the session, timing, RR expansion/averaging and sdNN.
Its outbound ports live in `lib/recording_ports.py`: one provides decoded
measurements via a scoped stream and one writes recording artifacts. The
Bleak adapter owns notification subscriptions and uses `lib/polar_packets.py`
to decode packets. The CSV adapter owns file naming and serialization.
`lib/wiring.py` selects the adapters for both the Typer CLI and the Qt worker.

Keep CLI commands, the GUI, and the existing CSV contract. Scan and status remain
small calls to the BLE adapter; plotting and tapping stay GUI-only.

## Alternatives considered

- Keep monkeypatching Bleak from workflow tests. Smaller initial change, but
  the workflow would still know the Bluetooth protocol and filesystem details.
- Add layers and ports for every operation. More uniform, but unnecessary for
  the current size and would increase the blast radius of this refactor.

## Consequences

Workflow tests can feed typed measurements and capture writes in memory.
Adapter tests remain responsible for byte decoding, BLE cleanup and CSV
compatibility. No dependency injection framework or new runtime dependency is
needed.
