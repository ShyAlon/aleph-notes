# Pomodoro timer

Open the timer in the window’s top toolbar. Start, pause/resume, or reset it there. By default, starting a recording resets and starts a 25-minute focus session, followed automatically by a 5-minute break. Focus and break sessions repeat until paused or reset, independently of recording. Disable “Start with each recording” to control the timer manually.

Focus duration (1–180 minutes), break duration (1–60 minutes), auto-start, and notification preferences are saved on this Mac. Duration changes affect the next phase; when paused they reset the timer to the new focus duration. Reset returns to a full focus session.

Choose any combination of four completion notifications: in-app banner, system sound, spoken announcement, and Dock bounce. The timer uses deadlines, so system sleep does not cause drift or a backlog of completion alerts.

## Work Focus setup

Work Focus integration is enabled by default. In Apple’s Shortcuts app, create these two shortcuts using the **Set Focus** action:

- **Aleph Work Focus On**: turn **Work** on **until turned off**.
- **Aleph Work Focus Off**: turn **Work** off.

Create a Work Focus in System Settings → Focus first if needed. Run each shortcut once in Shortcuts to grant any requested permissions. The timer runs these shortcuts using macOS’s supported `shortcuts run` command. The timer controls include an Open Shortcuts button and report failures with a Retry action.

Work Focus turns on when a focus phase starts or resumes. It turns off for breaks, pause, reset, disabling integration, or a normal app quit. This integration turns Work off rather than restoring a previously active Focus. Force-quitting or a crash cannot run cleanup; in that case, turn Work off in Control Center.

Apple documents command-line shortcut execution at https://support.apple.com/guide/shortcuts-mac/run-shortcuts-from-the-command-line-apd455c82f02/mac.
