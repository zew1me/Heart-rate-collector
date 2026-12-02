from lib.Data import Data


class Data_ecg(Data):
    '''
    Data objects will stores the data received from the device.
    '''

    def __init__(self):
        super().__init__()

        self.timestamp = []
        self.ecg = []
        self.current_time = []
