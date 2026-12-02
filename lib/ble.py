"""Bluetooth LE helpers for Polar H10 sensors.

This module intentionally avoids Qt imports so that the graphical interface
and the command line interface can share the same Bluetooth code.
"""

from __future__ import annotations

from dataclasses import dataclass

from bleak import BleakClient, BleakScanner

# UUID for model number
MODEL_NBR_UUID = '00002a24-0000-1000-8000-00805f9b34fb'
# UUID for manufacturer name
MANUFACTURER_NAME_UUID = '00002a29-0000-1000-8000-00805f9b34fb'
# UUID for battery level
BATTERY_LEVEL_UUID = '00002a19-0000-1000-8000-00805f9b34fb'
# UUID for Heart Rate Measurement
HEART_RATE = '00002a37-0000-1000-8000-00805f9b34fb'
# UUID for connection establishment with device
PMD_SERVICE = 'FB005C80-02E7-1CAD-8ACD2D8DF0C8'
# UUID for request stream settings
PMD_CONTROL = 'FB005C81-02E7-F387-1CAD-8ACD2D8DF0C8'
# UUID for request start stream
PMD_DATA = 'FB005C82-02E7-F387-1CAD-8ACD2D8DF0C8'
# UUID for request ECG stream
ECG_WRITE = bytes([0x02, 0x00, 0x00, 0x01, 0x82, 0x00, 0x01, 0x01, 0x0E, 0x00])

# Part of the advertised name of a Polar sensor, compared case-insensitively
POLAR_NAME_HINT = 'polar'
# Name used for devices that do not advertise one
UNKNOWN_DEVICE_NAME = 'Unknown/No Name'
# Default time spent listening for BLE advertisements
SCAN_TIMEOUT_SECONDS = 5.0


class BleOperationError(RuntimeError):
    '''
    Raised when a BLE operation cannot be completed.
    '''


@dataclass(frozen=True)
class DiscoveredDevice:
    '''
    A device found during a BLE scan.
    '''

    name: str
    address: str

    @property
    def is_polar(self):
        '''
        Whether the advertised name identifies a Polar sensor.
        '''
        return POLAR_NAME_HINT in self.name.lower()


@dataclass(frozen=True)
class DeviceStatus:
    '''
    Status information read from a connected sensor.
    '''

    model_number: str
    manufacturer: str
    battery_level: int

    def as_lines(self):
        '''
        Format the status as the lines shown by the GUI and the CLI.
        '''
        return [
            f'Model Number: {self.model_number}',
            f'Manufacturer Name: {self.manufacturer}',
            f'Battery Level: {self.battery_level}%',
        ]


def describe_error(error):
    '''
    Return a non-empty, human readable description of an exception.
    '''
    return str(error) or error.__class__.__name__


def decode_char(value):
    '''
    Decode a GATT characteristic value into a string.
    '''
    return bytes(value).decode('utf-8', errors='replace').strip('\x00 ')


async def discover_devices(timeout=SCAN_TIMEOUT_SECONDS):
    '''
    Scan for nearby BLE devices.

    Parameters:
        timeout (float): seconds to listen for advertisements

    Returns:
        list[DiscoveredDevice]: the devices that answered the scan
    '''
    devices = await BleakScanner.discover(timeout=timeout)

    return [
        DiscoveredDevice(name=device.name or UNKNOWN_DEVICE_NAME, address=device.address)
        for device in devices
        if device is not None
    ]


async def read_status_from_client(client):
    '''
    Read model, manufacturer and battery level from a connected client.

    Parameters:
        client (BleakClient): client connected to the device
    '''
    if not client.is_connected:
        raise BleOperationError('Unable to connect to the device')

    model_number = await client.read_gatt_char(MODEL_NBR_UUID)
    manufacturer_name = await client.read_gatt_char(MANUFACTURER_NAME_UUID)
    battery_level = await client.read_gatt_char(BATTERY_LEVEL_UUID)

    return DeviceStatus(
        model_number=decode_char(model_number),
        manufacturer=decode_char(manufacturer_name),
        battery_level=int(battery_level[0]),
    )


async def read_device_status(address):
    '''
    Connect to a device and read its status.

    Parameters:
        address (str): identifier of the device as reported by the scan
    '''
    async with BleakClient(address) as client:
        return await read_status_from_client(client)
