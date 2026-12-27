"""Private, process-safe application logs shared with the native frontend."""
import fcntl
import json
import logging
import math
import os
import platform
import re
import sys
import time
import traceback
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

LOG_BYTES = 2 * 1024 * 1024
LOG_FILES = 16  # active file plus fifteen archives
PRIVATE_FIELDS={'pages_json','terms','hotwords','initial_prompt','verified_terms','document_text','embedding','embedding_json','speaker_embeddings','candidates','transcription_prompt','transcription_topic','transcription_vocabulary','transcript','transcript_text','original','proposed','prompt','response','body','query','title','audio','token','analysis','entities','vocabulary','words','speaker_name','text'}


def bounded(value, depth=0):
    if depth>4:return '<nested>'
    if isinstance(value,str):return value[:2048]
    if isinstance(value,dict):return {str(k)[:80]:bounded(v,depth+1) for k,v in list(value.items())[:50] if str(k).lower() not in PRIVATE_FIELDS}
    if isinstance(value,(list,tuple)):return [bounded(v,depth+1) for v in value[:40]]
    if isinstance(value,float) and not math.isfinite(value):return None
    if value is None or isinstance(value,(int,float,bool)):return value
    return type(value).__name__


class DiagnosticFormatter(logging.Formatter):
    converter=time.gmtime

    def format(self,record):
        event=record.getMessage()
        if record.name=='py.warnings' or not record.name.startswith(('aleph_backend','uvicorn.')):
            event='runtime.error' if record.levelno>=logging.ERROR else 'runtime.warning'
        result=dict(time=self.formatTime(record,'%Y-%m-%dT%H:%M:%S')+'Z',level=record.levelname,
                    logger=record.name,thread=record.threadName,event=event[:1024])
        context=getattr(record,'context',{})
        # These fields never belong in diagnostics, even when a caller supplies them.
        excluded=PRIVATE_FIELDS
        result.update({k:bounded(v) for k,v in context.items() if k not in excluded and k not in result})
        if record.name=='py.warnings':
            category=re.search(r'([A-Za-z_]+Warning):',record.getMessage())
            if category:result['warning_type']=category.group(1)
        if record.exc_info:
            exc=record.exc_info[1]
            result['error_type']=type(exc).__name__
            frames=traceback.extract_tb(record.exc_info[2])[-30:]
            result['traceback']='\n'.join(f'{f.filename}:{f.lineno} in {f.name}' for f in frames)+'\n'+type(exc).__name__
            if isinstance(exc,TypeError) and 'metadata_errors' in str(exc):
                result['error_hint']='PyAV/faster-whisper API mismatch: metadata_errors'
        return json.dumps(result,ensure_ascii=False,default=str)


class PrivateRotatingFileHandler(logging.Handler):
    """Reopen per write under the same flock protocol as Swift's app logger.

    Keeping a stream open across rotation would send one process's records into
    another process's archives. The lock covers size checks, renames and append.
    """
    def __init__(self,path,maxBytes=LOG_BYTES,backupCount=LOG_FILES-1,encoding='utf-8'):
        super().__init__()
        self.baseFilename=str(Path(path).absolute())
        self.maxBytes,self.backupCount=maxBytes,backupCount
        self.last_error=None

    def emit(self,record):
        try:
            data=(self.format(record)+'\n').encode('utf-8')
            if len(data)>self.maxBytes:
                data=(json.dumps(dict(event='log.record_truncated',level=record.levelname))+'\n').encode()
            lock=os.open(self.baseFilename+'.lock',os.O_CREAT|os.O_RDWR,0o600)
            try:
                fcntl.flock(lock,fcntl.LOCK_EX)
                path=Path(self.baseFilename)
                if path.exists() and path.stat().st_size+len(data)>self.maxBytes:
                    Path(f'{path}.{self.backupCount}').unlink(missing_ok=True)
                    for number in range(self.backupCount-1,0,-1):
                        source=Path(f'{path}.{number}')
                        if source.exists():source.replace(f'{path}.{number+1}')
                    path.replace(f'{path}.1')
                fd=os.open(path,os.O_CREAT|os.O_WRONLY|os.O_APPEND,0o600)
                try:
                    os.fchmod(fd,0o600)
                    view=memoryview(data)
                    while view:
                        written=os.write(fd,view)
                        if written<=0:raise OSError('Log append failed')
                        view=view[written:]
                finally:os.close(fd)
                self.last_error=None
            finally:os.close(lock)
        except Exception as exc:
            self.last_error=type(exc).__name__
            # Logging failure must not crash recording or recursively log itself.
            sys.stderr.write(json.dumps(dict(event='log.write_failed',level='ERROR',error_type=self.last_error))+'\n')


def configure_logging(data_dir):
    folder=data_dir/'logs'
    folder.mkdir(parents=True,exist_ok=True,mode=0o700)
    os.chmod(folder,0o700)
    path=folder/'app.log'
    level=os.getenv('ALEPH_LOG_LEVEL','INFO').upper()
    if level not in ('DEBUG','INFO','WARNING','ERROR','CRITICAL'):level='INFO'
    logger=logging.getLogger('aleph_backend')
    for handler in logger.handlers[:]:
        logger.removeHandler(handler);handler.close()
    file=PrivateRotatingFileHandler(path)
    file.addFilter(lambda record: record.name.startswith(('aleph_backend','uvicorn.','py.warnings')) or record.levelno>=logging.WARNING)
    file.setLevel(logging.DEBUG if level=='DEBUG' else logging.INFO)
    console=logging.StreamHandler(sys.stderr);console.setLevel(level)
    for handler in (file,console):handler.setFormatter(DiagnosticFormatter())
    # Action/audit INFO records are retained even when console verbosity is ERROR.
    logger.handlers=[file,console];logger.setLevel(logging.DEBUG);logger.propagate=False
    for name in ('uvicorn.error','py.warnings'):
        child=logging.getLogger(name)
        child.handlers=[file,console];child.propagate=False;child.setLevel(logging.DEBUG)
    root=logging.getLogger()
    for handler in root.handlers[:]:
        if isinstance(handler,PrivateRotatingFileHandler):root.removeHandler(handler)
    root.addHandler(file)
    logging.captureWarnings(True)
    return path


def logging_error():
    for handler in logging.getLogger('aleph_backend').handlers:
        if isinstance(handler,PrivateRotatingFileHandler):return handler.last_error
    return None


def runtime_versions():
    result=dict(python=platform.python_version(),platform=platform.system(),machine=platform.machine())
    for name in ('faster-whisper','av','ctranslate2','sounddevice','soundfile','fastapi','pyannote.audio','torch'):
        try:result[name]=version(name)
        except PackageNotFoundError:result[name]='not installed'
    return result
