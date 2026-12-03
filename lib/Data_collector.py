import asyncio

from PyQt5.QtCore import QThread, pyqtSignal

from lib.wiring import create_recording_session


class Data_collector(QThread):
    '''
    Class responsible for performing data collection.

    The recording itself lives in ``lib.recording`` so that the command line
    interface can run exactly the same pipeline; this class only bridges it to
    the Qt signal/slot world.
    '''

    # Variables that connect this thread with the main thread
    start_collecting = pyqtSignal()
    plot_signal = pyqtSignal(float, float, int)
    stop_signal = pyqtSignal()
    finished_signal = pyqtSignal(object)


    def __init__(self, address, display_graph, capture_ecg, save_current_time, output_filename, setting_values):
        '''
        Initialize the class variables

        Parameters:
            address (str): MAC address of the device;
            display_graph (boolean): flag that decides whether a graph with HR will be displayed or not;
            capture_ecg (boolean): flag that decides whether ECG will be captured with the RR;
            save_current_time (boolean): flag that decides if the current PC time will be saved;
            output_filename (string): filename of the ouput file;
            setting_values (dict): aditional settings for the experiment.
        '''

        super().__init__()

        self.session = create_recording_session(address,
                                        output_filename,
                                        capture_ecg=capture_ecg,
                                        save_current_time=save_current_time,
                                        settings=setting_values,
                                        on_started=self.start_collecting.emit,
                                        on_point=self.plot_signal.emit if display_graph else None,
        )


    def run(self):
        '''
        Function that are started when this WorkerThread are startd

        This function perform the data collection
        '''

        result = asyncio.run(self.session.run())

        # Send the outcome to the main thread
        self.finished_signal.emit(result)


    def stop(self):
        '''
        This function stop the data collection
        '''

        # This method will be connected to the stop_signal
        self.session.request_stop()
