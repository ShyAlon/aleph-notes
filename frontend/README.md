# Frontend

Open Package.swift in Xcode or run `swift run --package-path frontend`. Requires macOS 14+. Start the Python backend separately or use scripts/run-dev.sh. SwiftUI MVVM; no AI in this process. SocketClient sends HTTP/1.1 over AF_UNIX. A release app bundle is produced by scripts/package-release.sh; it does not bundle Python.
