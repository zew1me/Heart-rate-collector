import datetime


TIME_UNINITIALIZED = -1


def session_timestamp(moment=None):
    '''
    Timestamp used in the output file names.

    It is sortable, valid on every supported platform (Windows does not accept
    ':' in a file name) and keeps milliseconds, so that two sessions started in
    the same second do not overwrite each other's files.
    '''

    moment = moment or datetime.datetime.now()

    return moment.isoformat(timespec='milliseconds').replace(':', '-')


class Data:
    '''
    Data objects will stores the data received from the device.
    '''

    def __init__(self):
        self.t0 = TIME_UNINITIALIZED
        self.time = []


    def get_time(self):
        return session_timestamp()
