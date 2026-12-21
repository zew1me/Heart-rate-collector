"""Tests for the Typer command line interface."""

import subprocess
import sys
from pathlib import Path

from typer.testing import CliRunner

from lib import cli
from lib.ble import DeviceStatus, DiscoveredDevice
from lib.recording import DEFAULT_FLUSH_INTERVAL_SECONDS, RecordingResult

runner = CliRunner()

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_scan_lists_devices_and_marks_polar(monkeypatch):
    async def fake_discover(timeout):
        assert timeout == 2.0
        return [DiscoveredDevice('Polar H10', 'AA:BB'), DiscoveredDevice('Headphones', 'CC:DD')]

    monkeypatch.setattr(cli, 'discover_devices', fake_discover)

    result = runner.invoke(cli.app, ['scan', '--timeout', '2'])

    assert result.exit_code == 0
    assert '* Polar H10' in result.output
    assert 'AA:BB' in result.output
    assert 'CC:DD' in result.output


def test_scan_reports_discovery_errors(monkeypatch):
    async def fake_discover(**_kwargs):
        raise RuntimeError('Bluetooth is turned off')

    monkeypatch.setattr(cli, 'discover_devices', fake_discover)

    result = runner.invoke(cli.app, ['scan'])

    assert result.exit_code == 1
    assert 'Error: Bluetooth is turned off' in result.output


def test_scan_without_polar_devices_fails(monkeypatch):
    async def fake_discover(**_kwargs):
        return [DiscoveredDevice('Headphones', 'CC:DD')]

    monkeypatch.setattr(cli, 'discover_devices', fake_discover)

    result = runner.invoke(cli.app, ['scan'])

    assert result.exit_code == 1
    assert 'No Polar sensor found' in result.output


def test_status_prints_device_information(monkeypatch):
    async def fake_status(address):
        assert address == 'AA:BB'
        return DeviceStatus(model_number='Polar H10', manufacturer='Polar Electro Oy', battery_level=95)

    monkeypatch.setattr(cli, 'read_device_status', fake_status)

    result = runner.invoke(cli.app, ['status', 'AA:BB'])

    assert result.exit_code == 0
    assert 'Model Number: Polar H10' in result.output
    assert 'Manufacturer Name: Polar Electro Oy' in result.output
    assert 'Battery Level: 95%' in result.output


def test_status_reports_connection_errors(monkeypatch):
    async def fake_status(_address):
        raise RuntimeError('device not found')

    monkeypatch.setattr(cli, 'read_device_status', fake_status)

    result = runner.invoke(cli.app, ['status', 'AA:BB'])

    assert result.exit_code == 1
    assert 'Error: device not found' in result.output


class StubSession:
    """Stand-in for lib.recording.RecordingSession."""

    instances = []
    outcome = None

    def __init__(self, address, output, **kwargs):
        self.address = address
        self.output = output
        self.kwargs = kwargs
        self.stop_requested = False
        StubSession.instances.append(self)

    def request_stop(self):
        self.stop_requested = True

    async def run(self):
        return StubSession.outcome


def stub_session(monkeypatch, tmp_path, error=None, with_samples=True):
    """Replace the recording session with one that saves a single fake file."""
    outcome = RecordingResult(output_prefix=tmp_path / 'run',
                              timestamp='2026-01-01T00-00-00.000',
                              rr_file=tmp_path / 'run-rr-2026-01-01T00-00-00.000.csv' if with_samples else None,
                              config_file=tmp_path / 'run-config-2026-01-01T00-00-00.000.json',
                              rr_samples=42 if with_samples else 0,
                              error=error)

    StubSession.outcome = outcome
    StubSession.instances = []
    monkeypatch.setattr(cli, 'create_recording_session', StubSession)

    return outcome


def test_record_reports_the_saved_files(monkeypatch, tmp_path):
    outcome = stub_session(monkeypatch, tmp_path)

    result = runner.invoke(cli.app, ['record', 'AA:BB', '--output', str(tmp_path / 'run')])

    assert result.exit_code == 0
    assert f'Saved {outcome.rr_file}' in result.output
    assert f'Saved {outcome.config_file}' in result.output
    assert 'Collected 42 RR samples and 0 ECG samples.' in result.output


def test_record_wires_the_options_to_the_session(monkeypatch, tmp_path):
    stub_session(monkeypatch, tmp_path)

    result = runner.invoke(cli.app, ['record', 'AA:BB', '--output', str(tmp_path / 'run'),
                                     '--ecg', '--save-current-time', '--average-rr'])

    assert result.exit_code == 0
    session = StubSession.instances[-1]
    assert session.address == 'AA:BB'
    assert session.output == tmp_path / 'run'
    assert session.kwargs['capture_ecg'] is True
    assert session.kwargs['save_current_time'] is True
    assert session.kwargs['settings'] == {'average_rr': True}
    assert session.kwargs['duration'] is None


def test_record_passes_the_duration_to_the_session(monkeypatch, tmp_path):
    stub_session(monkeypatch, tmp_path)

    runner.invoke(cli.app, ['record', 'AA:BB', '--duration', '90'])

    assert StubSession.instances[-1].kwargs['duration'] == 90.0


def test_record_passes_the_flush_interval_to_the_session(monkeypatch, tmp_path):
    stub_session(monkeypatch, tmp_path)

    runner.invoke(cli.app, ['record', 'AA:BB'])
    assert StubSession.instances[-1].kwargs['flush_interval'] == DEFAULT_FLUSH_INTERVAL_SECONDS

    runner.invoke(cli.app, ['record', 'AA:BB', '--flush-interval', '10'])
    assert StubSession.instances[-1].kwargs['flush_interval'] == 10.0


def test_record_rejects_invalid_flush_interval(monkeypatch, tmp_path):
    stub_session(monkeypatch, tmp_path)

    for value in ('-1', 'nan', 'inf'):
        result = runner.invoke(cli.app, ['record', 'AA:BB', f'--flush-interval={value}'])
        assert result.exit_code == 2
        assert not StubSession.instances


def test_record_lists_the_settings_snapshot_without_samples(monkeypatch, tmp_path):
    outcome = stub_session(monkeypatch, tmp_path, with_samples=False)

    result = runner.invoke(cli.app, ['record', 'AA:BB', '--output', str(tmp_path / 'run')])

    assert result.exit_code == 0
    assert 'No samples were recorded.' in result.output
    assert f'Saved {outcome.config_file}' in result.output
    assert 'Collected' not in result.output


def test_record_returns_an_error_exit_code(monkeypatch, tmp_path):
    stub_session(monkeypatch, tmp_path, error='connection lost')

    result = runner.invoke(cli.app, ['record', 'AA:BB'])

    assert result.exit_code == 1
    assert 'Error: connection lost' in result.output


def test_record_distinguishes_unsaved_samples_from_no_samples(monkeypatch, tmp_path):
    outcome = stub_session(monkeypatch, tmp_path, error='disk full')
    outcome.rr_file = None

    result = runner.invoke(cli.app, ['record', 'AA:BB'])

    assert result.exit_code == 1
    assert 'Collected 42 RR samples' in result.output
    assert 'No samples were recorded' not in result.output


def test_record_requires_a_device():
    result = runner.invoke(cli.app, ['record'])

    assert result.exit_code != 0


def test_cli_does_not_import_qt():
    """The CLI must stay usable on machines without a working PyQt5 install."""
    code = "import sys, lib.cli; sys.exit('PyQt5 was imported' if 'PyQt5' in sys.modules else 0)"

    completed = subprocess.run([sys.executable, '-c', code], cwd=REPO_ROOT,
                               capture_output=True, text=True, timeout=120)

    assert completed.returncode == 0, completed.stdout + completed.stderr
