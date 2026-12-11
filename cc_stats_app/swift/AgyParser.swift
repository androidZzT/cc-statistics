import CoreFoundation
import Foundation
import SQLite3

final class AgyParser {
    private static let transcriptNames = ["transcript_full.jsonl", "transcript.jsonl"]
    static let unassignedProject = "Antigravity CLI"
    private let home: URL
    private let fileManager = FileManager.default
    private lazy var projectsByID = readProjects()
    private let fractionalFormatter = ISO8601DateFormatter()
    private let timestampFormatter = ISO8601DateFormatter()

    init() {
        let customHome = ProcessInfo.processInfo.environment["CC_STATS_AGY_HOME"]?
            .trimmingCharacters(in: .whitespacesAndNewlines)
        if let customHome, !customHome.isEmpty {
            home = URL(fileURLWithPath: (customHome as NSString).expandingTildeInPath)
        } else {
            home = FileManager.default.homeDirectoryForCurrentUser
                .appendingPathComponent(".gemini/antigravity-cli")
        }
        fractionalFormatter.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    }

    static func conversationID(for path: String) -> String? {
        let parts = (path as NSString).pathComponents
        guard parts.count >= 5,
              transcriptNames.contains(parts[parts.count - 1]),
              parts[parts.count - 2] == "logs",
              parts[parts.count - 3] == ".system_generated",
              parts[parts.count - 5] == "brain" else { return nil }
        return parts[parts.count - 4]
    }

    func allSessionFilePaths(for project: String? = nil) -> [String] {
        let brain = home.appendingPathComponent("brain")
        let ids = (try? fileManager.contentsOfDirectory(atPath: brain.path)) ?? []
        return ids.compactMap { id in
            if let project, projectPath(for: id) != project { return nil }
            let logs = brain.appendingPathComponent(id).appendingPathComponent(".system_generated/logs")
            for name in Self.transcriptNames {
                let url = logs.appendingPathComponent(name)
                if (try? url.resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true {
                    return url.path
                }
            }
            return nil
        }
    }

    func findAllProjects() -> [ProjectInfo] {
        var groups: [String: (count: Int, modified: Date)] = [:]
        for path in allSessionFilePaths() {
            guard let id = Self.conversationID(for: path),
                  let attrs = try? fileManager.attributesOfItem(atPath: path),
                  let modified = attrs[.modificationDate] as? Date,
                  !readMessages(atPath: path, firstOnly: true).isEmpty else { continue }
            let project = projectPath(for: id)
            let group = groups[project] ?? (0, .distantPast)
            groups[project] = (group.count + 1, max(group.modified, modified))
        }
        return groups.map { path, group in
            ProjectInfo(name: (path as NSString).lastPathComponent, path: path,
                        sessionCount: group.count, lastActive: group.modified)
        }.sorted { ($0.lastActive ?? .distantPast) > ($1.lastActive ?? .distantPast) }
    }

    private func projectPath(for id: String) -> String {
        projectsByID[id] ?? Self.unassignedProject
    }

    private func readProjects() -> [String: String] {
        let dbURL = home.appendingPathComponent("conversation_summaries.db")
        let cacheURL = home.appendingPathComponent("cache/last_conversations.json")
        var projects: [String: String] = [:]
        var db: OpaquePointer?
        let result = sqlite3_open_v2(dbURL.path, &db, SQLITE_OPEN_READONLY, nil)
        defer { sqlite3_close(db) }

        if result == SQLITE_OK {
            sqlite3_busy_timeout(db, 200)
            var stmt: OpaquePointer?
            defer { sqlite3_finalize(stmt) }
            if sqlite3_prepare_v2(db, "SELECT conversation_id, workspace_uris FROM conversation_summaries",
                                  -1, &stmt, nil) == SQLITE_OK {
                while sqlite3_step(stmt) == SQLITE_ROW {
                    guard let id = sqlite3_column_text(stmt, 0),
                          let uris = sqlite3_column_text(stmt, 1),
                          let values = try? JSONSerialization.jsonObject(
                            with: Data(String(cString: uris).utf8)) as? [Any] else { continue }
                    for value in values {
                        guard let uri = value as? String, uri.hasPrefix("file:///"),
                              let url = URL(string: uri) else { continue }
                        projects[String(cString: id)] = url.standardizedFileURL.path
                        break
                    }
                }
            }
        }

        if let data = try? Data(contentsOf: cacheURL),
           let recent = try? JSONSerialization.jsonObject(with: data) as? [String: Any] {
            for (path, value) in recent where (path as NSString).isAbsolutePath {
                guard let id = value as? String, projects[id] == nil else { continue }
                projects[id] = path
            }
        }
        return projects
    }

    func parseSessionFile(atPath path: String) -> Session? {
        guard let id = Self.conversationID(for: path) else { return nil }
        let messages = readMessages(atPath: path)
        guard !messages.isEmpty else { return nil }
        return Session(filePath: path, messages: messages, projectPath: projectPath(for: id))
    }

    private func readMessages(atPath path: String, firstOnly: Bool = false) -> [Message] {
        var messages: [Message] = []
        JSONLLineReader.forEachLine(in: path) { line in
            guard let record = try? JSONSerialization.jsonObject(with: Data(line.utf8)) as? [String: Any],
                  let kind = record["type"] as? String,
                  let created = record["created_at"] as? String,
                  let date = fractionalFormatter.date(from: created) ?? timestampFormatter.date(from: created)
            else { return true }

            let content = record["content"] as? String ?? ""
            if kind == "USER_INPUT", record["source"] as? String == "USER_EXPLICIT" {
                messages.append(Message(role: "user", content: content, timestamp: date))
            } else if (kind == "PLANNER_RESPONSE" || kind == "CHECKPOINT"), record["status"] as? String == "DONE" {
                let detail = TokenDetail(
                    inputTokens: Self.tokenCount(record["input_tokens"]),
                    outputTokens: Self.tokenCount(record["output_tokens"]),
                    cacheReadInputTokens: Self.tokenCount(record["cache_read_tokens"])
                )
                let hasUsage = detail.inputTokens > 0 || detail.outputTokens > 0 || detail.cacheReadInputTokens > 0
                if kind == "CHECKPOINT", !hasUsage { return true }
                let model = record["model"] as? String ?? ""
                messages.append(Message(
                    role: "assistant", content: content, model: model.isEmpty ? "agy-unknown" : model,
                    timestamp: date, toolCalls: Self.toolCalls(record["tool_calls"], at: date),
                    tokenUsage: hasUsage ? detail : nil
                ))
            }
            return !firstOnly || messages.isEmpty
        }
        return messages
    }

    private static func tokenCount(_ raw: Any?) -> Int {
        guard let number = raw as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID(),
              let value = Int(number.stringValue), (0...Int(Int32.max)).contains(value) else { return 0 }
        return value
    }

    private static func toolCalls(_ raw: Any?, at date: Date) -> [ToolCall] {
        (raw as? [Any] ?? []).compactMap { value in
            guard let call = value as? [String: Any], let name = call["name"] as? String,
                  !name.isEmpty else { return nil }
            var args = call["args"] as? [String: Any] ?? [:]
            if let encoded = call["args"] as? String,
               let decoded = try? JSONSerialization.jsonObject(with: Data(encoded.utf8)) as? [String: Any] {
                args = decoded
            }
            if let path = args["Path"] as? String, !path.isEmpty {
                if name == "write_file" {
                    return ToolCall(name: "Write", timestamp: date, input: [
                        "file_path": path, "content": args["Content"] as? String ?? "",
                    ])
                }
                if name == "edit_file" {
                    let edits = args["Edits"] as? [Any] ?? [args]
                    let editsByField = edits.compactMap { $0 as? [String: Any] }
                    return ToolCall(name: "Edit", timestamp: date, input: [
                        "file_path": path,
                        "old_string": editsByField.compactMap { $0["Target"] as? String }.filter { !$0.isEmpty }.joined(separator: "\n"),
                        "new_string": editsByField.compactMap { $0["Replacement"] as? String }.filter { !$0.isEmpty }.joined(separator: "\n"),
                    ])
                }
            }
            return ToolCall(name: name, timestamp: date, input: args)
        }
    }
}
