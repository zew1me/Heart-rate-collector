# ADR-003: Record every RR interval; no averaging mode

**Status:** Accepted

**Date:** 2026-12-21

## Context

A Polar H10 heart rate notification can carry several RR intervals. Upstream
records them in one of two ways: one sample per interval (the default), or a
single mean per notification (the "Average RR intervals" checkbox, and
`--average-rr` in this fork's CLI). ADR-001 describes `lib/recording.py` as
owning "RR expansion/averaging".

A mean is not a measured beat interval. It flattens beat-to-beat variability,
so an sdNN computed from it understates the real value, and its timestamp is the
arrival of the notification rather than the time of any beat. Upstream's own
commit b04b360 makes the same point about the default mode.

## Decision

Always record each RR interval as its own sample. Remove the averaging mode:
the GUI checkbox, the `--average-rr` option, the `average_rr` setting, and the
code that computed the mean.

Timestamps are unchanged from the former default. The newest interval is
stamped with the arrival of the notification, and each earlier one is placed
before it by the sum of the intervals that follow it.

## Alternatives considered

- Keep averaging as an opt-in setting. It was already off by default, but it
  leaves a second code path, and a way to write values that are not beat
  intervals into the CSV that this project treats as its data.
- Hide the control but keep the code. This leaves code that only a
  hand-edited `config.json` could still reach.

## Consequences

- A recording made with the default settings is unchanged.
- `record --average-rr` now fails with a usage error, and
  `config-<timestamp>.csv` no longer has an `average_rr` column. The RR and ECG
  CSVs keep their file names and columns.
- A stale `average_rr` key, for example in a hand-edited `config.json`, has no
  effect on the recording. Like any other key, it is still copied to the config
  snapshot.
- This fork diverges from upstream here. Upstream implements averaging in
  `lib/Data_collector.py` and `app.py`, while this fork's recording logic lives
  in `lib/recording.py`. A merge can therefore bring the mode back through
  those two upstream files. When merging upstream, drop its averaging code and
  keep the per-interval path.
- ADR-001's decision to use ports and adapters stands. Only its mention of
  averaging is outdated.
