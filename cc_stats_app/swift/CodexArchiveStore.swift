import Foundation

/// 归档会话写完就不再变，读过一次就把统计要用的部分存到缓存目录，下次启动不用再解一遍。
/// 不存对话内容和执行过的命令；删掉这个目录只会让下次重新读。
enum CodexArchiveStore {
    private static let formatVersion = 1

    static var directory: URL = {
        let caches = FileManager.default.urls(for: .cachesDirectory, in: .userDomainMask).first
            ?? FileManager.default.temporaryDirectory
        return caches.appendingPathComponent(Bundle.main.bundleIdentifier ?? "com.ccstats.app")
            .appendingPathComponent("codex-archives-\(formatVersion)")
    }()

    static func holds(_ path: String) -> Bool {
        FileStamp(path).flatMap { file(for: path, $0) }.map { FileManager.default.fileExists(atPath: $0.path) } ?? false
    }

    static func load(_ path: String) -> Session? {
        guard let stamp = FileStamp(path), let file = file(for: path, stamp),
              let data = try? Data(contentsOf: file) else { return nil }
        return (try? PropertyListDecoder().decode(SavedSession.self, from: data))?.session(path)
    }

    /// 记下来，并换回只含统计要用的部分，第一次读和以后从缓存里读的一样。
    static func remember(_ session: Session, _ stamp: FileStamp) -> Session {
        guard let file = file(for: session.filePath, stamp) else { return session }
        let saved = SavedSession(session)
        let encoder = PropertyListEncoder()
        encoder.outputFormat = .binary
        if let data = try? encoder.encode(saved) { write(data, to: file) }
        return saved.session(session.filePath) ?? session
    }

    /// 只有自己能读。写不进去也不影响结果。
    static func write(_ data: Data, to file: URL) {
        let manager = FileManager.default
        try? manager.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true,
                                     attributes: [.posixPermissions: 0o700])
        try? data.write(to: file, options: .atomic)
    }

    /// 名字里带着原文件的时间和大小：原文件变了就对不上旧结果，挪了目录还认得。
    private static func file(for path: String, _ stamp: FileStamp) -> URL? {
        guard CodexArchive.isSettled(path) else { return nil }
        return directory.appendingPathComponent(
            "\(CodexArchive.name(of: path))-\(Int(stamp.modified * 1000))-\(stamp.size).plist")
    }
}

/// 存盘的样子：重复的文字只存一份，消息和用量各是一排定长的行。
private struct SavedSession: Codable {
    let project: String?
    let texts: [String]
    let messages: Data
    let usage: Data

    private struct MessageRow {
        var time: Double  // 没有时间是 NaN
        var isUser: Int32
        var model: Int32
        var tool: Int32  // 没有工具调用是 -1，下面几项也就没用
        var file: Int32
        var skill: Int32
        var callID: Int32
        var inputLength: Int32
        var added: Int32  // 没有行数是 -1
        var removed: Int32
        var unused: Int32 = 0
    }

    private struct UsageRow {
        var high: UInt64
        var low: UInt64
        var time: Double
        var input: Int64
        var output: Int64
        var cacheWrite: Int64
        var cacheRead: Int64
        var model: Int64
    }

    init(_ session: Session) {
        var texts: [String] = []
        var numbers: [String: Int32] = [:]
        func number(_ text: String?) -> Int32 {
            guard let text else { return -1 }
            if let known = numbers[text] { return known }
            numbers[text] = Int32(texts.count)
            texts.append(text)
            return Int32(texts.count - 1)
        }
        let messageRows = session.messages.map { message -> MessageRow in
            let call = message.toolCalls.first
            let skill = call?.input["skill"] as? String
            return MessageRow(
                time: message.timestamp?.timeIntervalSinceReferenceDate ?? .nan,
                isUser: message.role == "user" ? 1 : 0,
                model: number(message.model),
                tool: number(call?.name),
                file: number((call?.input["file_path"] ?? call?.input["target_file"]) as? String),
                skill: number(skill),
                callID: number(skill == nil ? nil : call?.toolUseId),
                inputLength: Int32(clamping: call?.inputLength ?? 0),
                added: Int32(clamping: (call?.input["__new_lines"] ?? call?.input["__content_lines"]) as? Int ?? -1),
                removed: Int32(clamping: call?.input["__old_lines"] as? Int ?? -1)
            )
        }
        let usageRows = session.usage.map { event in
            UsageRow(
                high: event.key.high, low: event.key.low, time: event.time.timeIntervalSinceReferenceDate,
                input: Int64(event.tokens.inputTokens), output: Int64(event.tokens.outputTokens),
                cacheWrite: Int64(event.tokens.cacheCreationInputTokens),
                cacheRead: Int64(event.tokens.cacheReadInputTokens), model: Int64(number(event.model))
            )
        }
        project = session.projectPath
        self.texts = texts
        messages = messageRows.withUnsafeBytes { Data($0) }
        usage = usageRows.withUnsafeBytes { Data($0) }
    }

    /// 缓存文件坏了（长度不对、编号越界）就当没有，重新读原文件。
    func session(_ path: String) -> Session? {
        guard let messageRows: [MessageRow] = Self.rows(messages), let usageRows: [UsageRow] = Self.rows(usage) else { return nil }
        func text(_ number: Int32) -> String? { texts.indices.contains(Int(number)) ? texts[Int(number)] : nil }
        return Session(
            filePath: path,
            messages: messageRows.map { row in
                let time = row.time.isNaN ? nil : Date(timeIntervalSinceReferenceDate: row.time)
                return Message(role: row.isUser == 1 ? "user" : "assistant", model: text(row.model), timestamp: time,
                               toolCalls: text(row.tool).map { [call($0, row, time, text)] } ?? [])
            },
            projectPath: project,
            usage: usageRows.map { row in
                UsageEvent(
                    key: UsageKey(high: row.high, low: row.low), time: Date(timeIntervalSinceReferenceDate: row.time),
                    model: text(Int32(clamping: row.model)) ?? "unknown",
                    tokens: TokenDetail(inputTokens: Int(row.input), outputTokens: Int(row.output),
                                        cacheCreationInputTokens: Int(row.cacheWrite), cacheReadInputTokens: Int(row.cacheRead))
                )
            }
        )
    }

    private func call(_ name: String, _ row: MessageRow, _ time: Date?, _ text: (Int32) -> String?) -> ToolCall {
        var input: [String: Any] = [:]
        if let file = text(row.file) { input[name == "Write" ? "file_path" : "target_file"] = file }
        if let skill = text(row.skill) { input["skill"] = skill }
        if row.added >= 0 { input[name == "Write" ? "__content_lines" : "__new_lines"] = Int(row.added) }
        if row.removed >= 0 { input["__old_lines"] = Int(row.removed) }
        return ToolCall(name: name, timestamp: time, inputLength: Int(row.inputLength), input: input, toolUseId: text(row.callID))
    }

    private static func rows<Row>(_ data: Data) -> [Row]? {
        let size = MemoryLayout<Row>.stride
        guard data.count % size == 0 else { return nil }
        return [Row](unsafeUninitializedCapacity: data.count / size) { buffer, count in
            count = data.copyBytes(to: UnsafeMutableRawBufferPointer(buffer)) / size
        }
    }
}
