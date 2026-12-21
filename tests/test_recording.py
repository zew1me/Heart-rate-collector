"""Tests for the Qt-free recording pipeline."""

import asyncio
from contextlib import asynccontextmanager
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
from lib.polar_packets import decode_heart_rate
from lib.recording import RecordingSession
from lib.recording_ports import DeviceStatus, HeartRateMeasurement
from lib.wiring import create_recording_session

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


class MemorySensor:
    def __init__(self, measurements=()):
        self.measurements = measurements
        self.opened = False
        self.closed = False

    @asynccontextmanager
    async def stream(self, _address, *, on_heart_rate, on_ecg, on_disconnected, stop_requested, log):
        assert on_ecg is None
        assert callable(on_disconnected)
        assert not stop_requested()
        log('Fake sensor connected')
        self.opened = True
        try:
            for measurement in self.measurements:
                on_heart_rate(measurement)
            yield DeviceStatus('H10', 'Polar', 100)
        finally:
            self.closed = True


class MemoryOutput:
    def prepare(self, _prefix):
        pass

    def write_rr(self, prefix, _timestamp, data, _save_current_time, _include_sdnn):
        self.intervals = list(data.rr_values)
        return prefix

    def write_ecg(self, _prefix, _timestamp, _data, _save_current_time):
        pytest.fail('No ECG is expected')

    def write_settings(self, prefix, _timestamp, settings):
        self.settings = dict(settings)
        return prefix


def memory_session(prefix, **kwargs):
    kwargs.setdefault('log', lambda _message: None)
    kwargs.setdefault('source', MemorySensor())
    return RecordingSession(ADDRESS, prefix, output=MemoryOutput(), **kwargs)


def build_session(monkeypatch, client, tmp_path, **kwargs):
    """Create a session wired to a fake client and a fast polling interval."""
    def factory(_address, *, disconnected_callback):
        client.on_disconnect = disconnected_callback
        return client

    monkeypatch.setattr(ble, 'BleakClient', factory)
    monkeypatch.setattr(recording, 'POLL_INTERVAL_SECONDS', 0.01)

    kwargs.setdefault('duration', 0.02)
    kwargs.setdefault('log', lambda _message: None)

    return create_recording_session(ADDRESS, tmp_path / 'session', **kwargs)


@pytest.mark.parametrize(('payload', 'heart_rate'), [
    ('10 48 00 04', 72),
    ('11 2c 01 00 04', 300),
    ('18 48 34 12 00 04', 72),
    ('1b 2c 01 34 12 00 04', 300),
])
def test_parse_rr_respects_optional_fields(payload, heart_rate):
    assert decode_heart_rate(bytes.fromhex(payload)) == HeartRateMeasurement(heart_rate, (1000.0,))


def test_parse_rr_expands_beats_in_order_and_backdates_timestamps(tmp_path, monkeypatch):
    received_at = datetime(2025, 1, 1, 12, 0, 10)
    monkeypatch.setattr(recording, 'time', SimpleNamespace(time=received_at.timestamp))
    session = memory_session(tmp_path, save_current_time=True,
                             settings={'representation_type': 1, 'rr_window': 10})

    session._handle_heart_rate(HeartRateMeasurement(62, (1000.0, 968.75, 937.5)))

    assert session.data_rr.hr_values == [62, 62, 62]
    assert session.data_rr.rr_values == [1000.0, 968.75, 937.5]
    assert session.data_rr.time == pytest.approx([-1.90625, -0.9375, 0.0])
    assert session.data_rr.current_time == [
        (received_at - timedelta(seconds=1.90625)).time(),
        (received_at - timedelta(seconds=0.9375)).time(),
        received_at.time(),
    ]
    assert session.data_rr.std == pytest.approx([0.0, 15.625, 25.515518])


def test_workflow_records_and_writes_through_ports(tmp_path):
    source = MemorySensor((HeartRateMeasurement(61, (1000.0, 968.75)),))
    session = memory_session(tmp_path / 'not-written', source=source, settings={'rr_window': '12'})
    session.on_started = session.request_stop

    result = asyncio.run(session.run())

    assert result.ok
    assert result.rr_samples == 2
    assert session.output.intervals == [1000.0, 968.75]
    assert session.output.settings['rr_window'] == '12'
    assert session.data_rr.current_time == []
    assert source.opened and source.closed
    assert not result.output_prefix.exists()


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
def test_parse_rr_ignores_packets_without_valid_rr_data(payload):
    assert decode_heart_rate(bytes.fromhex(payload)) is None


def test_session_timestamp_is_windows_safe_and_keeps_microseconds():
    moment = datetime(2026, 1, 2, 3, 4, 5, 678901)

    assert session_timestamp(moment) == '2026-01-02T03-04-05.678901'
    assert session_timestamp(datetime(2026, 1, 2, 3, 4, 5, 678902)) != '2026-01-02T03-04-05.678901'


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


# average_rr is a removed setting. A stale copy, for example in a hand-edited
# config.json, must not bring averaging back.
@pytest.mark.parametrize('settings', [{}, {'average_rr': True}], ids=['default', 'stale average_rr'])
def test_every_rr_interval_of_a_packet_is_its_own_sample(monkeypatch, tmp_path, settings):
    packets = {HEART_RATE: [heart_rate_packet(60, [900, 1000])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path, settings=settings)

    result = asyncio.run(session.run())

    # The two intervals are never merged into their mean of 950 ms
    assert result.rr_samples == 2
    assert list(pd.read_csv(result.rr_file, index_col=0)['rr interval']) == pytest.approx([900, 1000], rel=0.01)


@pytest.mark.parametrize(('samples', 'offsets_ns'), [
    ([10], [0]),
    ([10, -20, 30, 40], [23_076_923, 15_384_615, 7_692_308, 0]),
])
def test_record_writes_ecg_csv(monkeypatch, tmp_path, samples, offsets_ns):
    frame_timestamp_ns = 800_000_000_000_000_001
    packets = {PMD_DATA: [ecg_packet(samples, frame_timestamp_ns)], HEART_RATE: [heart_rate_packet(60, [900])]}
    client = FakeClient(packets)
    session = build_session(monkeypatch, client, tmp_path, capture_ecg=True)

    result = asyncio.run(session.run())

    assert result.ok, result.error
    assert client.writes == [(PMD_CONTROL, ble.ECG_WRITE)]
    assert not client.notifications
    assert not client.is_connected
    assert result.ecg_samples == len(samples)

    frame = pd.read_csv(result.ecg_file, index_col=0)
    assert list(frame.columns) == ['time', 'timestamp', 'ecg']
    assert list(frame['ecg']) == samples
    assert list(frame['timestamp']) == [frame_timestamp_ns - offset for offset in offsets_ns]
    assert list(frame['time']) == pytest.approx([index / 130 for index in range(len(samples))])


def test_failed_rr_subscription_releases_ecg_and_saves_captured_samples(monkeypatch, tmp_path):
    class FailingClient(FakeClient):
        async def start_notify(self, uuid, callback):
            if uuid == HEART_RATE:
                raise RuntimeError('RR subscription failed')
            await super().start_notify(uuid, callback)

    client = FailingClient({PMD_DATA: [ecg_packet([10, -20])]})
    session = build_session(monkeypatch, client, tmp_path, capture_ecg=True)

    result = asyncio.run(session.run())

    assert result.error == 'RR subscription failed'
    assert not client.notifications
    assert not client.is_connected
    assert result.ecg_file.exists()
    assert result.ecg_samples == 2
    assert result.rr_file is None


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
                            settings={'display_decision_boundary': True, 'rr_window': '12'})

    result = asyncio.run(session.run())

    config = pd.read_csv(result.config_file, index_col=0)
    assert config['display_decision_boundary'].iloc[0]
    assert str(config['rr_window'].iloc[0]) == '12'
    assert 'average_rr' not in config.columns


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


def test_request_stop_before_run_skips_the_connection(tmp_path):
    source = MemorySensor()
    session = memory_session(tmp_path, source=source)
    session.request_stop()

    result = asyncio.run(session.run())

    assert result.ok
    assert result.rr_file is None
    assert not source.opened


def test_failed_ecg_write_preserves_rr_and_settings(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(70, [900])], PMD_DATA: [ecg_packet([10])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path, capture_ecg=True)

    def fail(*_args, **_kwargs):
        raise OSError('disk full')

    monkeypatch.setattr(session.output, 'write_ecg', fail)

    result = asyncio.run(session.run())

    assert not result.ok
    assert result.error == 'ECG: disk full'
    assert result.rr_samples == result.ecg_samples == 1
    assert result.ecg_file is None
    assert result.rr_file.is_file()
    assert result.config_file.is_file()


def test_stop_during_setup_disconnects_and_saves(monkeypatch, tmp_path):
    async def run():
        read_started = asyncio.Event()
        read_cancelled = asyncio.Event()

        class BlockingClient(FakeClient):
            async def read_gatt_char(self, uuid):
                assert uuid == MODEL_NBR_UUID
                read_started.set()
                try:
                    await asyncio.Future()
                finally:
                    read_cancelled.set()

        client = BlockingClient()
        session = build_session(monkeypatch, client, tmp_path)
        task = asyncio.create_task(session.run())
        await asyncio.wait_for(read_started.wait(), timeout=2)
        session.request_stop()
        result = await asyncio.wait_for(task, timeout=2)

        assert read_cancelled.is_set()
        assert not client.is_connected
        assert result.ok
        assert result.config_file.is_file()
        assert result.rr_file is None

    asyncio.run(run())


@pytest.mark.parametrize('duration', [None, 60])
def test_connection_loss_saves_partial_samples_and_fails(monkeypatch, tmp_path, duration):
    packets = {HEART_RATE: [heart_rate_packet(70, [900])]}
    client = FakeClient(packets)

    def disconnect_after_starting():
        client.is_connected = False
        client.on_disconnect(client)

    session = build_session(monkeypatch, client, tmp_path, duration=duration,
                            on_started=disconnect_after_starting)

    async def run_with_deadline():
        return await asyncio.wait_for(session.run(), timeout=1)

    result = asyncio.run(run_with_deadline())

    assert result.error == 'Sensor disconnected during recording'
    assert result.rr_samples == 1
    assert result.rr_file.is_file()
    assert result.config_file.is_file()


def test_connection_error_is_reported_and_config_is_saved(monkeypatch, tmp_path):
    session = build_session(monkeypatch, FakeClient(connected=False), tmp_path)

    result = asyncio.run(session.run())

    assert not result.ok
    assert result.error == 'could not connect to the device'
    assert result.rr_file is None
    assert result.ecg_file is None
    assert result.config_file is not None and result.config_file.exists()
