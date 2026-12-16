import SwiftUI

/// The model's answer, with the formatting small models actually use: paragraphs, lists, headings, code,
/// bold and italics.
struct AnswerView: View {
    let text: String

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            ForEach(Array(AnswerBlock.parse(text).enumerated()), id: \.offset) { _, block in
                switch block {
                case .heading(let words):
                    Text(AnswerBlock.inline(words)).font(.system(size: 14, weight: .semibold)).padding(.top, 4)
                case .paragraph(let words):
                    Text(AnswerBlock.inline(words)).font(.system(size: 14)).lineSpacing(2.5)
                case .item(let marker, let words, let depth):
                    HStack(alignment: .firstTextBaseline, spacing: 8) {
                        Text(marker).font(.system(size: 14)).monospacedDigit().foregroundStyle(Style.quiet)
                            .frame(minWidth: 14, alignment: .trailing)
                        Text(AnswerBlock.inline(words)).font(.system(size: 14)).lineSpacing(2.5)
                    }
                    .padding(.leading, CGFloat(depth) * 16)
                    .padding(.top, -3)
                case .code(let lines):
                    Text(lines).font(.system(size: 12, design: .monospaced))
                        .padding(10)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .background(RoundedRectangle(cornerRadius: 10, style: .continuous).fill(Style.well))
                }
            }
        }
        .foregroundStyle(Style.ink)
        .textSelection(.enabled)
        .fixedSize(horizontal: false, vertical: true)
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

enum AnswerBlock: Equatable {
    case heading(String)
    case paragraph(String)
    case item(marker: String, text: String, depth: Int)
    case code(String)

    static func parse(_ text: String) -> [AnswerBlock] {
        var blocks: [AnswerBlock] = [], words: [String] = [], code: [String]?
        func flush() {
            if !words.isEmpty { blocks.append(.paragraph(words.joined(separator: "\n"))) }
            words = []
        }
        for line in text.components(separatedBy: .newlines) {
            let bare = line.trimmingCharacters(in: .whitespaces)
            if bare.hasPrefix("```") {
                if let lines = code { blocks.append(.code(lines.joined(separator: "\n"))); code = nil } else { flush(); code = [] }
            } else if code != nil {
                code?.append(line)
            } else if bare.isEmpty {
                flush()
            } else if let match = bare.firstMatch(of: #/^#{1,6}\s+(.+)$/#) {
                flush()
                blocks.append(.heading(String(match.1)))
            } else if let match = bare.firstMatch(of: #/^([-*•]|\d{1,3}[.)])\s+(.+)$/#) {
                flush()
                let depth = min(line.prefix { $0 == " " || $0 == "\t" }.reduce(0) { $0 + ($1 == "\t" ? 2 : 1) } / 2, 3)
                let marker = match.1.first!.isNumber ? String(match.1) : "•"
                blocks.append(.item(marker: marker, text: String(match.2), depth: depth))
            } else {
                words.append(bare)
            }
        }
        if let lines = code { blocks.append(.code(lines.joined(separator: "\n"))) }
        flush()
        return blocks
    }

    /// Bold, italics and inline code. A link is shown with its address and cannot be clicked: the
    /// model may be repeating something a web page told it to say.
    static func inline(_ words: String) -> AttributedString {
        let options = AttributedString.MarkdownParsingOptions(interpretedSyntax: .inlineOnlyPreservingWhitespace)
        guard var text = try? AttributedString(markdown: words, options: options) else { return AttributedString(words) }
        for run in text.runs.reversed() {
            guard let link = run.link else { continue }
            let range = run.range, shown = String(text[range].characters), address = link.absoluteString
            text[range].link = nil
            if shown != address { text.insert(AttributedString(" (\(address))"), at: range.upperBound) }
        }
        return text
    }
}
