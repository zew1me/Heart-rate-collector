"""Interfaces the recording workflow needs from a sensor and an output sink."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True)
class HeartRateMeasurement:
    bpm: int
    rr_intervals_ms: tuple[float, ...]


@dataclass(frozen=True)
class EcgMeasurement:
    timestamp_ns: int
    samples: tuple[int, ...]


@dataclass(frozen=True)
class DeviceStatus:
    model_number: str
    manufacturer: str
    battery_level: int

    def as_lines(self) -> list[str]:
        return [
            f'Model Number: {self.model_number}',
            f'Manufacturer Name: {self.manufacturer}',
            f'Battery Level: {self.battery_level}%',
        ]


class SensorSetupStopped(Exception):
    """A stop was requested before the sensor finished starting."""


class SensorSource(Protocol):
    def stream(
        self,
        address: str,
        *,
        on_heart_rate: Callable[[HeartRateMeasurement], None],
        on_ecg: Callable[[EcgMeasurement], None] | None,
        on_disconnected: Callable[[], None],
        stop_requested: Callable[[], bool],
        log: Callable[[str], None],
    ) -> AbstractAsyncContextManager[DeviceStatus]:
        """Open, subscribe, then yield status; release the connection on exit."""


class SampleSink(Protocol):
    """An open, append-only file for one stream of samples."""

    path: Path

    def append(self, data, start: int) -> int:
        """Durably write the samples of ``data`` from index ``start``.

        Returns the index after the last sample written. The rows must be on
        stable storage when this returns, so a crash keeps them.
        """

    def close(self) -> None: ...


class RecordingOutput(Protocol):
    def prepare(self, prefix: Path) -> None: ...

    def write_settings(self, prefix: Path, timestamp: str, settings: dict) -> Path: ...

    def open_rr(self, prefix: Path, timestamp: str, save_current_time: bool,
                include_sdnn: bool) -> SampleSink: ...

    def open_ecg(self, prefix: Path, timestamp: str, save_current_time: bool) -> SampleSink: ...
