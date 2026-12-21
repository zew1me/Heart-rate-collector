"""CSV adapter: append-only sample files and a JSON settings snapshot.

Sample files are plain CSV without an index column. The header is written when
the file is opened, and every ``append`` writes, flushes and syncs the new
rows to disk. A process killed during a write may leave an incomplete tail.
"""

import csv
import json
import os
from pathlib import Path


def _same(value):
    return value


def _time_of_day(value):
    return value.isoformat(timespec='microseconds')


class CsvSampleFile:
    '''
    Append-only CSV file for one stream of samples.

    ``columns`` is a list of ``(header, attribute, formatter)``: each row takes
    item ``i`` of the list ``data.<attribute>`` and passes it to ``formatter``.
    '''

    def __init__(self, path, columns):
        self.path = Path(path)
        self._columns = columns
        # 'x' never overwrites an earlier session's file
        self._file = open(self.path, 'x', newline='', encoding='utf-8')
        self._writer = csv.writer(self._file)
        try:
            self._writer.writerow([header for header, _, _ in columns])
            self._sync()
        except BaseException:
            self._file.close()
            raise

    def append(self, data, start):
        lists = [(getattr(data, attribute), formatter) for _, attribute, formatter in self._columns]
        # Only write samples whose every column has been filled in
        stop = min(len(values) for values, _ in lists)
        self._writer.writerows([formatter(values[i]) for values, formatter in lists]
                               for i in range(start, stop))
        self._sync()
        return max(start, stop)

    def close(self):
        self._file.close()

    def _sync(self):
        self._file.flush()
        os.fsync(self._file.fileno())


class CsvRecordingOutput:
    def prepare(self, prefix: Path) -> None:
        prefix.parent.mkdir(parents=True, exist_ok=True)

    def write_settings(self, prefix, timestamp, settings):
        filename = Path(f'{prefix}-config-{timestamp}.json')
        with open(filename, 'x', encoding='utf-8') as file:
            json.dump(settings, file, indent=2, allow_nan=False)
            file.write('\n')
            file.flush()
            os.fsync(file.fileno())
        return filename

    def open_rr(self, prefix, timestamp, save_current_time, include_sdnn):
        columns = [('time', 'time', _same)]
        if save_current_time:
            columns.append(('current_time', 'current_time', _time_of_day))
        columns += [('heart rate', 'hr_values', _same), ('rr interval', 'rr_values', _same)]
        if include_sdnn:
            columns.append(('sdNN', 'std', _same))
        return CsvSampleFile(f'{prefix}-rr-{timestamp}.csv', columns)

    def open_ecg(self, prefix, timestamp, save_current_time):
        columns = [('time', 'time', _same)]
        if save_current_time:
            columns.append(('current_time', 'current_time', _time_of_day))
        columns += [('timestamp', 'timestamp', _same), ('ecg', 'ecg', _same)]
        return CsvSampleFile(f'{prefix}-ecg-{timestamp}.csv', columns)
