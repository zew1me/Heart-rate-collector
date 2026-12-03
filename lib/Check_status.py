import asyncio

from PyQt5.QtCore import QThread, pyqtSignal

from lib.ble import describe_error, read_device_status


class Check_status(QThread):
    '''
    Class responsible for performing check status task.

    The status itself is read by ``lib.ble`` so that the command line interface
    can reuse it; this class only bridges it to the Qt signal/slot world.
    '''

    # Variable that connect this thread with the main thread
    finished_signal = pyqtSignal(int, str, str, str)

    def __init__(self, address):
        '''
        Initialize the class variables

        Parameters:
            address (str): MAC address of the device
        '''

        super().__init__()
        self.address = address


    def run(self):
        '''
        Function that are started when this WorkerThread are startd

        This function perform the check status task
        '''

        try:
            status = asyncio.run(read_device_status(self.address))
        except Exception as error:
            message = describe_error(error)
            print(message)
            self.finished_signal.emit(1, message, '', '')
            return

        model, manufacturer, battery = status.as_lines()

        self.finished_signal.emit(0, model, manufacturer, battery)
