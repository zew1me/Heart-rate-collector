"""Tests for the Qt-free recording pipeline."""

import asyncio
import json
import signal
import subprocess
import sys
import textwrap
import time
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
from lib.csv_output import CsvRecordingOutput
from lib.Data import session_timestamp
from lib.Data_ecg import Data_ecg
from lib.Data_rr import Data_rr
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


class MemorySink:
    def __init__(self, path):
        self.path = path
        self.intervals = []
        self.closed = False

    def append(self, data, start):
        assert not self.closed
        self.intervals += data.rr_values[start:]
        return len(data.rr_values)

    def close(self):
        self.closed = True


class MemoryOutput:
    def __init__(self):
        self.rr = None

    def prepare(self, _prefix):
        pass

    def open_rr(self, prefix, _timestamp, _save_current_time, _include_sdnn):
        self.rr = MemorySink(prefix)
        return self.rr

    def open_ecg(self, _prefix, _timestamp, _save_current_time):
        pytest.fail('No ECG is expected')

    def write_settings(self, prefix, _timestamp, settings):
        self.settings = settings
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
    session = memory_session(tmp_path / 'not-written', source=source, settings={'average_rr': True})
    session.on_started = session.request_stop

    result = asyncio.run(session.run())

    assert result.ok
    assert result.rr_samples == 1
    assert session.output.rr.intervals == [984.375]
    assert session.output.rr.closed
    assert session.output.settings['settings']['average_rr'] is True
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
    assert result.config_file == tmp_path / f'session-config-{session.timestamp}.json'
    assert result.ecg_file is None
    assert result.rr_samples == 3

    frame = pd.read_csv(result.rr_file)
    assert list(frame.columns) == ['time', 'heart rate', 'rr interval']
    assert list(frame['heart rate']) == [70, 71, 71]
    assert list(frame['rr interval']) == pytest.approx([900, 850, 860], rel=0.01)


def test_rr_csv_has_no_index_column(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(70, [900])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path)

    result = asyncio.run(session.run())

    header = Path(result.rr_file).read_text().splitlines()[0]

    assert header == 'time,heart rate,rr interval'


def test_expanded_rr_intervals_get_ordered_timestamps(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(60, [1000, 800])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path)

    result = asyncio.run(session.run())

    time_values = list(pd.read_csv(result.rr_file)['time'])

    # The earlier beat of the packet is placed before the latest beat
    assert time_values[0] == pytest.approx(time_values[1] - 0.8, abs=0.01)


def test_average_rr_stores_one_sample_per_packet(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(60, [900, 1000])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path,
                            settings={'average_rr': True})

    result = asyncio.run(session.run())

    assert result.rr_samples == 1
    assert list(pd.read_csv(result.rr_file)['rr interval']) == pytest.approx([950], rel=0.01)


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

    frame = pd.read_csv(result.ecg_file)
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
    assert data_rows(result.rr_file) == []


def test_save_current_time_adds_a_column(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(70, [900])],
               PMD_DATA: [ecg_packet([10])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path,
                            capture_ecg=True, save_current_time=True)

    result = asyncio.run(session.run())

    assert 'current_time' in pd.read_csv(result.rr_file).columns
    assert 'current_time' in pd.read_csv(result.ecg_file).columns


def test_config_snapshot_records_the_settings(monkeypatch, tmp_path):
    packets = {HEART_RATE: [heart_rate_packet(70, [900])]}
    session = build_session(monkeypatch, FakeClient(packets), tmp_path,
                            settings={'average_rr': True, 'rr_window': '12'})

    result = asyncio.run(session.run())

    config = json.loads(result.config_file.read_text())
    assert config['timestamp'] == session.timestamp
    assert config['device'] == ADDRESS
    assert config['flush_interval_seconds'] == recording.DEFAULT_FLUSH_INTERVAL_SECONDS
    assert config['settings']['average_rr'] is True
    assert config['settings']['rr_window'] == '12'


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

    open_ecg = session.output.open_ecg

    def bad_sink(*args):
        sink = open_ecg(*args)
        monkeypatch.setattr(sink, 'append', fail)
        return sink

    monkeypatch.setattr(session.output, 'open_ecg', bad_sink)

    result = asyncio.run(session.run())

    assert not result.ok
    assert result.error == 'ECG: disk full'
    assert result.rr_samples == result.ecg_samples == 1
    assert data_rows(result.ecg_file) == []
    assert len(data_rows(result.rr_file)) == 1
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
        assert data_rows(result.rr_file) == []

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
    assert data_rows(result.rr_file) == []
    assert result.ecg_file is None
    assert result.config_file is not None and result.config_file.exists()


async def wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        assert time.monotonic() < deadline, 'timed out'
        await asyncio.sleep(0.005)


def data_rows(path):
    return path.read_text().splitlines()[1:] if path.exists() else []


def test_samples_are_written_while_recording(monkeypatch, tmp_path):
    client = FakeClient({HEART_RATE: [heart_rate_packet(70, [900])], PMD_DATA: [ecg_packet([11])]})
    session = build_session(monkeypatch, client, tmp_path, capture_ecg=True, duration=None, flush_interval=0.02)
    rr_file = tmp_path / f'session-rr-{session.timestamp}.csv'
    ecg_file = tmp_path / f'session-ecg-{session.timestamp}.csv'

    async def run():
        task = asyncio.create_task(session.run())
        await wait_for(lambda: len(data_rows(rr_file)) == len(data_rows(ecg_file)) == 1)
        assert not task.done()

        client.notifications[HEART_RATE](HEART_RATE, heart_rate_packet(72, [850, 860]))
        client.notifications[PMD_DATA](PMD_DATA, ecg_packet([12, 13]))
        await wait_for(lambda: len(data_rows(rr_file)) == len(data_rows(ecg_file)) == 3)
        assert not task.done()

        session.request_stop()
        return await asyncio.wait_for(task, timeout=2)

    result = asyncio.run(run())

    assert result.ok, result.error
    assert result.rr_file == rr_file
    assert list(pd.read_csv(rr_file)['heart rate']) == [70, 72, 72]
    assert list(pd.read_csv(ecg_file)['ecg']) == [11, 12, 13]


def test_samples_wait_for_the_flush_interval(monkeypatch, tmp_path):
    client = FakeClient({HEART_RATE: [heart_rate_packet(70, [900])]})
    session = build_session(monkeypatch, client, tmp_path, duration=None, flush_interval=60)
    rr_file = tmp_path / f'session-rr-{session.timestamp}.csv'

    async def run():
        task = asyncio.create_task(session.run())
        await wait_for(lambda: HEART_RATE in client.notifications)
        assert rr_file.read_text() == 'time,heart rate,rr interval\n'
        assert (tmp_path / f'session-config-{session.timestamp}.json').is_file()
        await asyncio.sleep(0.05)
        assert data_rows(rr_file) == []
        session.request_stop()
        return await asyncio.wait_for(task, timeout=2)

    result = asyncio.run(run())

    # The final flush on stop writes what the interval had not yet written
    assert result.ok, result.error
    assert len(data_rows(rr_file)) == 1


def test_cancelled_recording_still_writes_pending_samples(monkeypatch, tmp_path):
    client = FakeClient({HEART_RATE: [heart_rate_packet(70, [900, 910])]})
    session = build_session(monkeypatch, client, tmp_path, duration=None, flush_interval=60)
    rr_file = tmp_path / f'session-rr-{session.timestamp}.csv'

    async def run():
        task = asyncio.create_task(session.run())
        await wait_for(lambda: len(session.data_rr.time) == 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(run())

    assert len(data_rows(rr_file)) == 2


def test_write_failure_during_recording_stops_it(monkeypatch, tmp_path):
    client = FakeClient({HEART_RATE: [heart_rate_packet(70, [900])]})
    session = build_session(monkeypatch, client, tmp_path, duration=None, flush_interval=0)

    def fail(*_args, **_kwargs):
        raise OSError('disk full')

    open_rr = session.output.open_rr

    def bad_sink(*args):
        sink = open_rr(*args)
        monkeypatch.setattr(sink, 'append', fail)
        return sink

    monkeypatch.setattr(session.output, 'open_rr', bad_sink)

    async def run():
        return await asyncio.wait_for(session.run(), timeout=2)

    result = asyncio.run(run())

    assert result.error == 'RR: disk full'
    assert data_rows(result.rr_file) == []
    assert result.config_file.is_file()
    assert not client.is_connected


def test_unwritable_output_fails_before_connecting(tmp_path):
    source = MemorySensor()
    session = memory_session(tmp_path, source=source)

    def fail(*_args, **_kwargs):
        raise OSError('read-only file system')

    session.output.write_settings = fail

    result = asyncio.run(session.run())

    assert result.error == 'read-only file system'
    assert not source.opened


def test_csv_appends_match_a_single_write(tmp_path):
    def rr_data(count):
        data = Data_rr()
        for i in range(count):
            data.time.append(i * 0.5 - 0.25)
            data.current_time.append(datetime(2026, 1, 1, 12, 0, i).time())
            data.hr_values.append(60 + i)
            data.rr_values.append(1000.0 - i * 0.9765625)
            data.std.append(float(i))
        return data

    output = CsvRecordingOutput()
    data = rr_data(3)

    chunked = output.open_rr(tmp_path / 'chunked', 'ts', True, True)
    assert chunked.append(data, 0) == 3
    data.time.append(9.0)  # A sample whose other columns are not filled in yet
    assert chunked.append(data, 3) == 3
    data.time.pop()
    more = rr_data(5)
    assert chunked.append(more, 3) == 5
    chunked.close()

    single = output.open_rr(tmp_path / 'single', 'ts', True, True)
    single.append(more, 0)
    single.close()

    expected = (
        'time,current_time,heart rate,rr interval,sdNN\r\n'
        '-0.25,12:00:00.000000,60,1000.0,0.0\r\n'
        '0.25,12:00:01.000000,61,999.0234375,1.0\r\n'
        '0.75,12:00:02.000000,62,998.046875,2.0\r\n'
        '1.25,12:00:03.000000,63,997.0703125,3.0\r\n'
        '1.75,12:00:04.000000,64,996.09375,4.0\r\n'
    )
    assert chunked.path.read_bytes().decode() == expected
    assert single.path.read_bytes() == chunked.path.read_bytes()


def test_csv_ecg_columns(tmp_path):
    data = Data_ecg()
    data.time += [0.0, 1 / 130]
    data.timestamp += [800_000_000_000_000_001, 800_000_000_007_692_309]
    data.ecg += [10, -20]

    sink = CsvRecordingOutput().open_ecg(tmp_path / 'run', 'ts', False)
    sink.append(data, 0)
    sink.close()

    assert sink.path == tmp_path / 'run-ecg-ts.csv'
    assert sink.path.read_text().splitlines() == [
        'time,timestamp,ecg',
        '0.0,800000000000000001,10',
        f'{1 / 130!r},800000000007692309,-20',
    ]


def test_csv_files_never_overwrite_an_earlier_session(tmp_path):
    output = CsvRecordingOutput()
    output.open_rr(tmp_path / 'run', 'ts', False, False).close()

    with pytest.raises(FileExistsError):
        output.open_rr(tmp_path / 'run', 'ts', False, False)


KILLED_RECORDER = textwrap.dedent('''
    import asyncio
    import sys
    from contextlib import asynccontextmanager

    from lib import recording
    from lib.csv_output import CsvRecordingOutput
    from lib.recording_ports import DeviceStatus, HeartRateMeasurement

    recording.POLL_INTERVAL_SECONDS = 0.005

    class EndlessSensor:
        @asynccontextmanager
        async def stream(self, _address, *, on_heart_rate, **_callbacks):
            async def feed():
                for _ in range(25):
                    on_heart_rate(HeartRateMeasurement(60, (1000.0, 990.0)))
                    await asyncio.sleep(0.001)

            task = asyncio.create_task(feed())
            try:
                yield DeviceStatus('H10', 'Polar', 100)
            finally:
                task.cancel()

    session = recording.RecordingSession(
        'AA', sys.argv[1], flush_interval=0, log=lambda _message: None,
        source=EndlessSensor(), output=CsvRecordingOutput())
    asyncio.run(session.run())
''')


@pytest.mark.skipif(not hasattr(signal, 'SIGKILL'), reason='needs SIGKILL')
def test_killed_recording_leaves_a_valid_csv(tmp_path):
    root = Path(__file__).resolve().parent.parent
    process = subprocess.Popen([sys.executable, '-c', KILLED_RECORDER, str(tmp_path / 'run')], cwd=root)
    try:
        deadline = time.monotonic() + 10
        while True:
            files = list(tmp_path.glob('run-rr-*.csv'))
            if files and files[0].read_bytes().count(b'\n') == 51:
                break
            assert process.poll() is None, 'recorder exited early'
            assert time.monotonic() < deadline, 'no samples were written'
            time.sleep(0.01)
    finally:
        process.kill()
        process.wait(timeout=5)

    assert process.returncode == -signal.SIGKILL
    assert list(tmp_path.glob('run-config-*.json'))
    lines = files[0].read_text().splitlines()
    assert lines[0] == 'time,heart rate,rr interval'
    assert len(lines) == 51
    assert all(len(line.split(',')) == 3 for line in lines)
    frame = pd.read_csv(files[0])
    assert not frame.isna().any().any()
    assert set(frame['rr interval']) == {1000.0, 990.0}
