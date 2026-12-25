import Foundation

// MARK: - Git Stats Result

struct GitStatsResult: Equatable {
    let commits: Int
    let additions: Int
    let deletions: Int

    static let zero = GitStatsResult(commits: 0, additions: 0, deletions: 0)
}

// MARK: - Git Stats Collector

/// Lazily collects git commit statistics by running `git log` in the background.
/// One `git log` per repository covers all of its sessions; commits are then split by each session's time window.
/// Results are cached by session file path to avoid redundant subprocess calls.
final class GitStatsCollector {

    static let shared = GitStatsCollector()

    struct Commit: Equatable {
        let time: Date
        let additions: Int
        let deletions: Int
    }

    private struct Window {
        let key: String
        let start: Date
        let end: Date
    }

    // 几十个仓库排队跑，不能一下子起几十个 git
    private let queue = DispatchQueue(label: "cc-stats.git-collector", qos: .utility)
    private var cache: [String: GitStatsResult] = [:]
    private var inFlight: Set<String> = []
    private let lock = NSLock()

    private init() {}

    // MARK: - Public API

    /// Collect git stats for sessions asynchronously, one repository at a time.
    /// Calls `onProgress` on the main queue after each repository that has commits.
    /// Sessions without a project path, without `.git`, or on error silently count as `.zero`.
    func collect(for sessions: [Session], onProgress: @escaping () -> Void) {
        queue.async { [weak self] in
            guard let self else { return }
            let fresh = self.claim(sessions)
            var windows: [String: [Window]] = [:]
            for session in fresh {
                guard let project = session.projectPath,
                      let start = session.startTime, let end = session.endTime else {
                    self.store([session.filePath: .zero])
                    continue
                }
                // Expand time window by 1 minute on each side to avoid boundary misses
                windows[project, default: []].append(Window(
                    key: session.filePath, start: start.addingTimeInterval(-60), end: end.addingTimeInterval(60)))
            }
            for (project, members) in windows {
                let commits = Self.readCommits(
                    project, from: members.map(\.start).min()!, to: members.map(\.end).max()!)
                let results = members.map { ($0.key, Self.sum(commits, from: $0.start, to: $0.end)) }
                self.store(Dictionary(results, uniquingKeysWith: { $1 }))
                if !commits.isEmpty { DispatchQueue.main.async(execute: onProgress) }
            }
        }
    }

    /// Cached results of these sessions added up.
    func cachedTotal(for sessions: [Session]) -> GitStatsResult {
        lock.lock()
        defer { lock.unlock() }
        return sessions.compactMap { cache[$0.filePath] }.reduce(.zero) {
            GitStatsResult(commits: $0.commits + $1.commits, additions: $0.additions + $1.additions,
                           deletions: $0.deletions + $1.deletions)
        }
    }

    /// Clear all cached results (e.g. on full refresh).
    func clearCache() {
        lock.lock()
        cache.removeAll()
        inFlight.removeAll()
        lock.unlock()
    }

    // MARK: - Internal (visible for testing)

    /// Parse `git log --numstat --format=%x00%ct%n%B%x00` output.
    static func parseGitLogOutput(_ output: String) -> [Commit] {
        // Each commit is \0<time>\n<message>\0 followed by its numstat lines.
        let pieces = output.components(separatedBy: "\0")
        return stride(from: 1, to: pieces.count - 1, by: 2).compactMap { index in
            let seconds = pieces[index].prefix { $0 != "\n" }
            guard let time = TimeInterval(seconds) else { return nil }
            var additions = 0
            var deletions = 0
            for line in pieces[index + 1].split(separator: "\n") {
                let parts = line.split(separator: "\t", omittingEmptySubsequences: false)
                guard parts.count == 3, let added = Int(parts[0]), let removed = Int(parts[1]) else { continue }
                additions += added
                deletions += removed
            }
            return Commit(time: Date(timeIntervalSince1970: time), additions: additions, deletions: deletions)
        }.sorted { $0.time < $1.time }
    }

    /// 两头都含；git 的时间只到秒，边界也按秒比。commits 要按时间排好。
    static func sum(_ commits: [Commit], from start: Date, to end: Date) -> GitStatsResult {
        let first = Date(timeIntervalSince1970: start.timeIntervalSince1970.rounded(.down))
        var low = 0
        var high = commits.count
        while low < high {
            let middle = (low + high) / 2
            if commits[middle].time < first { low = middle + 1 } else { high = middle }
        }
        let inside = commits[low...].prefix { $0.time <= end }
        return GitStatsResult(
            commits: inside.count,
            additions: inside.reduce(0) { $0 + $1.additions },
            deletions: inside.reduce(0) { $0 + $1.deletions }
        )
    }

    // MARK: - Private

    private func claim(_ sessions: [Session]) -> [Session] {
        lock.lock()
        defer { lock.unlock() }
        return sessions.filter { cache[$0.filePath] == nil && inFlight.insert($0.filePath).inserted }
    }

    private func store(_ results: [String: GitStatsResult]) {
        lock.lock()
        cache.merge(results) { $1 }
        inFlight.subtract(results.keys)
        lock.unlock()
    }

    private static func readCommits(_ projectPath: String, from start: Date, to end: Date) -> [Commit] {
        // Check .git exists (regular dir or gitlink file for worktrees)
        let gitPath = (projectPath as NSString).appendingPathComponent(".git")
        guard FileManager.default.fileExists(atPath: gitPath) else { return [] }

        let formatter = ISO8601DateFormatter()
        formatter.formatOptions = [.withInternetDateTime]

        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/git")
        process.arguments = [
            "log",
            "--numstat",
            "--format=%x00%ct%n%B%x00",
            "--since=\(formatter.string(from: start))",
            "--until=\(formatter.string(from: end))",
        ]
        process.currentDirectoryURL = URL(fileURLWithPath: projectPath)
        process.qualityOfService = .background

        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice

        do {
            try process.run()
        } catch {
            return []
        }

        let data = pipe.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        guard process.terminationStatus == 0 else { return [] }
        return parseGitLogOutput(String(decoding: data, as: UTF8.self))
    }
}
