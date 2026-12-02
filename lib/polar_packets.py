"""Decode Polar notifications into the recording workflow's input types."""

from lib.recording_ports import EcgMeasurement, HeartRateMeasurement


def decode_heart_rate(data: bytes | bytearray) -> HeartRateMeasurement | None:
    """Decode heart rate and RR values; ignore missing or truncated RR data."""
    if not data or not (data[0] & 0x10):
        return None

    flags = data[0]
    hr_end = 3 if flags & 0x01 else 2
    rr_start = hr_end + (2 if flags & 0x08 else 0)
    rr_size = len(data) - rr_start
    if rr_size < 2 or rr_size % 2:
        return None

    hr = int.from_bytes(data[1:hr_end], byteorder='little')
    # The BLE Heart Rate Measurement characteristic reports RR in 1/1024 s.
    intervals = tuple(
        int.from_bytes(data[i:i + 2], byteorder='little') * (1000.0 / 1024)
        for i in range(rr_start, len(data), 2)
    )
    return HeartRateMeasurement(hr, intervals)


def decode_ecg(data: bytes | bytearray) -> EcgMeasurement | None:
    """Decode the Polar PMD timestamp and signed 24-bit ECG sample values."""
    if len(data) <= 10 or data[0] != 0x00:
        return None

    timestamp = int.from_bytes(data[1:9], byteorder='little')
    samples = tuple(
        int.from_bytes(data[i:i + 3], byteorder='little', signed=True)
        for i in range(10, len(data), 3)
    )
    return EcgMeasurement(timestamp, samples)
