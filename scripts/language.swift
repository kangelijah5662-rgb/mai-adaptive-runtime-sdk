import Foundation
import NaturalLanguage

func identify(_ text: String) -> String {
    NLLanguageRecognizer.dominantLanguage(for: text)?.rawValue ?? "und"
}

if CommandLine.arguments.dropFirst().first == "--lines" {
    while let text = readLine() {
        print(identify(text))
        fflush(stdout)
    }
} else {
    let bytes = FileHandle.standardInput.readDataToEndOfFile()
    guard let text = String(data: bytes, encoding: .utf8) else { exit(2) }
    print(identify(text))
}
