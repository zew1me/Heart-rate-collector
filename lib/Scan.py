import asyncio

from PyQt5.QtCore import QThread, pyqtSignal

from lib.ble import discover_devices

# Match the CLI scan window that detected the H10 in the macOS smoke test.
GUI_SCAN_TIMEOUT_SECONDS = 10.0


class Scan(QThread):
    '''
    Class responsible for performing scan task.

    The scan itself lives in ``lib.ble`` so that the command line interface can
    reuse it; this class only bridges it to the Qt signal/slot world.
    '''

    # Variables that connect this thread with the main thread
    log_signal = pyqtSignal(str, str)
    finished_signal = pyqtSignal()

    def __init__(self, timeout=GUI_SCAN_TIMEOUT_SECONDS):
        '''
        Initialize the class variables

        Parameters:
            timeout (float): seconds to listen for BLE advertisements
        '''

        super().__init__()
        self.timeout = timeout


    def run(self):
        '''
        Function that are started when this WorkerThread are startd

        This function perform the scan task
        '''

        asyncio.run(self.scan())

        self.finished_signal.emit()


    async def scan(self):
        '''
        This function scan for nearby bluetooth devices and print their
        characteristics.

        Note: You can use this function to identify the MAC Address of the device.
        '''

        print('------ Scanning for devices -------')

        for device in await discover_devices(self.timeout):
            print('Device name: ', device.name)
            print('MAC Address: ', device.address)
            print('\n')

            if device.is_polar:
                self.log_signal.emit(device.name, device.address)

        print('\n\n')
