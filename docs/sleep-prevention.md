# Processing and macOS sleep

The backend automatically prevents automatic system sleep while it is processing on external power. It covers transcription, accurate transcription, chunk/meeting speaker labeling, and the complete local-model review run. It does not depend on the app window being visible.

The native assertion is `/usr/bin/caffeinate -s -w BACKEND_PID`. macOS defines `-s` as an AC-only system-sleep assertion. No display assertion or simulated user activity is requested, so the display can turn off normally. No permanent Energy settings are changed. Lid closure, explicit sleep, shutdown and other forced system power transitions are outside this automatic-idle protection.

A single assertion is held across consecutive processing operations and Review All sessions. It is released when the worker becomes idle, pauses at a safe boundary, or waits for resources. Completed suggestions waiting for manual acceptance do not keep the Mac awake.

The existing safety monitor checks external power every half second, including during a long model request. Unplugging terminates the assertion helper; plugging in again starts it if processing is still active. Independently, macOS enforces the native assertion's AC-only scope immediately. Battery-powered processing follows normal sleep settings. Desktop Macs without a battery use the AC-only native assertion.

Normal backend shutdown releases the helper. Its `-w` parent-process binding also drops the assertion if the backend exits unexpectedly. Failures are logged and reported as a health warning; retries use backoff. They do not cancel transcription or review.

Debug Console shows whether sleep protection is active. `/health` also includes `sleep_prevention` with `supported`, `processing`, `on_ac`, `active`, and `error`. These status fields describe the helper and source policy, not a guarantee against forced sleep.

The application/backend must be restarted after updating to enable this behavior. Interrupted work resumes using its existing checkpoints. Routine tests mock sleep assertions so they do not affect the host Mac. Dedicated tests cover power changes during a blocked review, battery behavior, retry failures, helper exits, queue continuity and cleanup; a brief native macOS assertion check verifies integration separately.
