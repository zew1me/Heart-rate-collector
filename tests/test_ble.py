"""Tests for the Qt-free BLE helpers."""

import asyncio

import pytest

from lib import ble
from lib.ble import (
    BATTERY_LEVEL_UUID,
    MANUFACTURER_NAME_UUID,
    MODEL_NBR_UUID,
)


class FakeClient:
    """Minimal stand-in for bleak.BleakClient."""

    def __init__(self, connected=True, values=None):
        self.is_connected = connected
        self.values = values if values is not None else {
            MODEL_NBR_UUID: b'Polar H10',
            MANUFACTURER_NAME_UUID: b'Polar Electro Oy\x00',
            BATTERY_LEVEL_UUID: b'\x5f',
        }
        self.closed = False

    async def __aenter__(self):
        if not self.is_connected:
            raise RuntimeError('could not connect to the device')
        return self

    async def __aexit__(self, *_exc_info):
        self.closed = True
        return False

    async def read_gatt_char(self, uuid):
        return self.values[uuid]

    async def disconnect(self):
        self.is_connected = False


def test_read_status_from_client_decodes_the_characteristics():
    status = asyncio.run(ble.read_status_from_client(FakeClient()))

    assert status == ble.DeviceStatus(model_number='Polar H10',
                                      manufacturer='Polar Electro Oy',
                                      battery_level=95)
    assert status.as_lines() == [
        'Model Number: Polar H10',
        'Manufacturer Name: Polar Electro Oy',
        'Battery Level: 95%',
    ]


def test_read_status_from_client_requires_a_connection():
    with pytest.raises(ble.BleOperationError):
        asyncio.run(ble.read_status_from_client(FakeClient(connected=False)))


def test_read_device_status_opens_and_closes_the_client(monkeypatch):
    client = FakeClient()
    addresses = []

    def factory(address):
        addresses.append(address)
        return client

    monkeypatch.setattr(ble, 'BleakClient', factory)

    status = asyncio.run(ble.read_device_status('AA:BB'))

    assert addresses == ['AA:BB']
    assert client.closed
    assert status.model_number == 'Polar H10'


def test_discover_devices_marks_polar_sensors(monkeypatch):
    class FakeDevice:
        def __init__(self, name, address):
            self.name = name
            self.address = address

    async def fake_discover(timeout):
        assert timeout == 3.0
        return [FakeDevice('Polar H10', 'AA:BB'), FakeDevice(None, 'CC:DD'), None]

    monkeypatch.setattr(ble.BleakScanner, 'discover', fake_discover)

    devices = asyncio.run(ble.discover_devices(timeout=3.0))

    assert [device.address for device in devices] == ['AA:BB', 'CC:DD']
    assert [device.is_polar for device in devices] == [True, False]
    assert devices[1].name == ble.UNKNOWN_DEVICE_NAME
