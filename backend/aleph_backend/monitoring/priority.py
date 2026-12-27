"""Lower only the processing thread's scheduling priority, never capture."""
import ctypes
import sys
from .audit import emit


def lower_processing_priority():
    if sys.platform!='darwin':return
    try:
        system=ctypes.CDLL('/usr/lib/libSystem.B.dylib')
        function=system.pthread_set_qos_class_self_np
        function.argtypes=[ctypes.c_uint,ctypes.c_int]
        function.restype=ctypes.c_int
        result=function(0x11,0)  # QOS_CLASS_UTILITY; the recording thread is unchanged.
        emit('audit.processing_priority',policy='utility',applied=result==0,error_code=result)
    except (OSError,AttributeError) as exc:
        emit('audit.processing_priority',policy='utility',applied=False,error_type=type(exc).__name__)
