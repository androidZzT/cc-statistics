import Foundation

/// Codex 的记录文件在哪、本机读不读得了。
/// 旧会话会被 Codex 压成 .jsonl.zst，或者挪进 archived_sessions，两个目录、两种格式都算。
enum CodexArchive {
    private static let folders = ["sessions", "archived_sessions"]
    private static let packedSuffix = ".jsonl.zst"
    private static let suffixes = [".jsonl", packedSuffix]

    /// 系统框架解不了 zstd（Compression 只有 LZFSE、LZ4、LZMA、zlib、Brotli、LZBITMAP），用本机装的命令。
    /// 只认这几个绝对路径，不查 PATH，也不经过 shell。
    static var zstdCandidates = ["/opt/homebrew/bin/zstd", "/usr/local/bin/zstd", "/opt/local/bin/zstd", "/usr/bin/zstd"]

    static var zstdPath: String? {
        zstdCandidates.first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    static func isRollout(_ path: String) -> Bool {
        let name = (path as NSString).lastPathComponent
        return name.hasPrefix("rollout-") && suffixes.contains { name.hasSuffix($0) }
    }

    static func name(of path: String) -> String {
        let file = (path as NSString).lastPathComponent
        return suffixes.first { file.hasSuffix($0) }.map { String(file.dropLast($0.count)) } ?? file
    }

    static func isPacked(_ path: String) -> Bool { path.hasSuffix(packedSuffix) }

    /// 写完就不再变的会话，读过一次可以一直记着结果。
    static func isSettled(_ path: String) -> Bool { isPacked(path) || path.contains("/archived_sessions/") }

    /// 同一个会话有好几份时只留一份，优先没压缩的。
    static func files(in home: String) -> [String] {
        var chosen: [String: String] = [:]
        let found = folders.map { rollouts(in: (home as NSString).appendingPathComponent($0)) }
        for suffix in suffixes {
            for path in found.joined() where path.hasSuffix(suffix) {
                let name = name(of: path)
                if chosen[name] == nil { chosen[name] = path }
            }
        }
        return chosen.values.sorted()
    }

    static func readableFiles(in home: String) -> [String] {
        let all = files(in: home)
        return zstdPath == nil ? all.filter { !isPacked($0) } : all
    }

    /// 本机解不了 .zst 时，有几个压缩记录没读到。
    static func unreadCount(in home: String) -> Int {
        zstdPath == nil ? files(in: home).filter(isPacked).count : 0
    }

    static func rollouts(in directory: String) -> [String] {
        guard let names = FileManager.default.enumerator(atPath: directory) else { return [] }
        return names.compactMap { $0 as? String }.filter { $0.contains("rollout-") && isRollout($0) }
            .map { "\(directory)/\($0)" }.sorted()
    }
}

/// 文件的修改时间和大小；没变就当内容没变。
struct FileStamp: Codable, Equatable {
    let modified: Double
    let size: UInt64

    init?(_ path: String) {
        var info = stat()  // 几千个文件要反复看，FileManager 慢十倍
        guard stat(path, &info) == 0 else { return nil }
        modified = Double(info.st_mtimespec.tv_sec) + Double(info.st_mtimespec.tv_nsec) / 1e9
            - Date.timeIntervalBetween1970AndReferenceDate
        size = UInt64(info.st_size)
    }
}
