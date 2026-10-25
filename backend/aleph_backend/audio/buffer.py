import numpy as np
class AudioBuffer:
    def __init__(self, frames):
        self.frames = frames
        self.pending = np.empty(0, dtype=np.float32)
    def add(self, samples):
        self.pending = np.concatenate((self.pending, samples))
        while len(self.pending) >= self.frames:
            chunk, self.pending = self.pending[:self.frames], self.pending[self.frames:]
            yield chunk
    def flush(self):
        chunk, self.pending = self.pending, np.empty(0, dtype=np.float32)
        return chunk
