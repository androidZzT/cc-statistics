// Run with: python3 tests/run_swift_app_tests.py
// Codex 归档：两个目录、两种格式、跨文件去重、读过的归档不重读。只用自造的假数据。
import Foundation

@MainActor
enum CodexArchiveTests {
    static func run() async throws {
        let root = FileManager.default.temporaryDirectory
            .appendingPathComponent(UUID().uuidString).appendingPathComponent(".codex")
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root.deletingLastPathComponent()) }
        CodexArchiveStore.directory = root.deletingLastPathComponent().appendingPathComponent("cache")

        try testUsefulLines()
        try testFindingFiles(root.appendingPathComponent("find"))
        try testUnreadArchives(root.appendingPathComponent("unread"))
        testLedger()
        guard CodexArchive.zstdPath != nil else {
            print("Codex archives: no zstd on this machine, skipped decoding checks")
            return
        }
        try testFamily(root.appendingPathComponent("family"))
        try testArchivesAreRemembered(root.appendingPathComponent("remember"))
        try testOneBrokenArchiveDoesNotSpoilTheBatch(root.appendingPathComponent("batch"))
        try await StatsViewModel.testMovedArchiveIsNotCountedTwice(root.appendingPathComponent("moved"))
        try StatsViewModel.testNewForkWaitsForItsParent(root.appendingPathComponent("late"))
    }

    // MARK: - 假数据

    static func meta(_ id: String, _ cwd: String, parent: String? = nil) -> [String: Any] {
        var payload: [String: Any] = ["id": id, "cwd": cwd]
        payload["parent_thread_id"] = parent
        return ["timestamp": "2026-05-01T00:00:00.000Z", "type": "session_meta", "payload": payload]
    }

    static func turn(_ model: String) -> [String: Any] {
        ["timestamp": "2026-05-01T00:00:01.000Z", "type": "turn_context", "payload": ["model": model]]
    }

    static func said(_ text: String, _ time: String) -> [String: Any] {
        ["timestamp": time, "type": "event_msg", "payload": ["type": "user_message", "message": text]]
    }

    /// input 里已经含 cached。
    static func call(_ time: String, total: Int, input: Int, cached: Int, output: Int) -> [String: Any] {
        let last = ["input_tokens": input, "cached_input_tokens": cached, "output_tokens": output,
                    "reasoning_output_tokens": 0, "total_tokens": input + output]
        let info: [String: Any] = ["total_token_usage": ["total_tokens": total], "last_token_usage": last]
        return ["timestamp": time, "type": "event_msg", "payload": ["type": "token_count", "info": info]]
    }

    @discardableResult
    static func write(_ home: URL, _ name: String, _ rows: [[String: Any]], packed: Bool = false,
                      folder: String = "sessions/2026/05/01") throws -> String {
        let directory = home.appendingPathComponent(folder)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        var text = Data()
        for row in rows { text += try JSONSerialization.data(withJSONObject: row) + Data([10]) }
        let file = directory.appendingPathComponent("rollout-2026-05-01T00-00-00-\(name).jsonl" + (packed ? ".zst" : ""))
        try (packed ? ZstdFrames.frame(text) : text).write(to: file)
        return file.path
    }

    static func total(_ session: Session?) -> Int { session?.usage.reduce(0) { $0 + $1.tokens.totalTokens } ?? -1 }

    // MARK: - 用例

    static func testUsefulLines() throws {
        func useful(_ text: String) -> Bool { Array(text.utf8).withUnsafeBytes { CodexLine.isUseful($0) } }
        let head = #"{"timestamp":"2026-05-01T00:00:00.000Z","#
        precondition(useful(head + #""type":"event_msg","payload":{"type":"token_count","info":null}}"#))
        precondition(useful(head + #""ordinal":12,"type":"turn_context","payload":{"model":"x"}}"#))
        precondition(!useful(head + #""ordinal":12,"type":"response_item","payload":{"type":"function_call_output","output":""#))
        precondition(!useful(head + #""type":"compacted","payload":{"message":""}}"#))
        precondition(useful(#"{"type":"event_msg","timestamp":"x"}"#), "认不出的写法要老实解析")

        // 一行不管被切成几段，结果都一样；没用的长行不攒在内存里
        let text = head + #""type":"compacted","payload":""# + String(repeating: "x", count: 5000) + "\"}\n"
            + head + #""type":"turn_context","payload":{}}"# + "\nlast"
        for size in [1, 7, 600, 100_000] {
            var lines: [String] = []
            var splitter = CodexLineSplitter()
            let bytes = Array(text.utf8)
            for start in stride(from: 0, to: bytes.count, by: size) {
                bytes[start..<min(start + size, bytes.count)].withUnsafeBytes { part in
                    splitter.feed(part) { lines.append(String(decoding: $0, as: UTF8.self)) }
                }
            }
            splitter.finish { lines.append(String(decoding: $0, as: UTF8.self)) }
            precondition(lines == [head + #""type":"turn_context","payload":{}}"#, "last"], "切成 \(size) 字节时不对")
        }
        print("Codex lines: irrelevant rows are skipped at any chunk size")
    }

    static func testFindingFiles(_ home: URL) throws {
        let live = try write(home, "a", [meta("a", "/work/app")])
        try write(home, "a", [meta("a", "/work/app")], packed: true)
        try write(home, "a", [meta("a", "/work/app")], packed: true, folder: "archived_sessions")
        let archived = try write(home, "b", [meta("b", "/work/app")], folder: "archived_sessions")
        let packed = try write(home, "c", [meta("c", "/work/app")], packed: true)
        precondition(Set(CodexArchive.files(in: home.path)) == [live, archived, packed], "两个目录两种格式都要，同一个会话只算一次")
        print("Codex files: both folders and formats are found, twins count once")
    }

    static func testUnreadArchives(_ home: URL) throws {
        let live = try write(home, "a", [meta("a", "/work/app")])
        try write(home, "b", [meta("b", "/work/app")], packed: true)
        let candidates = CodexArchive.zstdCandidates
        defer { CodexArchive.zstdCandidates = candidates }
        CodexArchive.zstdCandidates = ["/nonexistent/zstd"]
        precondition(CodexArchive.unreadCount(in: home.path) == 1)
        precondition(CodexParser(codexHome: home.path).allSessionFilePaths() == [live])
        precondition(L10n.unreadArchives(1).contains("1"))
        print("Codex archives: unreadable archives are reported instead of silently dropped")
    }

    static func testLedger() {
        func use(_ key: UInt64, _ time: Double, _ tokens: Int) -> UsageEvent {
            UsageEvent(key: UsageKey(high: key, low: 0), time: Date(timeIntervalSince1970: time), model: "gpt-6-sol",
                       tokens: TokenDetail(inputTokens: tokens))
        }
        let parent = Session(filePath: "/p", messages: [], projectPath: nil, usage: [use(1, 10, 100), use(2, 20, 200)])
        let fork = Session(filePath: "/f", messages: [], projectPath: nil, usage: [use(1, 50, 100), use(2, 50, 200), use(3, 60, 7)])
        for order in [[parent, fork], [fork, parent]] {
            let settled = Dictionary(uniqueKeysWithValues: CodexLedger.settle(order).map { ($0.filePath, total($0)) })
            precondition(settled == ["/p": 300, "/f": 7], "抄来的用量归最早的会话，和顺序无关")
        }
        print("Codex ledger: copied usage stays with the earliest session")
    }

    static func testFamily(_ home: URL) throws {
        let one = call("2026-05-01T01:00:00.000Z", total: 110, input: 100, cached: 40, output: 10)
        let two = call("2026-05-01T01:05:00.000Z", total: 330, input: 200, cached: 80, output: 20)
        func copied(_ row: [String: Any]) -> [String: Any] {
            row.merging(["timestamp": "2026-05-02T09:00:00.000Z"]) { $1 }
        }
        let parent = try write(home, "parent", [
            meta("parent", "/work/app"), turn("gpt-6-sol"), said("好", "2026-05-01T00:59:00.000Z"), one, one, two,
        ], packed: true, folder: "archived_sessions")
        let agent = try write(home, "agent", [
            meta("agent", "/work/app", parent: "parent"), meta("parent", "/work/other"), turn("gpt-6-luna"),
            copied(one), copied(two), call("2026-05-02T09:10:00.000Z", total: 770, input: 400, cached: 0, output: 40),
        ], packed: true)
        let other = try write(home, "other", [meta("other", "/work/other")])

        let parser = CodexParser(codexHome: home.path)
        let sessions = parser.parseSessionFiles([parent, agent, other], compact: false)
        precondition(sessions.map(\.filePath) == [parent, agent, other], "一批压缩文件的边界要分得清")
        precondition(sessions.map(total) == [330, 770, 0], "单个文件里重复写的只算一次")
        precondition(sessions[1].projectPath == "/work/app", "第二条 session_meta 是抄来的")
        precondition(CodexLedger.settle(sessions).map(total) == [330, 440, 0])
        precondition(sessions[0].messages.map(\.content) == ["好"])
        precondition(sessions[0].usage[0].tokens == TokenDetail(inputTokens: 60, outputTokens: 10, cacheReadInputTokens: 40))
        precondition(sessions[1].usage[2].model == "gpt-6-luna")

        let projects = Dictionary(uniqueKeysWithValues: parser.findAllProjects().map { ($0.path, $0.sessionCount) })
        precondition(projects == ["/work/app": 2, "/work/other": 1])
        precondition(Set(parser.sessionFilePaths(forProject: "/work/app")) == [parent, agent])
        precondition(CodexHeads.shared.relatives(of: [agent], among: [parent, agent, other]) == [parent])
        print("Codex families: archives decode in one batch, copies and project heads are recognized")
    }

    static func testArchivesAreRemembered(_ home: URL) throws {
        let rows = [meta("a", "/work/app"), turn("gpt-6-sol"), said("好", "2026-05-01T00:59:00.000Z"),
                    call("2026-05-01T01:00:00.000Z", total: 110, input: 100, cached: 40, output: 10)]
        let path = try write(home, "a", rows, packed: true)
        let parser = CodexParser(codexHome: home.path)
        let first = parser.parseSessionFiles([path], compact: true)
        precondition(CodexArchiveStore.holds(path))
        let candidates = CodexArchive.zstdCandidates
        CodexArchive.zstdCandidates = ["/nonexistent/zstd"]  // 读得出来就说明没有再解一遍
        let again = parser.parseSessionFiles([path], compact: true)
        CodexArchive.zstdCandidates = candidates
        precondition(again.count == 1 && again[0].usage == first[0].usage && again[0].projectPath == "/work/app")
        precondition(again[0].messages.map(\.role) == ["user"] && again[0].messages[0].timestamp == first[0].messages[0].timestamp)
        precondition(again[0].messages[0].content.isEmpty, "对话内容不写进缓存")

        let grown = rows + [call("2026-05-01T02:00:00.000Z", total: 220, input: 100, cached: 0, output: 10)]
        try write(home, "a", grown, packed: true)
        precondition(!CodexArchiveStore.holds(path), "文件变了，旧结果就不能用")
        precondition(total(parser.parseSessionFiles([path], compact: true).first) == 220)

        var broken = try Data(contentsOf: URL(fileURLWithPath: path))
        broken.removeLast(30)
        try broken.write(to: URL(fileURLWithPath: path))
        _ = parser.parseSessionFiles([path], compact: true)
        precondition(!CodexArchiveStore.holds(path), "没读完整的不能当成最终结果记下来")
        print("Codex archives: finished archives are remembered, changed or broken ones are not")
    }

    static func testOneBrokenArchiveDoesNotSpoilTheBatch(_ home: URL) throws {
        let paths = try (0..<9).map { index in
            try write(home, "s\(index)", [
                meta("s\(index)", "/work/app"),
                call("2026-05-01T01:00:00.000Z", total: index + 1, input: index + 1, cached: 0, output: 0),
            ], packed: true)
        }
        var broken = try Data(contentsOf: URL(fileURLWithPath: paths[1]))
        broken[7] = 0xFF  // 第一块的块头就坏了
        try broken.write(to: URL(fileURLWithPath: paths[1]))

        let good = paths.filter { $0 != paths[1] }
        var seen: [Int] = []
        CodexRolloutReader.readBeginnings(paths) { index, _ in seen.append(index); return false }
        precondition(seen == [0] + Array(2..<9), "坏的那个后面的开头也要读到")
        let sessions = CodexParser(codexHome: home.path).parseSessionFiles(paths, compact: true)
        precondition(sessions.filter { $0.filePath != paths[1] }.map(total) == [1] + Array(3...9))
        precondition(good.allSatisfy(CodexArchiveStore.holds), "一批里坏一个，其余的照样记住")
        precondition(!CodexArchiveStore.holds(paths[1]))
        print("Codex archives: one broken archive does not spoil its batch")
    }
}

extension StatsViewModel {
    /// 开着的时候新冒出一个分叉，父会话还没轮到读：得一起读，不然抄来的老用量会算成今天的。
    static func testNewForkWaitsForItsParent(_ home: URL) throws {
        let old = CodexArchiveTests.call("2026-05-01T01:00:00.000Z", total: 110, input: 100, cached: 40, output: 10)
        let parent = try CodexArchiveTests.write(home, "parent", [CodexArchiveTests.meta("parent", "/work/app"), old], packed: true)
        let other = try CodexArchiveTests.write(home, "other", [CodexArchiveTests.meta("other", "/work/app"), old], packed: true)
        let fork = try CodexArchiveTests.write(home, "fork", [
            CodexArchiveTests.meta("fork", "/work/app", parent: "parent"),
            old.merging(["timestamp": "2026-05-09T01:00:00.000Z"]) { $1 },
        ])
        let toRead = withPendingKin([fork], pending: [parent, other])
        precondition(toRead == [fork, parent])
        let sessions = CodexParser(codexHome: home.path).parseSessionFiles(toRead, compact: true)
        let settled = Dictionary(uniqueKeysWithValues: CodexLedger.settle(sessions).map { ($0.filePath, CodexArchiveTests.total($0)) })
        precondition(settled == [parent: 110, fork: 0])
        print("Codex families: a fork that appears later is read together with its parent")
    }

    /// 会话写完后从 .jsonl 变成 .jsonl.zst：旧路径要撤掉，不能一个会话算两遍。
    static func testMovedArchiveIsNotCountedTwice(_ home: URL) async throws {
        let rows = [CodexArchiveTests.meta("a", "/work/app"),
                    CodexArchiveTests.call("2026-05-01T01:00:00.000Z", total: 110, input: 100, cached: 40, output: 10)]
        let live = try CodexArchiveTests.write(home, "a", rows)
        let packed = try CodexArchiveTests.write(home, "a", rows, packed: true)
        precondition(disappearedFiles(from: [live, "/tmp/.claude/x.jsonl"], now: [packed]) == [live])
        print("Codex archives: a session that gets compressed replaces its old copy")
    }
}
