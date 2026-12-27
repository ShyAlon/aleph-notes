class ProcessingPaused(Exception):
    """Yield at a recoverable boundary without treating it as a failed run."""
