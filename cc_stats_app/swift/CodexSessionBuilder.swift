import Foundation

/// 把一个 Codex 会话的记录一条条喂进来，最后拼成 Session。
final class CodexSessionBuilder {
    private static let maxMessageChars = 8_000
    private static let maxSmallInputChars = 200
    private static let toolNameMap: [String: String] = [
        "exec_command": "Bash",
        "write_stdin": "Bash",
        "read_mcp_resource": "Read",
        "list_mcp_resources": "ToolSearch",
        "list_mcp_resource_templates": "ToolSearch",
        "search_query": "WebSearch",
        "image_query": "WebSearch",
        "web.run": "WebSearch",
        "apply_patch": "Edit",
    ]

    private let filePath: String
    private let keepsText: Bool
    private var messages: [Message] = []
    private var usage: [UsageEvent] = []
    private var seenUsage: Set<UsageKey> = []
    private var projectPath: String?
    private var sawMeta = false
    private var sawTurn = false
    private var latestModel: String?
    private var observedModels: [String] = []
    private var seenUserTexts: [String: Int] = [:]
    private var seenAssistantTexts: [String: Int] = [:]

    /// keepsText: 只做统计时不留对话内容，省内存。
    init(filePath: String, keepsText: Bool) {
        self.filePath = filePath
        self.keepsText = keepsText
    }

    func add(_ json: [String: Any]) {
        let tsString = json["timestamp"] as? String
        let type = json["type"] as? String ?? ""
        let payload = json["payload"] as? [String: Any]

        switch type {
        case "session_meta":
            guard !sawMeta else { return }  // 分叉出来的会话，第二条是从父会话抄来的
            sawMeta = true
            let meta = payload ?? json["meta"] as? [String: Any]
            projectPath = meta?["cwd"] as? String ?? json["cwd"] as? String
            rememberModel(extractModel(from: payload))

        case "event_msg":
            guard let eventPayload = payload else { return }
            let eventType = eventPayload["type"] as? String ?? ""

            if eventType == "token_count" {
                appendUsage(eventPayload, timestamp: tsString)
            } else if eventType == "user_message" {
                let content = eventPayload["message"] as? String ?? ""
                guard shouldAppendConversationText(content, role: "user", origin: "event", seen: &seenUserTexts) else {
                    return
                }
                messages.append(Message(
                    role: "user",
                    content: kept(content),
                    timestamp: parsedTimestamp(tsString)
                ))
            } else if eventType == "thread_settings_applied" {
                // 中途换模型从下一轮才生效，这一轮剩下的调用还是原来的模型
                if !sawTurn { rememberModel(extractModel(from: eventPayload)) }
            } else if eventType == "agent_message" {
                let content = eventPayload["message"] as? String ?? ""
                guard shouldAppendConversationText(content, role: "assistant", origin: "event", seen: &seenAssistantTexts) else {
                    return
                }
                messages.append(Message(
                    role: "assistant",
                    content: kept(content),
                    model: latestModel,
                    timestamp: parsedTimestamp(tsString)
                ))
            }

        case "response_item":
            guard let item = payload else { return }
            let itemType = item["type"] as? String ?? ""

            if itemType == "function_call" {
                let rawName = item["name"] as? String ?? ""
                guard !rawName.isEmpty else { return }

                // apply_patch arguments may contain very large patch text.
                // Parse only patch metadata and skip full JSON decode of huge blobs.
                let rawInput: [String: Any]
                if rawName == "apply_patch" {
                    rawInput = parseApplyPatchInput(item["arguments"])
                } else {
                    rawInput = parseJSONDictionary(item["arguments"])
                }
                let mapped = Self.toolNameMap[rawName] ?? rawName
                let input = compactToolInput(name: mapped, input: rawInput)

                let inputLength: Int
                if let inputData = try? JSONSerialization.data(withJSONObject: input) {
                    inputLength = inputData.count
                } else {
                    inputLength = 0
                }

                let toolCall = ToolCall(
                    name: mapped,
                    timestamp: parsedTimestamp(tsString),
                    inputLength: inputLength,
                    input: input,
                    toolUseId: item["call_id"] as? String
                )
                messages.append(Message(
                    role: "assistant",
                    content: "",
                    model: latestModel,
                    timestamp: parsedTimestamp(tsString),
                    toolCalls: [toolCall]
                ))
                return
            }

            if itemType == "web_search_call" {
                let action = item["action"] as? [String: Any] ?? [:]
                let toolCall = ToolCall(
                    name: "WebSearch",
                    timestamp: parsedTimestamp(tsString),
                    input: action
                )
                messages.append(Message(
                    role: "assistant",
                    content: "",
                    model: latestModel,
                    timestamp: parsedTimestamp(tsString),
                    toolCalls: [toolCall]
                ))
                return
            }

            if itemType == "message" {
                let role = item["role"] as? String ?? "assistant"
                let itemModel = extractModel(from: item)
                rememberModel(itemModel)

                let textContent = extractTextContent(item["content"])
                if role == "user" {
                    guard shouldAppendConversationText(textContent, role: "user", origin: "response", seen: &seenUserTexts) else {
                        return
                    }
                    messages.append(Message(
                        role: "user",
                        content: kept(textContent),
                        timestamp: parsedTimestamp(tsString)
                    ))
                } else if role == "assistant" {
                    guard shouldAppendConversationText(textContent, role: "assistant", origin: "response", seen: &seenAssistantTexts) else {
                        return
                    }
                    messages.append(Message(
                        role: "assistant",
                        content: kept(textContent),
                        model: itemModel ?? latestModel,
                        timestamp: parsedTimestamp(tsString)
                    ))
                }
            }

        case "turn_context":
            // turn_context has the active model for this turn.
            if let model = extractModel(from: payload) {
                sawTurn = true
                rememberModel(model)
            }

        default:
            break
        }
    }

    /// 一条能用的记录都没有的文件不算会话。
    func finish() -> Session? {
        guard sawMeta || !messages.isEmpty || !usage.isEmpty else { return nil }
        let fallback = observedModels.count == 1 ? observedModels[0] : "unknown"
        return Session(
            filePath: filePath,
            messages: messages.map { $0.role == "assistant" ? $0.named(fallback) : $0 },
            projectPath: projectPath,
            usage: usage.map { event in
                event.model.isEmpty
                    ? UsageEvent(key: event.key, time: event.time, model: fallback, tokens: event.tokens) : event
            }
        )
    }

    // MARK: - Helpers

    private func appendUsage(_ payload: [String: Any], timestamp: String?) {
        guard let info = payload["info"] as? [String: Any],
              let last = info["last_token_usage"] as? [String: Any],
              let timestamp, let time = parsedTimestamp(timestamp),
              let tokens = CodexUsage.detail(last) else { return }
        let key = CodexUsage.key(
            total: info["total_token_usage"] as? [String: Any], last: last, timestamp: timestamp)
        guard seenUsage.insert(key).inserted else { return }
        usage.append(UsageEvent(key: key, time: time, model: latestModel ?? "", tokens: tokens))
    }

    private func rememberModel(_ model: String?) {
        guard let model, !model.isEmpty else { return }
        latestModel = model
        if !observedModels.contains(model) {
            observedModels.append(model)
        }
    }

    private func parsedTimestamp(_ raw: String?) -> Date? {
        raw.flatMap(CodexTimestamp.parse)
    }

    private func kept(_ text: String) -> String {
        keepsText ? truncate(text, maxChars: Self.maxMessageChars) : ""
    }

    private func parseJSONDictionary(_ raw: Any?) -> [String: Any] {
        if let dict = raw as? [String: Any] { return dict }
        guard let text = raw as? String, let data = text.data(using: .utf8) else { return [:] }
        guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any] else {
            return [:]
        }
        return json
    }

    private func extractModel(from payload: [String: Any]?) -> String? {
        guard let payload = payload else { return nil }

        for key in ["model", "model_name", "modelName", "model_slug", "modelSlug"] {
            if let model = payload[key] as? String, !model.isEmpty {
                return model
            }
        }

        if let collab = payload["collaboration_mode"] as? [String: Any],
           let settings = collab["settings"] as? [String: Any],
           let model = settings["model"] as? String,
           !model.isEmpty {
            return model
        }

        if let threadSettings = payload["thread_settings"] as? [String: Any],
           let model = extractModel(from: threadSettings) {
            return model
        }

        return nil
    }

    private func extractTextContent(_ raw: Any?) -> String {
        if let text = raw as? String { return text }

        let blocks: [[String: Any]]
        if let arr = raw as? [[String: Any]] {
            blocks = arr
        } else if let arrAny = raw as? [Any] {
            blocks = arrAny.compactMap { $0 as? [String: Any] }
        } else {
            blocks = []
        }

        var parts: [String] = []
        for block in blocks {
            let blockType = block["type"] as? String ?? ""
            if blockType == "text" || blockType == "input_text" || blockType == "output_text" {
                if let t = block["text"] as? String, !t.isEmpty {
                    parts.append(t)
                }
            }
        }
        return parts.joined(separator: "\n")
    }

    private func isMetaUserText(_ text: String) -> Bool {
        let s = text.trimmingCharacters(in: .whitespacesAndNewlines)
        return s.hasPrefix("<environment_context>")
            || s.hasPrefix("<permissions instructions>")
            || s.hasPrefix("<app-context>")
            || s.hasPrefix("<collaboration_mode>")
            || s.hasPrefix("<personality_spec>")
            || s.hasPrefix("<plugins_instructions>")
            || s.hasPrefix("<skills_instructions>")
            || s.hasPrefix("<developer")
            || s.hasPrefix("<system")
            || s.hasPrefix("<skill>")
            || s.hasPrefix("<skills>")
            || s.hasPrefix("# AGENTS.md instructions")
            || s.hasPrefix("<INSTRUCTIONS>")
    }

    private func shouldAppendConversationText(_ text: String, role: String, origin: String, seen: inout [String: Int]) -> Bool {
        let trimmed = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !trimmed.isEmpty else { return false }
        if role == "user", isMetaUserText(trimmed) { return false }

        // Codex Desktop writes both event_msg and response_item rows for the same
        // visible turn. Their timestamps can differ by a few ms, so de-dupe by
        // normalized text rather than timestamp.
        let key = trimmed
            .replacingOccurrences(of: "\r\n", with: "\n")
            .replacingOccurrences(of: "\r", with: "\n")
        let ownKey = origin + "\0" + key
        let otherKey = (origin == "event" ? "response" : "event") + "\0" + key
        let count = seen[ownKey, default: 0] + 1
        seen[ownKey] = count
        return count > seen[otherKey, default: 0]
    }

    private func parseApplyPatchInput(_ rawArguments: Any?) -> [String: Any] {
        var patchText = ""
        if let s = rawArguments as? String {
            let trimmed = s.trimmingCharacters(in: .whitespacesAndNewlines)
            if trimmed.first == "{", !trimmed.isEmpty {
                let parsed = parseJSONDictionary(s)
                patchText = (parsed["patch"] as? String) ?? (parsed["input"] as? String) ?? s
            } else {
                patchText = s
            }
        } else if let dict = rawArguments as? [String: Any] {
            patchText = (dict["patch"] as? String) ?? (dict["input"] as? String) ?? ""
        }

        var filePath = ""
        var added = 0
        var removed = 0

        patchText.enumerateLines { line, _ in
            if filePath.isEmpty {
                if line.hasPrefix("*** Update File: ") {
                    filePath = String(line.dropFirst("*** Update File: ".count))
                } else if line.hasPrefix("*** Add File: ") {
                    filePath = String(line.dropFirst("*** Add File: ".count))
                } else if line.hasPrefix("*** Delete File: ") {
                    filePath = String(line.dropFirst("*** Delete File: ".count))
                }
            }

            if line.hasPrefix("+"), !line.hasPrefix("+++") {
                added += 1
            } else if line.hasPrefix("-"), !line.hasPrefix("---") {
                removed += 1
            }
        }

        return [
            "target_file": filePath,
            "__old_lines": removed,
            "__new_lines": added,
        ]
    }

    private func compactToolInput(name: String, input: [String: Any]) -> [String: Any] {
        var compacted: [String: Any] = [:]

        if let filePath = input["file_path"] as? String { compacted["file_path"] = filePath }
        if let targetFile = input["target_file"] as? String { compacted["target_file"] = targetFile }
        if let skill = input["skill"] as? String { compacted["skill"] = skill }

        if let oldLines = input["__old_lines"] as? Int { compacted["__old_lines"] = oldLines }
        if let newLines = input["__new_lines"] as? Int { compacted["__new_lines"] = newLines }
        if let contentLines = input["__content_lines"] as? Int { compacted["__content_lines"] = contentLines }

        if name == "Write" {
            let content = input["content"] as? String ?? ""
            compacted["__content_lines"] = fastLineCount(content)
        } else if name == "Edit" {
            if compacted["__old_lines"] == nil || compacted["__new_lines"] == nil {
                let oldString = input["old_string"] as? String ?? ""
                var newString = input["new_string"] as? String ?? ""
                if oldString.isEmpty && newString.isEmpty {
                    newString = input["code_edit"] as? String ?? ""
                }
                compacted["__old_lines"] = fastLineCount(oldString)
                compacted["__new_lines"] = fastLineCount(newString)
            }
        }

        if let cmd = input["cmd"] as? String, !cmd.isEmpty {
            compacted["cmd"] = truncate(cmd, maxChars: Self.maxSmallInputChars)
        }
        if let query = input["query"] as? String, !query.isEmpty {
            compacted["query"] = truncate(query, maxChars: Self.maxSmallInputChars)
        }
        if let q = input["q"] as? String, !q.isEmpty {
            compacted["q"] = truncate(q, maxChars: Self.maxSmallInputChars)
        }

        return compacted
    }

    private func fastLineCount(_ text: String) -> Int {
        let trimmed = text.trimmingCharacters(in: .newlines)
        guard !trimmed.isEmpty else { return 0 }
        var count = 1
        for b in trimmed.utf8 where b == 10 { // '\n'
            count += 1
        }
        return count
    }

    private func truncate(_ text: String, maxChars: Int) -> String {
        guard text.count > maxChars else { return text }
        return String(text.prefix(maxChars))
    }
}

private extension Message {
    /// 没写明模型的，用这个会话里唯一出现过的那个。
    func named(_ fallback: String) -> Message {
        guard (model ?? "").isEmpty, tokenUsage != nil || !toolCalls.isEmpty || !content.isEmpty else { return self }
        return Message(
            role: role, content: content, model: fallback, timestamp: timestamp, toolCalls: toolCalls,
            toolResultInfos: toolResultInfos, tokenUsage: tokenUsage, isToolResult: isToolResult,
            isMeta: isMeta, messageId: messageId
        )
    }
}

enum CodexTimestamp {
    /// 记录里几乎都是 2026-05-01T01:02:03.456Z 这种定长写法，直接算比 ISO8601DateFormatter 快一个数量级；
    /// 别的写法交给系统解析。
    static func parse(_ text: String) -> Date? {
        fixed(text) ?? precise.date(from: text) ?? plain.date(from: text)
    }

    private static func fixed(_ text: String) -> Date? {
        let b = Array(text.utf8)
        guard b.count == 24, b[4] == 45, b[7] == 45, b[10] == 84, b[13] == 58, b[16] == 58, b[19] == 46, b[23] == 90
        else { return nil }
        func number(_ range: Range<Int>) -> Int? {
            var value = 0
            for i in range {
                guard (48...57).contains(b[i]) else { return nil }
                value = value * 10 + Int(b[i] - 48)
            }
            return value
        }
        guard let year = number(0..<4), let month = number(5..<7), let day = number(8..<10),
              let hour = number(11..<13), let minute = number(14..<16), let second = number(17..<19),
              let millis = number(20..<23), (1...12).contains(month), (1...31).contains(day),
              hour < 24, minute < 60, second < 60 else { return nil }
        // 公历日期换算成 1970 年起的天数（以三月为一年之始）
        let y = month > 2 ? year : year - 1
        let era = y / 400, yearOfEra = y - era * 400
        let dayOfYear = (153 * (month > 2 ? month - 3 : month + 9) + 2) / 5 + day - 1
        let days = era * 146_097 + yearOfEra * 365 + yearOfEra / 4 - yearOfEra / 100 + dayOfYear - 719_468
        return Date(timeIntervalSince1970: Double(days * 86_400 + hour * 3600 + minute * 60 + second) + Double(millis) / 1000)
    }

    private static let precise = formatter([.withInternetDateTime, .withFractionalSeconds])
    private static let plain = formatter([.withInternetDateTime])

    private static func formatter(_ options: ISO8601DateFormatter.Options) -> ISO8601DateFormatter {
        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = options
        return formatter
    }
}
