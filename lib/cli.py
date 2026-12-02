"""Command line interface for the heart rate collector.

Run it with ``uv run --locked python -m lib.cli --help``.
"""

from __future__ import annotations

import asyncio
import signal
from pathlib import Path

import typer

from lib.ble import describe_error, discover_devices, read_device_status
from lib.wiring import create_recording_session

app = typer.Typer(add_completion=False, no_args_is_help=True,
                  help='Collect heart rate and ECG data from a Polar H10 sensor.')


@app.command()
def scan(timeout: float = typer.Option(5.0, '--timeout', '-t', min=1.0,
                                      help='Seconds to listen for BLE advertisements.')):
    '''
    List nearby BLE devices.

    Polar sensors are marked with an asterisk; their identifier is what the
    other commands expect.
    '''

    try:
        devices = asyncio.run(discover_devices(timeout=timeout))
    except Exception as error:
        typer.echo(f'Error: {describe_error(error)}', err=True)
        raise typer.Exit(code=1)

    if not devices:
        typer.echo('No BLE devices found. Check that Bluetooth is enabled.')
        raise typer.Exit(code=1)

    for device in devices:
        marker = '*' if device.is_polar else ' '
        typer.echo(f'{marker} {device.name:<24} {device.address}')

    if not any(device.is_polar for device in devices):
        typer.echo('\nNo Polar sensor found. Move closer to the sensor and scan again.')
        raise typer.Exit(code=1)


@app.command()
def status(device: str = typer.Argument(..., metavar='DEVICE',
                                        help='Device identifier reported by "scan".')):
    '''
    Show the model, manufacturer and battery level of a sensor.
    '''

    try:
        device_status = asyncio.run(read_device_status(device))
    except Exception as error:
        typer.echo(f'Error: {describe_error(error)}', err=True)
        raise typer.Exit(code=1)

    for line in device_status.as_lines():
        typer.echo(line)


@app.command()
def record(device: str = typer.Argument(..., metavar='DEVICE',
                                        help='Device identifier reported by "scan".'),
           output: Path = typer.Option(Path('recording'), '--output', '-o',
                                       help='Prefix of the output CSV files.'),
           duration: float = typer.Option(0.0, '--duration', '-d', min=0.0,
                                          help='Stop after this many seconds (0 records until Ctrl+C).'),
           ecg: bool = typer.Option(False, '--ecg',
                                    help='Also record ECG samples.'),
           save_current_time: bool = typer.Option(False, '--save-current-time',
                                                  help='Also record the local machine time of every sample.'),
           average_rr: bool = typer.Option(False, '--average-rr',
                                           help='Average the RR intervals of one BLE packet into a single sample.')):
    '''
    Record heart rate and RR intervals until Ctrl+C or --duration elapses.

    The data is written to "<output>-rr-<timestamp>.csv" (and to
    "<output>-ecg-<timestamp>.csv" with --ecg) next to a "config-<timestamp>.csv"
    snapshot of the settings used for the session.
    '''

    session = create_recording_session(device,
                               output,
                               capture_ecg=ecg,
                               save_current_time=save_current_time,
                               settings={'average_rr': average_rr},
                               duration=duration or None,
                               log=typer.echo,
    )

    # Turn Ctrl+C into a stop request so that the data recorded so far is saved
    # and the device is disconnected instead of the process dying mid-stream.
    # A second Ctrl+C aborts immediately, which matters while the process is
    # waiting for a connection attempt that the stop request cannot interrupt.
    presses = []

    def request_stop(_signum, _frame):
        presses.append(1)

        if len(presses) == 1:
            session.request_stop()
            return

        signal.signal(signal.SIGINT, signal.default_int_handler)
        raise KeyboardInterrupt

    previous_handler = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, request_stop)

    try:
        result = asyncio.run(session.run())
    finally:
        signal.signal(signal.SIGINT, previous_handler)

    if result.rr_file is None and result.ecg_file is None:
        typer.echo('No samples were recorded.', err=True)

    for path in (result.rr_file, result.ecg_file, result.config_file):
        if path is not None:
            typer.echo(f'Saved {path}')

    if result.rr_samples or result.ecg_samples:
        typer.echo(f'Collected {result.rr_samples} RR samples and {result.ecg_samples} ECG samples.')

    if not result.ok:
        typer.echo(f'Error: {result.error}', err=True)
        raise typer.Exit(code=1)


def main():
    '''
    Entry point of the command line interface
    '''

    app()


if __name__ == '__main__':
    main()
