"""Content-free processing spans, correlation, and live resource heartbeats."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import logging
import os
from threading import Event, Thread
from time import monotonic
from uuid import uuid4
import psutil

logger = logging.getLogger(__name__)
_context = ContextVar('processing_audit', default={})
SESSION_ID = uuid4().hex[:12]


def emit(event, **fields):
    logger.info(event, extra={'context': {**_context.get(), 'session_id': SESSION_ID, **fields}})


def resources():
    """Backend CPU is cumulative seconds; Ollama is a separate process."""
    try:
        process = psutil.Process(os.getpid())
        cpu = process.cpu_times()
        memory = psutil.virtual_memory()
        swap = psutil.swap_memory()
        return dict(backend_rss_bytes=process.memory_info().rss,
                    backend_cpu_seconds=round(cpu.user+cpu.system, 3),
                    system_available_bytes=memory.available, system_memory_percent=memory.percent,
                    system_cpu_percent=psutil.cpu_percent(), swap_used_bytes=swap.used)
    except (psutil.Error, OSError):
        return {'resource_sample_unavailable': True}


@contextmanager
def span(operation, heartbeat_seconds=10, **fields):
    parent = _context.get()
    context = {**parent, **fields, 'operation': operation, 'span_id': uuid4().hex[:12]}
    if parent.get('span_id'): context['parent_span_id'] = parent['span_id']
    token = _context.set(context)
    started = monotonic()
    stopped = Event()
    def heartbeat():
        while not stopped.wait(heartbeat_seconds):
            logger.info('audit.heartbeat', extra={'context': {
                **context, 'session_id': SESSION_ID,
                'elapsed_seconds': round(monotonic()-started, 3), **resources()}})
    thread = Thread(target=heartbeat, daemon=True, name='aleph-audit')
    emit('audit.started', **resources())
    thread.start()
    outcome = 'completed'
    try:
        yield
    except BaseException as exc:
        outcome = 'failed'
        emit('audit.error', error_type=type(exc).__name__)
        raise
    finally:
        stopped.set()
        thread.join()
        elapsed = monotonic()-started
        audio = fields.get('audio_seconds')
        emit('audit.finished', outcome=outcome, duration_seconds=round(elapsed, 6),
             **({'real_time_factor': round(elapsed/audio, 4)} if audio else {}), **resources())
        _context.reset(token)


def audited(operation, fields=None):
    """Time synchronous work, including lazy model output consumed by the function."""
    def decorate(function):
        @wraps(function)
        def wrapped(*args, **kwargs):
            with span(operation, **(fields(*args, **kwargs) if fields else {})):
                return function(*args, **kwargs)
        return wrapped
    return decorate
