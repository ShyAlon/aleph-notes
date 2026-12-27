import SwiftUI

struct LanguagePicker: View {
    @EnvironmentObject var model: MeetingViewModel
    private var languages: [(String, String)] {
        let preferred = ["he", "en", "ar", "ru"]
        let codes = ["af", "am", "ar", "as", "az", "ba", "be", "bg", "bn", "bo", "br", "bs", "ca", "cs", "cy", "da", "de", "el", "en", "es", "et", "eu", "fa", "fi", "fo", "fr", "gl", "gu", "ha", "haw", "he", "hi", "hr", "ht", "hu", "hy", "id", "is", "it", "ja", "jw", "ka", "kk", "km", "kn", "ko", "la", "lb", "ln", "lo", "lt", "lv", "mg", "mi", "mk", "ml", "mn", "mr", "ms", "mt", "my", "ne", "nl", "nn", "no", "oc", "pa", "pl", "ps", "pt", "ro", "ru", "sa", "sd", "si", "sk", "sl", "sn", "so", "sq", "sr", "su", "sv", "sw", "ta", "te", "tg", "th", "tk", "tl", "tr", "tt", "uk", "ur", "uz", "vi", "yi", "yo", "zh", "yue"]
        let locale = Locale(identifier: "en")
        let name: (String) -> String = { locale.localizedString(forLanguageCode: $0) ?? $0 }
        return [("auto", "Auto-detect")] + preferred.map { ($0, name($0)) }
            + codes.filter { !preferred.contains($0) }.sorted { name($0) < name($1) }.map { ($0, name($0)) }
    }
    var body: some View {
        Picker("Transcription language", selection: Binding(
            get: { model.settings.language },
            set: { language in Task { await model.setLanguage(language) } }
        )) {
            ForEach(languages, id: \.0) { code, name in Text(name).tag(code) }
        }.disabled(model.languageBusy)
    }
}
