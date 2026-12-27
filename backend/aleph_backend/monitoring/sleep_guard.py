"""Temporary macOS AC-only sleep assertion for active backend processing."""
import logging
import os
import subprocess
import sys
from threading import RLock
from time import monotonic

logger=logging.getLogger(__name__)


def external_power():
    import psutil
    battery=psutil.sensors_battery()
    # Desktop Macs have no battery. The native -s assertion is itself AC-only.
    return battery is None or bool(battery.power_plugged)


class ProcessingSleepGuard:
    def __init__(self,powered=external_power,launch=subprocess.Popen,platform=sys.platform,clock=monotonic):
        self.powered,self.launch,self.platform,self.clock=powered,launch,platform,clock
        self.lock=RLock()
        self.processing=False
        self.on_ac=False
        self.process=None
        self.error=None
        self.retry_at=0.
        self.closed=False

    def set_processing(self,active):
        with self.lock:
            if self.closed:return
            self.processing=bool(active)
            self._sync()

    def sync_power(self):
        # Called by the existing safety monitor, including during long LLM calls.
        with self.lock:
            if not self.closed:self._sync()

    def _sync(self):
        if self.platform!='darwin':return
        if not self.processing:
            self.error=None
            self.retry_at=0.
        power_error=None
        if self.processing:
            try:self.on_ac=self.powered()
            except Exception:
                self.on_ac=False
                if not self.error:logger.warning('power.source_check_failed',exc_info=True)
                power_error='Cannot determine power source; automatic sleep prevention is unavailable.'
                self.error=power_error
        wanted=self.processing and self.on_ac
        if self.process is not None and self.process.poll() is not None:
            self.process=None
            if wanted:
                logger.warning('power.sleep_guard_exited')
                self.error='Sleep prevention stopped unexpectedly; retrying.'
                self.retry_at=self.clock()+30
        if not wanted:
            self._release()
            if power_error:self.error=power_error
            return
        if self.process is not None or self.clock()<self.retry_at:return
        try:
            # -s is effective only on AC; -w releases even if the backend crashes.
            # No -d/-u: the display may sleep, and no user activity is simulated.
            self.process=self.launch(['/usr/bin/caffeinate','-s','-w',str(os.getpid())],
                stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                close_fds=True,start_new_session=True)
            self.error=None
            logger.info('power.sleep_prevention_started',extra={'context':{'scope':'processing','ac_only':True}})
        except OSError:
            self.retry_at=self.clock()+30
            self.error='Cannot prevent sleep during processing; see app.log.'
            logger.warning('power.sleep_prevention_failed',exc_info=True)

    def _release(self):
        process=self.process
        if process is None:return
        try:
            if process.poll() is None:
                process.terminate()
                try:process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill();process.wait(timeout=2)
            self.process=None
            self.error=None
            logger.info('power.sleep_prevention_released')
        except (OSError,subprocess.TimeoutExpired):
            self.error='Could not release sleep prevention; it will expire when the backend exits.'
            logger.warning('power.sleep_prevention_release_failed',exc_info=True)

    def status(self):
        with self.lock:
            return dict(supported=self.platform=='darwin',processing=self.processing,on_ac=self.on_ac,
                active=bool(self.process is not None and self.process.poll() is None),error=self.error)

    def close(self):
        with self.lock:
            self.processing=False
            self.closed=True
            self._release()
