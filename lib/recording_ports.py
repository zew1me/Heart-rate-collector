"""Interfaces the recording workflow needs from a sensor and an output sink."""

from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from lib.Data_ecg import Data_ecg
from lib.Data_rr import Data_rr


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


class RecordingOutput(Protocol):
    def prepare(self, prefix: Path) -> None: ...

    def write_rr(self, prefix: Path, timestamp: str, data: Data_rr,
                 save_current_time: bool, include_sdnn: bool) -> Path: ...

    def write_ecg(self, prefix: Path, timestamp: str, data: Data_ecg,
                  save_current_time: bool) -> Path: ...

    def write_settings(self, prefix: Path, timestamp: str, settings: dict) -> Path: ...
