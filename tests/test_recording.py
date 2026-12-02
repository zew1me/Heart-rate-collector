"""Tests for the Qt-free recording pipeline."""

import asyncio
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest

from lib import ble, recording
from lib.ble import (
    BATTERY_LEVEL_UUID,
    HEART_RATE,
    MANUFACTURER_NAME_UUID,
    MODEL_NBR_UUID,
    PMD_CONTROL,
    PMD_DATA,
)
from lib.Data import session_timestamp
from lib.recording import RecordingSession

ADDRESS = 'AA:BB:CC:DD:EE:FF'


class FakeClient:
    """Minimal stand-in for bleak.BleakClient."""

    def __init__(self, packets=None, connected=True):
        self.packets = packets or {}
        self.is_connected = connected
        self.characteristics = {
            MODEL_NBR_UUID: b'Polar H10',
            MANUFACTURER_NAME_UUID: b'Polar Electro Oy',
            BATTERY_LEVEL_UUID: b'\x5f',
            PMD_CONTROL: b'',
        }
        self.notifications = {}
        self.writes = []

    async def __aenter__(self):
        self.opened = True
        if not self.is_connected:
            raise RuntimeError('could not connect to the device')
        return self

    async def __aexit__(self, *_exc_info):
        self.is_connected = False
        return False

    async def read_gatt_char(self, uuid):
        return self.characteristics[uuid]

    async def write_gatt_char(self, uuid, data):
        self.writes.append((uuid, data))

    async def start_notify(self, uuid, callback):
        self.notifications[uuid] = callback

        # Deliver the canned packets as soon as the subscription exists
        for packet in self.packets.get(uuid, []):
            callback(uuid, packet)

    async def stop_notify(self, uuid):
        self.notifications.pop(uuid, None)

    async def disconnect(self):
        self.is_connected = False


def heart_rate_packet(hr, rr_intervals_ms):
    """Build a BLE Heart Rate Measurement packet with RR intervals in ms.

    The Bluetooth specification encodes RR intervals in 1/1024 second units, so
    the values are converted back into that unit here.
    """
    data = bytearray([0b00010000, hr])
    for rr in rr_intervals_ms:
        data += round(rr * 1024 / 1000).to_bytes(2, 'little')

    return data


def ecg_packet(samples, base_timestamp_ns=1_000_000_000):
    """Build a Polar PMD ECG packet with 3 byte samples."""
    data = bytearray([0x00])
    data += int(base_timestamp_ns).to_bytes(8, 'little')
    data += bytearray([0x00])
    for sample in samples:
        data += int(sample).to_bytes(3, 'little', signed=True)

    return data


def parsing_session(tmp_path, **kwargs):
    """Create a session that is only used to parse BLE packets."""
    kwargs.setdefault('log', lambda _message: None)

    return RecordingSession(ADDRESS, tmp_path / 'session', **kwargs)


def build_session(monkeypatch, client, tmp_path, **kwargs):
    """Create a session wired to a fake client and a fast polling interval."""
    monkeypatch.setattr(recording, 'BleakClient', lambda _address: client)
    monkeypatch.setattr(recording, 'POLL_INTERVAL_SECONDS', 0.01)

    kwargs.setdefault('duration', 0.02)
    kwargs.setdefault('log', lambda _message: None)

    return RecordingSession(ADDRESS, tmp_path / 'session', **kwargs)


@pytest.mark.parametrize(('payload', 'heart_rate'), [
    ('10 48 00 04', 72),
    ('11 2c 01 00 04', 300),
    ('18 48 34 12 00 04', 72),
    ('1b 2c 01 34 12 00 04', 300),
])
def test_parse_rr_respects_optional_fields(tmp_path, payload, heart_rate):
    session = parsing_session(tmp_path)

    session._handle_heart_rate(None, bytearray.fromhex(payload))

    assert session.data_rr.hr_values == [heart_rate]
    assert session.data_rr.rr_values == [1000.0]


def test_parse_rr_expands_beats_in_order_and_backdates_timestamps(tmp_path, monkeypatch):
    received_at = datetime(2025, 1, 1, 12, 0, 10)
    monkeypatch.setattr(recording, 'time', SimpleNamespace(time=received_at.timestamp))
    session = parsing_session(tmp_path, save_current_time=True,
                              settings={'representation_type': 1, 'rr_window': 10})

    # RR ticks in oldest-to-newest order: 1024, 992, 960.
    session._handle_heart_rate(None, bytearray.fromhex('10 3e 00 04 e0 03 c0 03'))

    assert session.data_rr.hr_values == [62, 62, 62]
    assert session.data_rr.rr_values == [1000.0, 968.75, 937.5]
    assert session.data_rr.time == pytest.approx([-1.90625, -0.9375, 0.0])
    assert session.data_rr.current_time == [
        (received_at - timedelta(seconds=1.90625)).time(),
        (received_at - timedelta(seconds=0.9375)).time(),
        received_at.time(),
    ]
    assert session.data_rr.std == pytest.approx([0.0, 15.625, 25.515518])


def test_parse_rr_averages_in_milliseconds(tmp_path):
    session = parsing_session(tmp_path, settings={'average_rr': True})

    session._handle_heart_rate(None, bytearray.fromhex('10 3d 00 04 e0 03'))

    assert len(session.data_rr.time) == 1
    assert session.data_rr.hr_values == [61]
    assert session.data_rr.rr_values == [984.375]
    assert session.data_rr.current_time == []


@pytest.mark.parametrize('payload', [
    '',                       # No flags.
    '00 48',                  # Heart rate only; no RR flag.
    '08 48 34 12',            # Energy expended but no RR flag.
    '11 2c',                  # Truncated UINT16 heart rate.
    '18 48 34',               # Truncated energy expended.
    '10 48',                  # RR flag without an interval.
    '10 48 00',               # No complete interval.
    '10 48 00 04 ff',         # Complete interval followed by a truncated one.
])
def test_parse_rr_ignores_packets_without_valid_rr_data(tmp_path, payload):
    session = parsing_session(tmp_path)

    session._handle_heart_rate(None, bytearray.fromhex(payload))

    assert session.data_rr.time == []
    assert session.data_rr.hr_values == []
    assert session.data_rr.rr_values == []


def test_session_timestamp_is_windows_safe_and_keeps_milliseconds():
    moment = datetime(2026, 1, 2, 3, 4, 5, 678000)

    assert session_timestamp(moment) == '2026-01-02T03-04-05.678'


def test_record_writes_rr_csv(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(70, [900]), heart_rate_packet(71, [850, 860])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path)

    result = asyncio.run(session.run())

    assert result.ok, result.error
    assert result.rr_file == tmp_path / f'session-rr-{session.timestamp}.csv'
    assert result.config_file == tmp_path / f'config-{session.timestamp}.csv'
    assert result.ecg_file is None
    assert result.rr_samples == 3

    # The files start with the pandas index, which is kept to leave the output
    # format used by the GUI untouched.
    frame = pd.read_csv(result.rr_file, index_col=0)
    assert list(frame.columns) == ['time', 'heart rate', 'rr interval']
    assert list(frame['heart rate']) == [70, 71, 71]
    assert list(frame['rr interval']) == pytest.approx([900, 850, 860], rel=0.01)


def test_rr_csv_header_is_unchanged(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(70, [900])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path)

    result = asyncio.run(session.run())

    header = Path(result.rr_file).read_text().splitlines()[0]

    assert header == ',time,heart rate,rr interval'


def test_expanded_rr_intervals_get_ordered_timestamps(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(60, [1000, 800])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path)

    result = asyncio.run(session.run())

    time_values = list(pd.read_csv(result.rr_file, index_col=0)['time'])

    # The earlier beat of the packet is placed before the latest beat
    assert time_values[0] == pytest.approx(time_values[1] - 0.8, abs=0.01)


def test_average_rr_stores_one_sample_per_packet(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(60, [900, 1000])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path,
                            settings={'average_rr': True})

    result = asyncio.run(session.run())

    assert result.rr_samples == 1
    assert list(pd.read_csv(result.rr_file, index_col=0)['rr interval']) == pytest.approx([950], rel=0.01)


def test_record_writes_ecg_csv(monkeypatch, tmp_path):
    samples = [10, -20, 30, 40]
    packets = {PMD_DATA: [ecg_packet(samples)], HEART_RATE: [heart_rate_packet(60, [900])]}
    client = FakeClient(packets)
    session = build_session(monkeypatch, client, tmp_path, capture_ecg=True)

    result = asyncio.run(session.run())

    assert result.ok, result.error
    assert client.writes == [(PMD_CONTROL, ble.ECG_WRITE)]
    assert result.ecg_samples == len(samples)

    frame = pd.read_csv(result.ecg_file, index_col=0)
    assert list(frame.columns) == ['time', 'timestamp', 'ecg']
    assert list(frame['ecg']) == samples
    assert frame['time'].iloc[1] - frame['time'].iloc[0] == pytest.approx(1 / 130)


def test_save_current_time_adds_a_column(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(70, [900])],
               PMD_DATA: [ecg_packet([10])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path,
                            capture_ecg=True, save_current_time=True)

    result = asyncio.run(session.run())

    assert 'current_time' in pd.read_csv(result.rr_file, index_col=0).columns
    assert 'current_time' in pd.read_csv(result.ecg_file, index_col=0).columns


def test_config_snapshot_records_the_settings(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(70, [900])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path,
                            settings={'average_rr': True, 'rr_window': '12'})

    result = asyncio.run(session.run())

    config = pd.read_csv(result.config_file, index_col=0)
    assert config['average_rr'].iloc[0]
    assert str(config['rr_window'].iloc[0]) == '12'


def test_request_stop_ends_the_recording(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(70, [900])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path, duration=None)

    async def run_until_stopped():
        task = asyncio.ensure_future(session.run())
        await asyncio.sleep(0.05)
        session.request_stop()
        return await asyncio.wait_for(task, timeout=5)

    result = asyncio.run(run_until_stopped())

    assert result.ok, result.error
    assert result.rr_samples == 1


def test_request_stop_before_run_skips_the_connection(monkeypatch, tmp_path):
    def factory(_address):
        raise AssertionError('the session must not connect after a stop request')

    monkeypatch.setattr(recording, 'BleakClient', factory)

    session = parsing_session(tmp_path)
    session.request_stop()

    result = asyncio.run(session.run())

    assert result.ok
    assert result.rr_file is None


def test_connection_error_is_reported_and_config_is_saved(monkeypatch, tmp_path):
    session = build_session(monkeypatch, FakeClient(connected=False), tmp_path)

    result = asyncio.run(session.run())

    assert not result.ok
    assert result.error == 'could not connect to the device'
    assert result.rr_file is None
    assert result.ecg_file is None
    assert result.config_file is not None and result.config_file.exists()


def test_discover_devices_marks_polar_sensors(monkeypatch):
    class FakeDevice:
        def __init__(self, name, address):
            self.name = name
            self.address = address

    async def fake_discover(timeout):
        assert timeout == 3.0
        return [FakeDevice('Polar H10', 'AA:BB'), FakeDevice(None, 'CC:DD'), None]

    monkeypatch.setattr(ble.BleakScanner, 'discover', fake_discover)

    devices = asyncio.run(ble.discover_devices(timeout=3.0))

    assert [device.address for device in devices] == ['AA:BB', 'CC:DD']
    assert [device.is_polar for device in devices] == [True, False]
    assert devices[1].name == ble.UNKNOWN_DEVICE_NAME
