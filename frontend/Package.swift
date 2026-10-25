// swift-tools-version: 5.9
import PackageDescription
let package = Package(name: "AlephNotes", platforms: [.macOS(.v14)], products: [.executable(name: "AlephNotes", targets: ["AlephNotes"])], targets: [.executableTarget(name: "AlephNotes", path: "AlephNotes", exclude: ["Resources"])])
