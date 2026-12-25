// Run with: python3 tests/run_swift_app_tests.py
import Foundation

enum GitStatsCollectorTests {
    static func run() {
        func parse(_ output: String) -> [GitStatsCollector.Commit] { GitStatsCollector.parseGitLogOutput(output) }
        func at(_ seconds: Double) -> Date { Date(timeIntervalSince1970: seconds) }

        precondition(parse("").isEmpty && parse("random garbage\nabc\tdef\tfile.txt").isEmpty)
        // 提交说明最后一行很长、说明里像 numstat 的行、二进制文件，都不能算错
        let output = "\0200\nfeat: second\n\n1\t2\tnot-a-file\nCo-Authored-By: Somebody With A Long Name <a@example.com>\0\n\n"
            + "10\t2\tsrc/main.swift\n-\t-\timage.png\n5\t0\tREADME.md\n\0100\nempty first commit\0\n"
        let commits = parse(output)
        precondition(commits == [
            .init(time: at(100), additions: 0, deletions: 0), .init(time: at(200), additions: 15, deletions: 2),
        ])

        func sum(_ start: Double, _ end: Double) -> GitStatsResult {
            GitStatsCollector.sum(commits, from: at(start), to: at(end))
        }
        precondition(sum(0, 300) == GitStatsResult(commits: 2, additions: 15, deletions: 2))
        precondition(sum(100.9, 199) == GitStatsResult(commits: 1, additions: 0, deletions: 0), "git 的时间只到秒")
        precondition(sum(150, 200) == GitStatsResult(commits: 1, additions: 15, deletions: 2), "两头都含")
        precondition(sum(201, 300) == .zero)
        print("Git stats: one log is split by session windows")
    }
}
