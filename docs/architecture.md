# Architecture

SwiftUI uses MVVM and polls JSON endpoints over an AF_UNIX socket. No TCP listener is opened by the supplied launcher. Socket and database live under `~/Library/Application Support/AlephNotes`, mode 0700; launcher umask is 077. A file lock prevents two launchers from replacing the same socket.

The callback copies mono samples into a bounded queue. A writer thread assembles chunks and commits their paths to SQLite. One transcription thread loads the model lazily, processes persisted queued chunks, commits segments atomically, and then removes successful audio. Recording controls are serialized. Stopping closes capture, drains queued samples, flushes partial audio, and closes the meeting; transcription continues asynchronously.

Targets: startup <2s, peak process RAM <6 GB, battery friendly operation. These require hardware measurement. The app does not start or supervise the backend; use the development launcher or run it separately.
