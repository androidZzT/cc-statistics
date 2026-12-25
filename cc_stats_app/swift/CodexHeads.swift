import Foundation

/// 一个会话是谁、属于哪个项目。只看文件开头就知道，不用读完整段对话。
struct CodexHead: Codable, Equatable {
    let stamp: FileStamp
    var session = ""
    var project: String?
    var relatives: [String] = []  // 父会话、分叉来源

    var modified: Date { Date(timeIntervalSinceReferenceDate: stamp.modified) }
}

/// 几千个文件的开头只看一次：内存里记着，也存一份到缓存目录，下次启动直接用。
final class CodexHeads {
    static let shared = CodexHeads()
    private static let batchSize = 128

    private let lock = NSLock()
    private var known: [String: CodexHead] = [:]
    private var loadedFrom: URL?

    func heads(of paths: [String]) -> [String: CodexHead] {
        lock.lock()
        defer { lock.unlock() }
        loadIfNeeded()
        let stamps = Dictionary(uniqueKeysWithValues: paths.compactMap { path in FileStamp(path).map { (path, $0) } })
        let missing = paths.filter { stamps[$0] != nil && known[$0]?.stamp != stamps[$0] }
        for start in stride(from: 0, to: missing.count, by: Self.batchSize) {
            if Task.isCancelled { break }
            let batch = Array(missing[start..<min(start + Self.batchSize, missing.count)])
            known.merge(Self.read(batch, stamps)) { $1 }
        }
        if !missing.isEmpty { save() }
        return known.filter { stamps[$0.key] != nil }
    }

    /// 可能和这些会话抄过同一段历史的其他文件：父会话、分叉，以及它们的分叉。
    func relatives(of paths: [String], among everyone: [String]) -> [String] {
        let chosen = Set(paths)
        guard everyone.contains(where: { !chosen.contains($0) }) else { return [] }
        let families = families(of: Array(chosen.union(everyone)))
        let wanted = Set(chosen.compactMap { families[$0] })
        return everyone.filter { path in !chosen.contains(path) && families[path].map(wanted.contains) ?? false }
    }

    /// 每个文件属于哪一家：互为父子、分叉的会话是一家。认不出是谁的不在结果里。
    func families(of paths: [String]) -> [String: String] {
        let heads = heads(of: paths).filter { !$0.value.session.isEmpty }
        var leaders: [String: String] = [:]
        func leader(_ name: String) -> String {
            var name = name
            while let above = leaders[name], above != name {
                leaders[name] = leaders[above] ?? above
                name = above
            }
            return name
        }
        for head in heads.values {
            for relative in head.relatives { leaders[leader(relative)] = leader(head.session) }
        }
        return heads.mapValues { leader($0.session) }
    }

    // MARK: - 读开头

    private static func read(_ paths: [String], _ stamps: [String: FileStamp]) -> [String: CodexHead] {
        var found: [String: CodexHead] = [:]
        func keep(_ path: String, _ record: [String: Any]) {
            guard found[path] == nil, let stamp = stamps[path] else { return }
            found[path] = head(record, stamp)
        }
        let packed = paths.filter(CodexArchive.isPacked)
        if !packed.isEmpty {
            CodexRolloutReader.readBeginnings(packed) { index, record in
                guard packed.indices.contains(index) else { return false }
                keep(packed[index], record)
                return found[packed[index]] == nil
            }
        }
        // 没压缩的，和首行长得一块装不下的：读到会话信息就停
        for path in paths where found[path] == nil && !Task.isCancelled {
            var linesLeft = 200
            CodexRolloutReader.read([path]) { _, record in
                keep(path, record)
                linesLeft -= 1
                return found[path] == nil && linesLeft > 0
            }
            if found[path] == nil, !Task.isCancelled, let stamp = stamps[path] { found[path] = CodexHead(stamp: stamp) }
        }
        return found
    }

    private static func head(_ record: [String: Any], _ stamp: FileStamp) -> CodexHead? {
        guard record["type"] as? String == "session_meta" else { return nil }
        let payload = record["payload"] as? [String: Any] ?? record["meta"] as? [String: Any] ?? record
        let session = payload["id"] as? String ?? ""
        let links = ["forked_from_id", "parent_thread_id", "session_id"].compactMap { payload[$0] as? String }
        return CodexHead(stamp: stamp, session: session, project: payload["cwd"] as? String,
                         relatives: links.filter { !$0.isEmpty && $0 != session })
    }

    // MARK: - 存到缓存目录

    private func loadIfNeeded() {
        let file = CodexArchiveStore.directory.appendingPathComponent("heads.plist")
        guard loadedFrom != file else { return }
        loadedFrom = file
        known = (try? PropertyListDecoder().decode([String: CodexHead].self, from: Data(contentsOf: file))) ?? [:]
    }

    /// 缓存写不进去也不影响结果，下次启动再看一遍就是。
    private func save() {
        guard let loadedFrom else { return }
        let encoder = PropertyListEncoder()
        encoder.outputFormat = .binary
        guard let data = try? encoder.encode(known) else { return }
        CodexArchiveStore.write(data, to: loadedFrom)
    }
}
