"""Composition root shared by the Typer commands and the Qt workers."""

from lib.ble import BleakSensor
from lib.csv_output import CsvRecordingOutput
from lib.recording import RecordingSession


def create_recording_session(address, output_prefix, **options):
    return RecordingSession(
        address, output_prefix, source=BleakSensor(), output=CsvRecordingOutput(), **options,
    )
