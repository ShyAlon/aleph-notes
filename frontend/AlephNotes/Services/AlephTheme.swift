import AppKit
import SwiftUI

/// Adaptive purple surfaces with opaque, high-contrast text in either appearance.
enum AlephTheme {
    private static func adaptive(_ name: String, light: UInt32, dark: UInt32) -> Color {
        Color(nsColor: NSColor(name: NSColor.Name("Aleph.\(name)")) { appearance in
            let value = appearance.bestMatch(from: [.darkAqua, .aqua]) == .darkAqua ? dark : light
            return NSColor(srgbRed: Double((value >> 16) & 255) / 255,
                           green: Double((value >> 8) & 255) / 255,
                           blue: Double(value & 255) / 255, alpha: 1)
        })
    }
    static let text = adaptive("text", light: 0x21132F, dark: 0xFAF7FF)
    static let secondary = adaptive("secondary", light: 0x51415F, dark: 0xD4C8E6)
    static let accent = adaptive("accent", light: 0x6335A4, dark: 0xD1B5FF)
    static let brand = Color(red: 0.39, green: 0.21, blue: 0.64)
    static let danger = adaptive("danger", light: 0xAC2046, dark: 0xFFABC2)
    static let success = adaptive("success", light: 0x146444, dark: 0x9FE4BC)
    static let warning = adaptive("warning", light: 0x864309, dark: 0xFFD09A)
    static let surface = adaptive("surface", light: 0xFCF9FF, dark: 0x2B1E3D)
    static let border = adaptive("border", light: 0xB8A2CF, dark: 0x73588F)
    static let chrome = adaptive("chrome", light: 0xE8DDF5, dark: 0x241730)
    static let backgroundStart = adaptive("backgroundStart", light: 0xF6F0FF, dark: 0x1C122B)
    static let backgroundMiddle = adaptive("backgroundMiddle", light: 0xE5D8F7, dark: 0x352044)
    static let backgroundEnd = adaptive("backgroundEnd", light: 0xEEE5FA, dark: 0x211931)
    static let background = LinearGradient(colors: [backgroundStart, backgroundMiddle, backgroundEnd],
                                           startPoint: .topLeading, endPoint: .bottomTrailing)
    static let sidebar = LinearGradient(colors: [chrome, backgroundEnd], startPoint: .top, endPoint: .bottomTrailing)
    static let speakers: [Color] = [accent,
        adaptive("speakerIndigo", light: 0x4431AA, dark: 0xC6BDFF),
        warning,
        adaptive("speakerPink", light: 0xA62A69, dark: 0xFFAED8),
        adaptive("speakerBlue", light: 0x235A9E, dark: 0xA6D5FF),
        adaptive("speakerPurple", light: 0x7A329E, dark: 0xE2B8FF)]
    static func color(for speaker: String?) -> Color {
        let number = Int((speaker ?? "").split(separator: "#").last ?? "") ?? 1
        return speakers[max(0, number - 1) % speakers.count]
    }
}

extension View {
    func alephAppearance() -> some View {
        foregroundStyle(AlephTheme.text)
            .tint(AlephTheme.accent)
            .scrollContentBackground(.hidden)
            .background(AlephTheme.background)
    }

    // Presentation styling belongs only on sheet content, never the main window.
    func alephPresentation() -> some View {
        alephAppearance().presentationBackground(AlephTheme.background)
    }
}
