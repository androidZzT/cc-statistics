import CryptoKit
import Foundation

/// 同一次用量不管被抄到哪个文件，key 都一样：累计用量加这次用量，和命令行版同一个口径。
struct UsageKey: Hashable {
    let high: UInt64
    let low: UInt64
}

/// 一次模型调用的用量。不是一条消息：算 token，不算活动时间。
struct UsageEvent: Equatable {
    let key: UsageKey
    let time: Date
    let model: String
    let tokens: TokenDetail
}

enum CodexUsage {
    private static let fields = [
        "input_tokens", "cached_input_tokens", "cache_write_input_tokens",
        "output_tokens", "reasoning_output_tokens", "total_tokens",
    ]
    private static let mostTokens = 1_000_000_000.0  // 单次调用不可能更多，再大就是坏数据

    /// 外部数据里的 token 数；不是合理数字就当 0。
    static func count(_ raw: Any?) -> Int {
        guard let number = raw as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID() else { return 0 }
        let value = number.doubleValue
        return value > 0 && value <= mostTokens ? Int(value) : 0
    }

    /// Codex 的 input_tokens 已经含了缓存读和缓存写。
    static func detail(_ last: [String: Any]) -> TokenDetail? {
        let prompt = count(last["input_tokens"])
        let cached = min(count(last["cached_input_tokens"]), prompt)
        let written = min(count(last["cache_write_input_tokens"]), prompt - cached)
        let detail = TokenDetail(
            inputTokens: prompt - cached - written, outputTokens: count(last["output_tokens"]),
            cacheCreationInputTokens: written, cacheReadInputTokens: cached
        )
        return detail.totalTokens > 0 ? detail : nil
    }

    static func key(total: [String: Any]?, last: [String: Any], timestamp: String) -> UsageKey {
        func values(_ usage: [String: Any]) -> [String] {
            fields.map { (usage[$0] as? NSNumber)?.stringValue ?? "-" }
        }
        let soFar = total.flatMap { $0.isEmpty ? nil : values($0) } ?? [timestamp]
        let digest = Insecure.MD5.hash(data: Data((soFar + values(last)).joined(separator: ",").utf8))
        return digest.withUnsafeBytes {
            UsageKey(high: $0.loadUnaligned(fromByteOffset: 0, as: UInt64.self),
                     low: $0.loadUnaligned(fromByteOffset: 8, as: UInt64.self))
        }
    }
}

/// 子 agent 和分叉会话会把父会话的用量抄一遍。同一次用量归最早的那个会话，其余的不算。
enum CodexLedger {
    private struct Claim {
        let time: Date
        let path: String

        func isBefore(_ other: Claim) -> Bool {
            time == other.time ? path < other.path : time < other.time
        }
    }

    static func settle(_ sessions: [Session]) -> [Session] {
        var owners: [UsageKey: Claim] = [:]
        owners.reserveCapacity(sessions.reduce(0) { $0 + $1.usage.count })
        for session in sessions {
            for event in session.usage {
                let claim = Claim(time: event.time, path: session.filePath)
                if let owner = owners[event.key], !claim.isBefore(owner) { continue }
                owners[event.key] = claim
            }
        }
        return sessions.map { session in
            let own = session.usage.filter { owners[$0.key]?.path == session.filePath }
            return own.count == session.usage.count ? session : session.with(usage: own)
        }
    }
}
