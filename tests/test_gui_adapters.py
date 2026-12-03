"""Smoke tests for the Qt adapters that wrap the Qt-free modules.

The adapters only translate signals, so the tests connect to the signals and
call ``run()`` directly instead of starting a Qt event loop.
"""

import importlib
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

pytest.importorskip('PyQt5.QtCore')

import lib.Check_status as check_status_module
import lib.Data_collector as data_collector_module
import lib.Scan as scan_module
from lib.ble import DeviceStatus, DiscoveredDevice
from lib.recording import RecordingResult


class StubSession:
    """Stand-in for lib.recording.RecordingSession."""

    instances = []

    def __init__(self, address, output, **kwargs):
        self.address = address
        self.output = output
        self.kwargs = kwargs
        self.stopped = False
        StubSession.instances.append(self)

    def request_stop(self):
        self.stopped = True

    async def run(self):
        return RecordingResult(output_prefix=Path('run'), timestamp='2026-01-01T00-00-00.000')


def test_data_collector_forwards_the_recording_result(monkeypatch):
    monkeypatch.setattr(data_collector_module, 'create_recording_session', StubSession)
    worker = data_collector_module.Data_collector('AA:BB', False, False, False, 'run',
                                                  {'representation_type': 0})
    received = []
    worker.finished_signal.connect(received.append)

    worker.run()

    assert len(received) == 1
    assert isinstance(received[0], RecordingResult)


def test_data_collector_only_forwards_plot_points_when_asked(monkeypatch):
    monkeypatch.setattr(data_collector_module, 'create_recording_session', StubSession)

    without_graph = data_collector_module.Data_collector('AA:BB', False, False, False, 'run',
                                                         {'representation_type': 0})
    with_graph = data_collector_module.Data_collector('AA:BB', True, True, False, 'run',
                                                      {'representation_type': 0})

    assert without_graph.session.kwargs['on_point'] is None
    assert with_graph.session.kwargs['on_point'] is not None
    assert with_graph.session.kwargs['capture_ecg'] is True


def test_data_collector_stop_requests_the_session_to_stop(monkeypatch):
    monkeypatch.setattr(data_collector_module, 'create_recording_session', StubSession)
    worker = data_collector_module.Data_collector('AA:BB', False, False, False, 'run',
                                                  {'representation_type': 0})

    worker.stop()

    assert worker.session.stopped


def test_check_status_emits_the_device_lines(monkeypatch):
    async def fake_status(_address):
        return DeviceStatus(model_number='Polar H10', manufacturer='Polar Electro Oy', battery_level=95)

    monkeypatch.setattr(check_status_module, 'read_device_status', fake_status)
    worker = check_status_module.Check_status('AA:BB')
    received = []
    worker.finished_signal.connect(lambda *args: received.append(args))

    worker.run()

    assert received == [(0, 'Model Number: Polar H10', 'Manufacturer Name: Polar Electro Oy', 'Battery Level: 95%')]


def test_check_status_emits_an_error(monkeypatch):
    async def fake_status(_address):
        raise RuntimeError('device not found')

    monkeypatch.setattr(check_status_module, 'read_device_status', fake_status)
    worker = check_status_module.Check_status('AA:BB')
    received = []
    worker.finished_signal.connect(lambda *args: received.append(args))

    worker.run()

    assert received == [(1, 'device not found', '', '')]


def test_scan_uses_ten_seconds_and_emits_only_polar_devices(monkeypatch):
    async def fake_discover(timeout):
        assert timeout == 10.0
        return [DiscoveredDevice('Polar H10', 'AA:BB'), DiscoveredDevice('Headphones', 'CC:DD')]

    monkeypatch.setattr(scan_module, 'discover_devices', fake_discover)
    worker = scan_module.Scan()
    received = []
    finished = []
    worker.log_signal.connect(lambda *args: received.append(args))
    worker.finished_signal.connect(lambda: finished.append(True))

    worker.run()

    assert received == [('Polar H10', 'AA:BB')]
    assert finished == [True]


def test_close_is_blocked_only_while_tapping_is_running(monkeypatch):
    pytest.importorskip('PyQt5.QtWidgets', exc_type=ImportError)
    # Importing pynput would require a display server on headless Linux.
    monkeypatch.setitem(sys.modules, 'lib.Tapping_thread', SimpleNamespace(Tapping_thread=Mock()))
    module = importlib.import_module('lib.Collect_window')
    window = SimpleNamespace(
        display_graph=False, is_processing=True, tapping_flag=True, tapping_is_processing=False,
        app_window=Mock(), stop_button=Mock(), tapping_experiment_thread=Mock(),
    )
    dialog = Mock()
    monkeypatch.setattr(module, 'QMessageBox', dialog)

    result = RecordingResult(output_prefix=Path('run'), timestamp='now', error='connection failed')
    module.Collect_window.collection_finished(window, result)
    event = Mock()
    module.Collect_window.closeEvent(window, event)
    event.accept.assert_called_once()
    event.ignore.assert_not_called()

    module.Collect_window.start_collecting_signal(window)
    window.tapping_experiment_thread.start.assert_called_once()
    event = Mock()
    module.Collect_window.closeEvent(window, event)
    event.ignore.assert_called_once()
    event.accept.assert_not_called()

    module.Collect_window.tapping_thread_finished(window)
    event = Mock()
    module.Collect_window.closeEvent(window, event)
    event.accept.assert_called_once()
