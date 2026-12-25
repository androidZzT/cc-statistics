import Foundation

/// 只认一行的开头。Codex 写出来的行总是 {"timestamp":"…","ordinal":N,"type":"…","payload":{"type":"…"，
/// 工具输出、推理密文这些大块头看一眼就能跳过；开头不长这样的一律老实解析。
enum CodexLine {
    /// 值是空集合表示这一类全要。
    private static let useful: [String: Set<String>] = [
        "session_meta": [],
        "turn_context": [],
        "event_msg": ["user_message", "agent_message", "token_count", "thread_settings_applied"],
        "response_item": ["function_call", "web_search_call", "message"],
    ]
    private static let quote = UInt8(ascii: "\"")
    private static let backslash = UInt8(ascii: "\\")

    static func isUseful(_ line: UnsafeRawBufferPointer) -> Bool {
        var at = 0

        func skip(_ text: StaticString) -> Bool {
            let count = text.utf8CodeUnitCount
            guard at + count <= line.count, let base = line.baseAddress,
                  memcmp(base + at, text.utf8Start, count) == 0 else { return false }
            at += count
            return true
        }
        func word() -> String? {
            let start = at
            while at < line.count, line[at] != quote {
                if line[at] == backslash { return nil }
                at += 1
            }
            guard at < line.count else { return nil }
            defer { at += 1 }
            return String(decoding: line[start..<at], as: UTF8.self)
        }

        guard skip("{\"timestamp\":\""), word() != nil, skip(",") else { return true }
        if skip("\"ordinal\":") {
            while at < line.count, (UInt8(ascii: "0")...UInt8(ascii: "9")).contains(line[at]) { at += 1 }
            guard skip(",") else { return true }
        }
        guard skip("\"type\":\""), let kind = word() else { return true }
        guard let items = useful[kind] else { return false }
        guard !items.isEmpty, skip(",\"payload\":{\"type\":\""), let item = word() else { return true }
        return items.contains(item)
    }
}

/// 把一段段字节切成行。没用的行看完开头就扔，几十 MB 的工具输出不会攒在内存里。
struct CodexLineSplitter {
    private static let enoughToJudge = 512
    private static let keptCapacity = 1 << 20
    private var pending = Data()
    private var judged = false
    private var skipping = false

    mutating func feed(_ bytes: UnsafeRawBufferPointer, _ emit: (UnsafeRawBufferPointer) -> Void) {
        guard let base = bytes.baseAddress else { return }
        var start = 0
        while start < bytes.count {
            guard let newline = memchr(base + start, 0x0A, bytes.count - start) else {
                keep(UnsafeRawBufferPointer(rebasing: bytes[start...]))
                return
            }
            let end = UnsafeRawPointer(newline) - base
            close(with: UnsafeRawBufferPointer(rebasing: bytes[start..<end]), emit)
            start = end + 1
        }
    }

    mutating func finish(_ emit: (UnsafeRawBufferPointer) -> Void) {
        close(with: UnsafeRawBufferPointer(start: nil, count: 0), emit)
    }

    private mutating func keep(_ part: UnsafeRawBufferPointer) {
        guard !skipping else { return }
        pending.append(contentsOf: part)
        guard !judged, pending.count >= Self.enoughToJudge else { return }
        judged = true
        if !pending.withUnsafeBytes(CodexLine.isUseful) {
            skipping = true
            pending.removeAll(keepingCapacity: true)
        }
    }

    private mutating func close(with part: UnsafeRawBufferPointer, _ emit: (UnsafeRawBufferPointer) -> Void) {
        if skipping {
            skipping = false
        } else if pending.isEmpty {
            if !part.isEmpty, CodexLine.isUseful(part) { emit(part) }
        } else {
            pending.append(contentsOf: part)
            pending.withUnsafeBytes { line in
                if CodexLine.isUseful(line) { emit(line) }
            }
            pending.removeAll(keepingCapacity: pending.count < Self.keptCapacity)
        }
        judged = false
    }
}
