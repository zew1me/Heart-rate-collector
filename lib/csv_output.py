"""CSV adapter, preserving the original columns, index and file naming."""

from pathlib import Path

import pandas as pd


class CsvRecordingOutput:
    def prepare(self, prefix: Path) -> None:
        prefix.parent.mkdir(parents=True, exist_ok=True)

    def write_rr(self, prefix, timestamp, data, save_current_time, include_sdnn):
        filename = Path(f'{prefix}-rr-{timestamp}.csv')
        columns = {'time': data.time}
        if save_current_time:
            columns['current_time'] = data.current_time
        columns.update({'heart rate': data.hr_values, 'rr interval': data.rr_values})
        if include_sdnn:
            columns['sdNN'] = data.std
        # Keep the legacy transpose: it preserves numeric formatting and pads
        # uneven columns with missing values if collection stopped mid-update.
        frame = pd.DataFrame(list(columns.values())).T
        frame.columns = list(columns)
        frame.to_csv(filename)
        return filename

    def write_ecg(self, prefix, timestamp, data, save_current_time):
        filename = Path(f'{prefix}-ecg-{timestamp}.csv')
        columns = {'time': data.time}
        if save_current_time:
            columns['current_time'] = data.current_time
        columns.update({'timestamp': data.timestamp, 'ecg': data.ecg})
        pd.DataFrame(columns).to_csv(filename)
        return filename

    def write_settings(self, prefix, timestamp, settings):
        filename = prefix.parent / f'config-{timestamp}.csv'
        pd.DataFrame([settings]).to_csv(filename)
        return filename
