# Heart Rate Collector

This repository contains the source code of a heart rate and ECG collector from a Polar H10 sensor. This application allows users to connect to a Polar H10 device, collect heart rate, RR intervals, and ECG data, visualize the data in real-time, and save it for further analysis.

> **This is a fork.** It is based on the upstream project [mmuramatsu/Heart-rate-collector](https://github.com/mmuramatsu/Heart-rate-collector) and is maintained at [zew1me/Heart-rate-collector](https://github.com/zew1me/Heart-rate-collector). Requests for features and fixes are welcome here, and the maintainer is happy to add support for them. Please also raise them upstream, so the original project benefits. See [AGENTS.md](AGENTS.md) for how changes in this fork are organised.

## Features

*   **Bluetooth Low Energy (BLE) Connectivity:** Scan for and connect to Polar H10 devices.
*   **Real-time Data Collection:** Collect Heart Rate (HR), RR-intervals, and Electrocardiogram (ECG) data.
*   **Real-time Visualization:** Display the collected data in a real-time plot, with options to customize the displayed variable (HR or sdNN), time window, and to show a decision boundary.
*   **Data Processing:** Clean RR-intervals by removing outliers and ectopic beats, and calculate the standard deviation of NN intervals (sdNN).
*   **Experiment Modes:** Includes a "Tapping Experiment" mode to record timestamps of key presses during data collection.
*   **Data Export:** Save the collected data in CSV format for further analysis.
*   **Configuration:** A settings window allows to configure the experiment parameters, which are saved in a `config.json` file.
*   **Cross-Platform:** Built with PyQt5, it should run on Windows, macOS, and Linux.
*   **Command line interface:** A [Typer](https://typer.tiangolo.com/)-based CLI records the same data without the GUI, which is useful on headless machines and in scripts.

## Screenshots

![Main Window](images/mainWindow.png)

## Requirements

### Hardware

*   A Polar H10 heart rate sensor.
*   A computer with Bluetooth Low Energy (BLE) support.

### Software

*   Python 3.10 or later.
*   [uv](https://docs.astral.sh/uv/getting-started/installation/) for managing the project environment and dependencies. uv can also install Python if needed.

Runtime and development dependencies are declared in `pyproject.toml` and resolved in `uv.lock`. The development dependencies include `pytest` and `ruff`.

## Installation

1.  Clone this repository to your local machine:

    ```bash
    git clone https://github.com/zew1me/Heart-rate-collector.git
    ```

2.  Navigate to the project directory:

    ```bash
    cd Heart-rate-collector
    ```

3.  Install the locked dependencies into a project-local virtual environment:

    ```bash
    uv sync --locked
    ```

    To run the tests, use `uv run --locked pytest`.

## Usage

1.  Run the application:

    ```bash
    uv run --locked python app.py
    ```

2.  The main window will appear. Click the "Scan" button to search for Polar devices.

3.  Select your device from the dropdown menu.

4.  Click "Check device status" to get information about the selected device (model, battery, etc.).

5.  Enter a filename for the output files in the "Output filename" field.

6.  Configure the experiment using the "Experiment settings" button. Here you can set parameters for the plot, sdNN calculation, and decision boundaries.

7.  Select the desired options:
    *   **Display graph:** Show a real-time plot of the data.
    *   **Collect ECG:** Collect ECG data in addition to HR and RR.
    *   **Save current time:** Save the system time for each data point.
    *   **Tapping experiment:** Enable the tapping experiment mode.

8.  Click "Start collecting" to begin data collection. A new window will appear showing the collection status and the real-time plot (if enabled).

9.  Click "Stop" to stop the data collection.

## Command line interface

Data collection is also available without the GUI. The CLI does not import PyQt5, so it works on machines without a working Qt installation, and it is meant to be scripted:

```bash
# 1. Search for the sensor and note the identifier in the last column
uv run --locked python -m lib.cli scan --timeout 10

# 2. Read the model and the battery level of the sensor
uv run --locked python -m lib.cli status <identifier>

# 3. Record one minute of HR/RR (and ECG) into recordings/session-01
uv run --locked python -m lib.cli record <identifier> --output recordings/session-01 --duration 60 --ecg
```

*   `record` stops after `--duration` seconds. The first Ctrl+C requests a graceful stop and attempts to save the recorded data. A second Ctrl+C forces an abort and may discard unsaved samples.
*   `--flush-interval` sets the time between writes to disk (default: 5 seconds; `0` writes on each poll, about four times a second).
*   `--save-current-time` and `--average-rr` behave like the checkboxes of the GUI.
*   Every command documents its options through `--help`, for example `uv run --locked python -m lib.cli record --help`.
*   Plotting, the tapping experiment and the sdNN/decision-boundary settings remain GUI-only.

The CLI and GUI create the sample files and settings snapshot before connecting. Both append and sync new rows while recording and try to flush any remaining samples on stop or disconnect. After an abrupt process exit, completed flushes remain readable; an interrupted write may leave a partial final row.

## Output Files

Every sample file shares one timestamp per session and is written next to the chosen output name: in the working directory for the GUI, and next to the `--output` prefix for the command line interface.

*   **`<output_filename>-rr-<timestamp>.csv`:** Contains heart rate (bpm) and RR intervals (milliseconds). RR intervals are converted from Bluetooth's 1/1024-second units before averaging, sdNN calculation, or export.
*   **`<output_filename>-ecg-<timestamp>.csv`:** Contains the collected ECG data (if the "Collect ECG" option was enabled).
*   **`<output_filename>-tapping-<timestamp>.csv`:** Contains the timestamps of the key presses during the tapping experiment (if enabled).
*   **`<output_filename>-graph-<timestamp>.svg`:** Contains a saved image of the plot at the end of the collection (if "Display graph" was enabled).
*   **`<output_filename>-config-<timestamp>.json`:** Contains the session options and experiment settings, written at startup.
*   **`config.json`:** Contains the settings from the "Experiment settings" window.

RR and ECG CSVs have a header and no index column. `time` is elapsed seconds; ECG `timestamp` is the sensor timestamp in nanoseconds and `ecg` is in microvolts. The `current_time` column is optional, and the RR file includes `sdNN` in the GUI’s sdNN mode.

## Architecture

The Typer CLI and Qt worker use the same recording workflow. Bluetooth and
CSV export are replaceable adapters, so the workflow can be tested without a
sensor or real files. See [ADR-001](docs/decisions/ADR-001-recording-ports.md)
and [ADR-002](docs/decisions/ADR-002-streaming-recording-output.md).

## Contributing

Contributions are welcome. Open an issue or pull request here for fork-specific changes. For features, fixes, and bug reports that would help the original project, please also open them upstream at [mmuramatsu/Heart-rate-collector](https://github.com/mmuramatsu/Heart-rate-collector).

CI runs the tests and Ruff's Pyflakes and unused-argument checks. To run the same checks locally after `uv sync --locked`:

```bash
uv run --locked ruff check .
uv run --locked pytest
```

Ruff configuration is in `ruff.toml`; prefix intentionally unused callback arguments with `_`. Contributors and coding agents should also read [AGENTS.md](AGENTS.md).

## License

This project is licensed under the MIT License - see the [LICENSE](LICENSE) file for details.