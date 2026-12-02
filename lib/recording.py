"""Qt-free heart rate and ECG recording pipeline.

Both the GUI (through :class:`lib.Data_collector.Data_collector`) and the
command line interface (``python -m lib.cli``) drive a
:class:`RecordingSession`, so the BLE packet handling and the CSV output live
in exactly one place.
"""

from __future__ import annotations

import asyncio
import datetime
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
from bleak import BleakClient

from lib.ble import (
    ECG_WRITE,
    HEART_RATE,
    PMD_CONTROL,
    PMD_DATA,
    describe_error,
    read_status_from_client,
)
from lib.Data import session_timestamp
from lib.Data_ecg import Data_ecg
from lib.Data_rr import Data_rr
from lib.heart_signal_processor import clean_rr_intervals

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

    The session is independent of Qt: the GUI wraps it in a ``QThread`` and
    the CLI awaits it directly. Data collected before an error or a stop
    request is always saved.
    '''

    def __init__(self, address, output_prefix, capture_ecg=False, save_current_time=False,
                 settings=None, duration=None, on_started=None, on_point=None, log=print):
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
            log (callable): sink for the progress messages.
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

        self._stop_requested = False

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

    async def run(self):
        '''
        Connect to the device, record the data and save the output files.

        Returns:
            RecordingResult: the files written and the error, if any
        '''

        result = RecordingResult(output_prefix=self.output_prefix, timestamp=self.timestamp)

        try:
            await self._record()
        except Exception as error:
            result.error = describe_error(error)
            self.log(f'Error: {result.error}')

        try:
            self._save(result)
        except Exception as error:
            result.error = result.error or describe_error(error)
            self.log(f'Error: {result.error}')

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

        async with BleakClient(self.address) as client:
            status = await read_status_from_client(client)

            self.log('------ Device is connected ------')
            for line in status.as_lines():
                self.log(line)

            await self._stream(client)

    async def _stream(self, client):
        '''
        Subscribe to the device notifications and wait for a stop condition

        Parameters:
            client (BleakClient): Client connected to the device
        '''

        streaming = False

        try:
            if self.capture_ecg:
                await client.read_gatt_char(PMD_CONTROL)
                await client.write_gatt_char(PMD_CONTROL, ECG_WRITE)
                # Start receiving ecg data
                await client.start_notify(PMD_DATA, self._handle_ecg)

            # Start receiving data
            await client.start_notify(HEART_RATE, self._handle_heart_rate)

            streaming = True

            self.log('------ Start to recording data ------')
            if self.on_started is not None:
                self.on_started()

            deadline = time.monotonic() + self.duration if self.duration else None

            while not self._stop_requested:
                if deadline is not None and time.monotonic() >= deadline:
                    break
                await asyncio.sleep(POLL_INTERVAL_SECONDS)
        finally:
            if streaming:
                self.log('------ Recording stopped  ------\n\n')
                await self._stop_notifications(client)

    async def _stop_notifications(self, client):
        '''
        Stop receiving data from the device

        Parameters:
            client (BleakClient): Client connected to the device
        '''

        try:
            await client.stop_notify(HEART_RATE)

            if self.capture_ecg:
                await client.stop_notify(PMD_DATA)
        except Exception as error:
            # The sensor may already be out of range, which is not an error
            # reported to the user: the collected data is still saved.
            self.log(f'Warning: could not stop the notifications: {describe_error(error)}')

    def _handle_heart_rate(self, _sender, data):
        '''
        Store heart rate (bpm) and RR intervals (milliseconds) from a BLE
        Heart Rate Measurement notification. Ignore packets without complete
        RR data.

        Parameters:
            data (bytearray): Heart rate measurement received from the device
                Byte 0 - Flags:
                    Bit 0 - Heart rate value format: 0 -> UINT8 bpm, 1 -> UINT16 bpm
                    Bit 1..2 - Sensor contact status
                    Bit 3 - Energy expended status
                    Bit 4 - RR-interval: 0 -> No values are present, 1 -> One or more
                    values are present
                    Bit 5, 6 and 7 - Unused
        '''

        if not data or not (data[0] & 0x10):
            return

        flags = data[0]
        hr_end = 3 if flags & 0x01 else 2
        rr_start = hr_end + (2 if flags & 0x08 else 0)
        rr_size = len(data) - rr_start

        if rr_size < 2 or rr_size % 2:
            return

        hr = int.from_bytes(data[1:hr_end], byteorder='little')
        # BLE encodes each UINT16 RR interval in units of 1/1024 second.
        rr_intervals_ms = [
            int.from_bytes(data[i:i + 2], byteorder='little') * (1000.0 / 1024)
            for i in range(rr_start, len(data), 2)
        ]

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

    def _handle_ecg(self, _sender, data):
        '''
        Parse the data receive from the device into numeric values and stores it in
        a Data object.

        Parameters:
            data (bytearray): ECG measurement received from the device
        '''

        if data[0] != 0x00:
            return

        cur_pc_time = time.time()

        if self.save_current_time:
            cur_t = datetime.datetime.now()

        if not self.data_ecg.time:
            # Sets t0 to current time
            self.data_ecg.t0 = cur_pc_time
            t = 0.0
        else:
            t = cur_pc_time - self.data_ecg.t0

        base_timestamp_ns = self._convert_to_unsigned_long(data, 1, 8)
        step = 3
        samples = data[10:]
        offset = 0
        sample_index = 0

        sampling_interval_ns = 1_000_000_000 / SAMPLING_RATE_HZ
        sampling_interval_s = 1.0 / SAMPLING_RATE_HZ
        sampling_interval_delta = datetime.timedelta(seconds=sampling_interval_s)

        while offset < len(samples):
            ecg = self._convert_array_to_signed_int(samples, offset, step)
            offset += step

            self.data_ecg.time.append(t + (sample_index * sampling_interval_s))
            self.data_ecg.timestamp.append(base_timestamp_ns + (sample_index * sampling_interval_ns))
            self.data_ecg.ecg.append(ecg)

            if self.save_current_time:
                incremented_cur_t = cur_t + (sample_index * sampling_interval_delta)
                self.data_ecg.current_time.append(incremented_cur_t.time())

            sample_index += 1

    def _convert_array_to_signed_int(self, data, offset, length):
        '''
        This function convert a bytearray in a signed int
        '''

        return int.from_bytes(
            bytearray(data[offset:offset + length]), byteorder='little', signed=True,
        )

    def _convert_to_unsigned_long(self, data, offset, length):
        '''
        This function convert to a unsigned long
        '''

        return int.from_bytes(
            bytearray(data[offset:offset + length]), byteorder='little', signed=False,
        )

    def _save(self, result):
        '''
        Save the recorded data and the settings used for the session

        Parameters:
            result (RecordingResult): object filled with the written files
        '''

        self.output_prefix.parent.mkdir(parents=True, exist_ok=True)

        result.rr_samples = len(self.data_rr.time)
        result.ecg_samples = len(self.data_ecg.time)

        if self.data_ecg.time:
            # Saving the Raw data (time, timestamp, ecg)
            result.ecg_file = Path(self.data_ecg.save_raw_data(
                f'{self.output_prefix}-ecg', self.save_current_time, timestamp=self.timestamp))
            self.log(f'------ Save raw data in "{result.ecg_file}" ------\n\n')

        if self.data_rr.time:
            # Saving the Raw data (time, hr, rr)
            result.rr_file = Path(self.data_rr.save_raw_data(
                f'{self.output_prefix}-rr', self.save_current_time,
                self.settings['representation_type_value'], timestamp=self.timestamp))
            self.log(f'------ Save raw data in "{result.rr_file}" ------\n\n')

        result.config_file = save_config(self.settings, self.output_prefix.parent, self.timestamp)
        self.log(f'------ Save config in "{result.config_file}" ------\n\n')


def save_config(settings, directory, timestamp):
    '''
    Save the settings used for a session as a CSV file

    Parameters:
        settings (dict): settings of the session;
        directory (Path): directory of the output files;
        timestamp (str): timestamp shared by the session files.
    '''

    filename = Path(directory) / f'config-{timestamp}.csv'

    pd.DataFrame([settings]).to_csv(filename, sep=',', header=True)

    return filename
