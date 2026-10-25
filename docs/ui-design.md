# UI design

Native macOS SwiftUI window with meeting sidebar, all-meeting search, transcript filter, selectable text, timestamp scroll actions, title entry, recording controls, and menu bar access. Live state polls every two seconds while the main window is present. Input selection and chunk length are saved by the backend; editing is blocked during recording.

Transcript text follows Unicode bidirectional text rendering and is right aligned for Hebrew. Timestamps scroll to segments; raw audio playback is unavailable because successful audio is removed. Search results select their meeting. Errors and battery/memory warnings are visible. The frontend uses a Swift package that opens in Xcode.

Meetings can be renamed or deleted through the sidebar context menu or buttons above the selected transcript. Rename uses a prefilled sheet; Delete asks for confirmation and is disabled on the active recording. After deletion, the app clears its transcript/search entries and selects another available meeting. The menu bar’s Open Window action opens or activates the main window.

The main scene is a singleton Window rather than a WindowGroup. Settings opens as a sheet inside it; repeated Open Window actions focus that window. Speaker-enabled meetings show pending/failed labeling status and anonymous speaker badges once the post-recording pass finishes.

The interface uses a muted teal accent, a meeting library sidebar with visible ellipsis actions, rounded transcript cards, and stable speaker badge colors. Click the selected title to edit inline (Enter saves, Escape cancels). Copy and Export ZIP operate on the complete loaded transcript, not just filtered passages. Export uses the native save dialog; archive creation occurs off the UI thread. Archives contain only UTF-8 transcript.txt, without audio or macOS metadata sidecars. Meeting dates, transcript clocks, search clocks, copied text and exports use the Mac’s local time zone. Export headers name the time zone explicitly; storage and API times stay UTC.

The inline title editor uses a native NSTextField that requests first responder after window attachment, selects the current title, and leaves its active field editor intact during transcript polling. Development launches explicitly activate the app as a regular macOS application so its window accepts keyboard input. Transcript cards use 12-point padding, 8-point gaps, 15-point text, and 3-point line spacing for denser reading.

Click an assigned speaker badge to open a rename dialog. Names apply to all passages for that speaker within the meeting, persist across restarts, and appear in search, review results, copy, and ZIP exports. Use the original Speaker #N name in the dialog to reset it. Display names do not change diarization identity or badge color; duplicate display names do not merge speakers. Unknown/unassigned speech cannot be renamed as a speaker.
