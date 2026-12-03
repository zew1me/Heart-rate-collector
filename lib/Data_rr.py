from lib.Data import Data


class Data_rr(Data):
    '''
    Data objects will stores the data received from the device.
    '''

    def __init__(self):
        super().__init__()

        self.hr_values = []
        self.rr_values = []
        self.current_time = []
        self.std = []

        self.state = [0]
        self.current_state = 0
        self.count_state = 0
