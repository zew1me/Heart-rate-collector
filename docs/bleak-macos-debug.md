# macOS Bleak discovery investigation

## Confirmed cause

In a macOS 26.5.2 test, a CLI scan launched from an integrated terminal was
killed before Bleak could return. The macOS diagnostic report identified a
Bluetooth privacy check: the responsible host app lacked
`NSBluetoothAlwaysUsageDescription`. Bluetooth was on. This crash does not
indicate a problem with the strap or its advertisements.

## Isolate the host app

Open **Apple Terminal.app** directly (not an embedded terminal) and run:

```sh
uv run --locked python -m lib.cli scan --timeout 10
```

If macOS prompts, allow Bluetooth access. If access was previously denied,
check System Settings → Privacy & Security → Bluetooth for the launching app.
Do not change the host app's signed bundle or reset all permissions. An
integrated terminal may still inherit the outer app's privacy identity.

**Verified:** Apple Terminal.app discovered a real Polar H10. A separate
15-second CLI recording on `refactor/recording-ports` then connected to it,
captured both RR and ECG samples, stopped on time, and wrote both CSVs plus
the settings snapshot. The GUI initially missed the H10 in a five-second
scan, then listed it after the GUI scan window was increased to ten seconds.
A GUI recording also reported success after Stop and produced the RR, ECG and
settings CSVs. Only file presence and nonzero size were checked for the GUI
run; no recorded data or identifiers are included here.

If the Terminal scan completes but does not find the H10, check that the strap
is awake (moisten the electrodes) and temporarily disconnect an app that may
be holding the sensor's BLE connection. Then run Bluetooth discovery again.
After a successful scan, use the identifier it prints:

```sh
uv run --locked python -m lib.cli status "$DEVICE"
uv run --locked python -m lib.cli record "$DEVICE" --output /tmp/h10-smoke --duration 10 --ecg
```

Set `DEVICE` to the identifier from that scan. The second command writes
personal signal data locally. Do not include sample data or device identifiers
in repository changes or shared logs.

If Apple Terminal also gets killed, check the newest Python crash report in
`~/Library/Logs/DiagnosticReports` for the termination namespace, missing usage
key and responsible process. A second TCC kill is different from a successful
scan with an empty result.
