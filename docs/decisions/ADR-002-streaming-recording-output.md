# ADR-002: Stream recording output to disk

**Status:** Accepted

Extends [ADR-001](ADR-001-recording-ports.md) and supersedes its CSV compatibility decision.

## Context

Writing samples only after the sensor stops makes a recording invisible while it
runs and loses the entire session on a crash or forced termination.

## Decision

Keep separate RR and optional ECG CSVs, with one header and no pandas index.
Create them alongside a JSON settings snapshot before connecting. The recording
output port opens one sink per stream; the workflow tracks how much each sink has
written. Each append flushes and syncs the file to disk. Schedule writes in the
session loop, not in Bluetooth callbacks, and flush once more and close the sinks
on exit, including on disconnect or error. A failed append is not retried because
it may already have written part of its batch.

The GUI and CLI use the same five-second default. The CLI can change it with
`--flush-interval`. Existing in-memory history is retained for now; changing
plotting or sdNN behavior is outside this decision.

## Consequences

Files can be inspected during a recording. Completed flushes survive abrupt
process termination; an interrupted write can leave a partial final row and
samples not yet flushed can be lost. Syncing inline can briefly delay the loop
on slow storage, but avoids concurrent writers and keeps shutdown ordering simple.
There are no new dependencies.
