import datetime


TIME_UNINITIALIZED = -1


def session_timestamp(moment=None):
    '''
    Timestamp used in the output file names.

    It is sortable and valid on every supported platform (Windows does not
    accept ':' in a file name). Microseconds keep two sessions started in the
    same second apart in practice; they are not a uniqueness guarantee, so a
    caller that needs one must add its own suffix.
    '''

    moment = moment or datetime.datetime.now()

    return moment.isoformat(timespec='microseconds').replace(':', '-')


class Data:
    '''
    Data objects will stores the data received from the device.
    '''

    def __init__(self):
        self.t0 = TIME_UNINITIALIZED
        self.time = []


    def get_time(self):
        return session_timestamp()
