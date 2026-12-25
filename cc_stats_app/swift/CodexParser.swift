import Foundation

/// Parses Codex CLI sessions from ~/.codex/ rollout files, live or archived (.jsonl / .jsonl.zst).
/// Respects $CODEX_HOME environment variable for custom session storage paths.
final class CodexParser {

    static let archivesPerProcess = 64
    private let codexHome: String

    init(codexHome: String? = nil) {
        if let custom = codexHome ?? ProcessInfo.processInfo.environment["CODEX_HOME"] {
            self.codexHome = custom
        } else {
            let home = FileManager.default.homeDirectoryForCurrentUser.path
            self.codexHome = (home as NSString).appendingPathComponent(".codex")
        }
    }

    // MARK: - Finding sessions

    func findAllProjects() -> [ProjectInfo] {
        let files = allSessionFilePaths()
        let heads = CodexHeads.shared.heads(of: files)
        let byProject = Dictionary(grouping: files) { heads[$0]?.project ?? "Unknown" }
        return byProject.map { path, members in
            ProjectInfo(
                name: (path as NSString).lastPathComponent,
                path: path,
                sessionCount: members.count,
                lastActive: members.compactMap { heads[$0]?.modified }.max()
            )
        }.sorted { ($0.lastActive ?? .distantPast) > ($1.lastActive ?? .distantPast) }
    }

    /// Every session this machine can read, from both folders and both formats.
    func allSessionFilePaths() -> [String] {
        let files = CodexArchive.readableFiles(in: codexHome)
        // Fallback for older layouts.
        return files.isEmpty ? CodexArchive.rollouts(in: codexHome).filter { !CodexArchive.isPacked($0) } : files
    }

    /// 这个项目的会话，外加项目外和它们互相抄过用量的亲属会话（认出哪些是抄来的要用）。
    func sessionFilePaths(forProject projectPath: String) -> [String] {
        let files = allSessionFilePaths()
        let heads = CodexHeads.shared.heads(of: files)
        let own = files.filter { heads[$0]?.project == projectPath }
        return own + CodexHeads.shared.relatives(of: own, among: files)
    }

    /// 本机解不了 .zst 时，有几个压缩记录没读到。
    func unreadArchiveCount() -> Int { CodexArchive.unreadCount(in: codexHome) }

    // MARK: - Reading sessions

    func parseSessionFile(atPath filePath: String) -> Session? {
        parseSessionFiles([filePath], compact: false).first
    }

    /// 一批一起读，压缩的只起一个 zstd 进程；按给定顺序返回。
    /// compact: 只做统计，不留对话内容；读完整的归档会记住结果，下次不用再读。
    func parseSessionFiles(_ paths: [String], compact: Bool) -> [Session] {
        var found: [String: Session] = [:]
        if compact {
            for path in paths { found[path] = CodexArchiveStore.load(path) }
        }
        let missing = paths.filter { found[$0] == nil }
        let stamps = missing.map(FileStamp.init)  // 读之前取，读的时候文件变了就对不上
        func readGroup(_ group: [Int]) {
            if Task.isCancelled { return }
            let (sessions, whole) = read(group.map { missing[$0] }, compact: compact)
            if !whole, group.count > 1, !Task.isCancelled {  // 有坏的：对半分开再读，别让一个坏的害得整批都记不住
                let half = group.count / 2
                readGroup(Array(group[..<half]))
                readGroup(Array(group[half...]))
                return
            }
            for (index, session) in zip(group, sessions) {
                guard let session else { continue }
                let finished = compact && whole ? stamps[index] : nil
                found[missing[index]] = finished.map { CodexArchiveStore.remember(session, $0) } ?? session
            }
        }
        Self.batches(missing).forEach(readGroup)
        return paths.compactMap { found[$0] }
    }

    /// 压缩的几十个一批，没压缩的单独读，一批坏了不连累太多。
    private static func batches(_ paths: [String]) -> [[Int]] {
        let packed = paths.indices.filter { CodexArchive.isPacked(paths[$0]) }
        let plain = paths.indices.filter { !CodexArchive.isPacked(paths[$0]) }
        return plain.map { [$0] } + stride(from: 0, to: packed.count, by: archivesPerProcess).map {
            Array(packed[$0..<min($0 + archivesPerProcess, packed.count)])
        }
    }

    private func read(_ paths: [String], compact: Bool) -> (sessions: [Session?], whole: Bool) {
        var sessions = [Session?](repeating: nil, count: paths.count)
        var current = 0
        var builder = paths.first.map { CodexSessionBuilder(filePath: $0, keepsText: !compact) }
        let whole = CodexRolloutReader.read(paths) { index, record in
            guard paths.indices.contains(index) else { return false }
            if index != current {
                sessions[current] = builder?.finish()
                current = index
                builder = CodexSessionBuilder(filePath: paths[index], keepsText: !compact)
            }
            autoreleasepool { builder?.add(record) }
            return true
        }
        if !paths.isEmpty { sessions[current] = builder?.finish() }
        return (sessions, whole)
    }
}
