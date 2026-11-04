import datetime as dt

class Timer:
    def __init__(self):
        self._start = 0
        self._elapsed = 0

    def duration(self):
        mins = self._elapsed//60
        secs = self._elapsed%60
        return f"{mins}m {secs}s"

    def start(self):
        self._start = round(dt.datetime.now().timestamp())

    def stop(self):
        self._elapsed = round(dt.datetime.now().timestamp())-self._start

    def seconds(self):
        return self._elapsed
