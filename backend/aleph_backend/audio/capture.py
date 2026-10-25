class Capture:
    def __init__(self, device, callback, error_callback):
        import sounddevice as sd
        self.stream = sd.InputStream(device=device, samplerate=16000, channels=1, dtype='float32',
            blocksize=1600, callback=lambda data, frames, time, status: self._receive(data, status, callback, error_callback))
    @staticmethod
    def _receive(data, status, callback, error_callback):
        if status: error_callback(str(status))
        callback(data[:, 0].copy())
    def start(self): self.stream.start()
    def stop(self):
        try: self.stream.stop()
        finally: self.stream.close()
