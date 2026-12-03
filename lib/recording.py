"""Recording use case shared by the GUI and CLI."""

from __future__ import annotations

import asyncio
import datetime
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from lib.Data import session_timestamp
from lib.Data_ecg import Data_ecg
from lib.Data_rr import Data_rr
from lib.heart_signal_processor import clean_rr_intervals
from lib.recording_ports import (
    EcgMeasurement, HeartRateMeasurement, RecordingOutput, SensorSetupStopped, SensorSource,
)

# Sampling rate of Polar H10
SAMPLING_RATE_HZ = 130.0
# How often the streaming loop checks for a stop request or a duration limit
POLL_INTERVAL_SECONDS = 0.25

# Settings used by the GUI settings window; also the defaults for the CLI
DEFAULT_SETTINGS = {
    'representation_type': 0,
    'representation_type_value': 'Heart rate (BPM)',
    'window_limit': 0,
    'window_limit_value': 'All data',
    'rr_window': '5',
    'display_states': False,
    'time_in_state_0': '40',
    'time_in_state_1': '40',
    'display_decision_boundary': False,
    'decision_boundary': '100',
    'average_rr': False,
}


@dataclass
class RecordingResult:
    '''
    Outcome of a recording session.
    '''

    output_prefix: Path
    timestamp: str
    rr_file: Path | None = None
    ecg_file: Path | None = None
    config_file: Path | None = None
    rr_samples: int = 0
    ecg_samples: int = 0
    error: str | None = None

    @property
    def ok(self):
        '''
        Whether the session ended without an error.
        '''
        return self.error is None


class RecordingSession:
    '''
    Class responsible for recording HR/RR (and optionally ECG) data.

    The GUI wraps this use case in a ``QThread`` and the CLI awaits it
    directly. Both provide a sensor and an output adapter.
    '''

    def __init__(self, address, output_prefix, capture_ecg=False, save_current_time=False,
                 settings=None, duration=None, on_started=None, on_point=None, log=print,
                 *, source: SensorSource, output: RecordingOutput):
        '''
        Initialize the recording session

        Parameters:
            address (str): MAC address (or platform identifier) of the device;
            output_prefix (str | Path): prefix of the output files;
            capture_ecg (bool): flag that decides whether ECG will be captured with the RR;
            save_current_time (bool): flag that decides if the current PC time will be saved;
            settings (dict): additional settings for the experiment;
            duration (float): seconds to record for, or None to record until stopped;
            on_started (callable): called once the device starts streaming;
            on_point (callable): called with (x, y, state) for every processed point;
            log (callable): sink for the progress messages;
            source (SensorSource): supplies decoded measurements;
            output (RecordingOutput): persists collected samples and settings.
        '''

        self.address = address
        self.output_prefix = Path(output_prefix)
        self.capture_ecg = capture_ecg
        self.save_current_time = save_current_time

        self.settings = dict(DEFAULT_SETTINGS)
        if settings:
            self.settings.update(settings)

        self.duration = duration
        self.on_started = on_started
        self.on_point = on_point
        self.log = log
        self.source = source
        self.output = output

        self._stop_requested = False
        self._disconnected = False

        # Timestamp shared by every file written for this session
        self.timestamp = session_timestamp()

        # This object stores the RR data recorded
        self.data_rr = Data_rr()
        # This object stores the ECG data recorded
        self.data_ecg = Data_ecg()

    def request_stop(self):
        '''
        This function stop the data collection
        '''

        self._stop_requested = True

    def _on_disconnected(self) -> None:
        self._disconnected = True

    async def run(self):
        '''
        Connect to the device, record the data and save the output files.

        Returns:
            RecordingResult: the files written and the error, if any
        '''

        result = RecordingResult(output_prefix=self.output_prefix, timestamp=self.timestamp)

        try:
            await self._record()
        except SensorSetupStopped:
            pass
        except Exception as error:
            result.error = str(error) or type(error).__name__
            self.log(f'Error: {result.error}')

        try:
            self._save(result)
        except Exception as error:
            message = str(error) or type(error).__name__
            result.error = f'{result.error}; could not save output: {message}' if result.error else message
            self.log(f'Error: {message}')

        return result

    async def _record(self):
        '''
        Open the connection and stream until stopped or the duration elapses
        '''

        if self._stop_requested:
            # A stop request that arrived before the connection was opened (an
            # early Ctrl+C) must not start a recording.
            return

        self.log('------ Connecting to the Polar H10 ------\n\n')

        async with self.source.stream(
            self.address,
            on_heart_rate=self._handle_heart_rate,
            on_ecg=self._handle_ecg if self.capture_ecg else None,
            on_disconnected=self._on_disconnected,
            stop_requested=lambda: self._stop_requested,
            log=self.log,
        ) as status:
            self.log('------ Device is connected ------')
            for line in status.as_lines():
                self.log(line)
            self.log('------ Start to recording data ------')
            if self.on_started is not None:
                self.on_started()

            deadline = time.monotonic() + self.duration if self.duration else None
            try:
                while not self._stop_requested:
                    if self._disconnected:
                        raise RuntimeError('Sensor disconnected during recording')
                    if deadline is not None and time.monotonic() >= deadline:
                        break
                    await asyncio.sleep(POLL_INTERVAL_SECONDS)
            finally:
                self.log('------ Recording stopped  ------\n\n')

    def _handle_heart_rate(self, measurement: HeartRateMeasurement) -> None:
        hr = measurement.bpm
        rr_intervals_ms = measurement.rr_intervals_ms

        received_at = time.time()
        if not self.data_rr.time:
            self.data_rr.t0 = received_at

        base_t = received_at - self.data_rr.t0
        base_cur_t = datetime.datetime.fromtimestamp(received_at)

        average_rr = self.settings.get('average_rr', False)
        points = [float(np.mean(rr_intervals_ms))] if average_rr else rr_intervals_ms
        count = len(rr_intervals_ms)

        for i, rr in enumerate(points):
            # In all-points mode, anchor the newest beat at receipt and estimate
            # earlier beat times with the intervals that follow them.
            seconds_back = 0.0 if average_rr else sum(rr_intervals_ms[i + 1:]) / 1000.0
            t = base_t - seconds_back

            self.data_rr.time.append(t)
            self.data_rr.hr_values.append(hr)
            self.data_rr.rr_values.append(rr)

            ct_str = ''
            if self.save_current_time:
                cur_t = (base_cur_t - datetime.timedelta(seconds=seconds_back)).time()
                self.data_rr.current_time.append(cur_t)
                ct_str = f'   Current_time: {cur_t}'

            self._process_rr_data_point(t, hr)

            label = f'(mean of {count})' if average_rr else f'[{i + 1}/{count}]'
            self.log(f'Time: {t} s,{ct_str}   Heart rate: {hr} bpm,       RR-interval {label}: {rr:.1f} ms')

    def _process_rr_data_point(self, t, hr):
        '''
        Process a single RR data point: compute sdNN, advance the state machine,
        and report the point. Shared by both mean and expand modes.

        Parameters:
            t (float): elapsed time in seconds since t0
            hr (int): heart rate in BPM
        '''

        std = None

        # Calculate the sdNN if necessary
        if self.settings['representation_type'] == 1:
            rr_window = int(self.settings['rr_window'])

            nn_intervals = clean_rr_intervals(self.data_rr.rr_values, verbose=False)

            if len(nn_intervals) < rr_window:
                std = float(np.std(nn_intervals))
            else:
                std = float(np.std(nn_intervals[-rr_window:]))

            self.data_rr.std.append(std)

        # Calculate the state based on time, if necessary
        if self.settings['display_states']:
            target_state = 0 if self.data_rr.current_state == 0 else 1
            max_time = int(self.settings[f'time_in_state_{target_state}'])
            self.data_rr.state.append(target_state if self.data_rr.count_state < max_time else 1 - target_state)

            self.data_rr.count_state += 1

            if self.data_rr.count_state >= max_time:
                self.data_rr.count_state = 0

                self.data_rr.current_state = 1 if target_state == 0 else 0

        if self.on_point is not None:
            value = hr if self.settings['representation_type'] == 0 else std

            if value is not None:
                x = t if not self.save_current_time else len(self.data_rr.time) - 1
                self.on_point(float(x), float(value), self.data_rr.state[-1])

    def _handle_ecg(self, measurement: EcgMeasurement) -> None:
        cur_pc_time = time.time()

        if self.save_current_time:
            cur_t = datetime.datetime.now()

        if not self.data_ecg.time:
            # Sets t0 to current time
            self.data_ecg.t0 = cur_pc_time
            t = 0.0
        else:
            t = cur_pc_time - self.data_ecg.t0

        sampling_interval_ns = 1_000_000_000 / SAMPLING_RATE_HZ
        sampling_interval_s = 1.0 / SAMPLING_RATE_HZ
        sampling_interval_delta = datetime.timedelta(seconds=sampling_interval_s)

        last_sample_index = len(measurement.samples) - 1
        for sample_index, ecg in enumerate(measurement.samples):
            self.data_ecg.time.append(t + (sample_index * sampling_interval_s))
            # The Polar frame timestamp belongs to its last sample. Round only
            # the offset so the full sensor timestamp never passes through a float.
            offset_ns = round((last_sample_index - sample_index) * sampling_interval_ns)
            self.data_ecg.timestamp.append(measurement.timestamp_ns - offset_ns)
            self.data_ecg.ecg.append(ecg)

            if self.save_current_time:
                incremented_cur_t = cur_t + (sample_index * sampling_interval_delta)
                self.data_ecg.current_time.append(incremented_cur_t.time())

    def _save(self, result):
        '''
        Save the recorded data and the settings used for the session

        Parameters:
            result (RecordingResult): object filled with the written files
        '''

        result.rr_samples = len(self.data_rr.time)
        result.ecg_samples = len(self.data_ecg.time)
        self.output.prepare(self.output_prefix)
        errors = []

        def write(label, writer, *args):
            try:
                path = writer(self.output_prefix, self.timestamp, *args)
            except Exception as error:
                errors.append(f'{label}: {str(error) or type(error).__name__}')
                return None
            self.log(f'------ Saved {label} to "{path}" ------')
            return path

        if result.ecg_samples:
            result.ecg_file = write('ECG', self.output.write_ecg, self.data_ecg, self.save_current_time)

        if result.rr_samples:
            result.rr_file = write(
                'RR', self.output.write_rr, self.data_rr, self.save_current_time,
                self.settings['representation_type_value'] == 'sdNN',
            )

        result.config_file = write('settings', self.output.write_settings, self.settings)
        if errors:
            raise OSError('; '.join(errors))
