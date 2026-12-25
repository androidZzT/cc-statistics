import Foundation

// MARK: - Cost Estimation

struct ModelPricing {
    let inputPerMillion: Double       // $/M input tokens
    let outputPerMillion: Double      // $/M output tokens
    let cacheReadPerMillion: Double   // $/M cache read tokens
    let cacheCreatePerMillion: Double // $/M cache creation tokens
}

enum CostEstimator {
    // 数据来自 cc_stats/receipt/prices.py 的标准档，两边要一起改（tests/test_pricing_table.py 会比对）
    private static let pricing: [String: ModelPricing] = [
        // Anthropic
        "claude-fable-5-2": ModelPricing(inputPerMillion: 8, outputPerMillion: 40, cacheReadPerMillion: 0.2, cacheCreatePerMillion: 10),
        "claude-mythos-5-2": ModelPricing(inputPerMillion: 8, outputPerMillion: 40, cacheReadPerMillion: 0.2, cacheCreatePerMillion: 10),
        "claude-fable-5-1": ModelPricing(inputPerMillion: 10, outputPerMillion: 50, cacheReadPerMillion: 0.25, cacheCreatePerMillion: 12.5),
        "claude-mythos-5-1": ModelPricing(inputPerMillion: 10, outputPerMillion: 50, cacheReadPerMillion: 0.25, cacheCreatePerMillion: 12.5),
        "claude-fable-5": ModelPricing(inputPerMillion: 10, outputPerMillion: 50, cacheReadPerMillion: 1, cacheCreatePerMillion: 12.5),
        "claude-mythos-5": ModelPricing(inputPerMillion: 10, outputPerMillion: 50, cacheReadPerMillion: 1, cacheCreatePerMillion: 12.5),
        "claude-opus-5-6": ModelPricing(inputPerMillion: 4, outputPerMillion: 20, cacheReadPerMillion: 0.2, cacheCreatePerMillion: 5),
        "claude-opus-5-5": ModelPricing(inputPerMillion: 4, outputPerMillion: 20, cacheReadPerMillion: 0.2, cacheCreatePerMillion: 5),
        "claude-opus-5": ModelPricing(inputPerMillion: 5, outputPerMillion: 25, cacheReadPerMillion: 0.5, cacheCreatePerMillion: 6.25),
        "claude-opus-4-8": ModelPricing(inputPerMillion: 5, outputPerMillion: 25, cacheReadPerMillion: 0.5, cacheCreatePerMillion: 6.25),
        "claude-opus-4-7": ModelPricing(inputPerMillion: 5, outputPerMillion: 25, cacheReadPerMillion: 0.5, cacheCreatePerMillion: 6.25),
        "claude-opus-4-6": ModelPricing(inputPerMillion: 5, outputPerMillion: 25, cacheReadPerMillion: 0.5, cacheCreatePerMillion: 6.25),
        "claude-opus-4-5": ModelPricing(inputPerMillion: 5, outputPerMillion: 25, cacheReadPerMillion: 0.5, cacheCreatePerMillion: 6.25),
        "claude-opus-4-1": ModelPricing(inputPerMillion: 15, outputPerMillion: 75, cacheReadPerMillion: 1.5, cacheCreatePerMillion: 18.75),
        "claude-opus-4": ModelPricing(inputPerMillion: 15, outputPerMillion: 75, cacheReadPerMillion: 1.5, cacheCreatePerMillion: 18.75),
        "claude-sonnet-5-6": ModelPricing(inputPerMillion: 2, outputPerMillion: 10, cacheReadPerMillion: 0.1, cacheCreatePerMillion: 2.5),
        "claude-sonnet-5-5": ModelPricing(inputPerMillion: 2, outputPerMillion: 10, cacheReadPerMillion: 0.1, cacheCreatePerMillion: 2.5),
        "claude-sonnet-5": ModelPricing(inputPerMillion: 2, outputPerMillion: 10, cacheReadPerMillion: 0.2, cacheCreatePerMillion: 2.5),
        "claude-sonnet-4-6": ModelPricing(inputPerMillion: 3, outputPerMillion: 15, cacheReadPerMillion: 0.3, cacheCreatePerMillion: 3.75),
        "claude-sonnet-4-5": ModelPricing(inputPerMillion: 3, outputPerMillion: 15, cacheReadPerMillion: 0.3, cacheCreatePerMillion: 3.75),
        "claude-sonnet-4": ModelPricing(inputPerMillion: 3, outputPerMillion: 15, cacheReadPerMillion: 0.3, cacheCreatePerMillion: 3.75),
        "claude-haiku-5-5": ModelPricing(inputPerMillion: 0.1, outputPerMillion: 0.5, cacheReadPerMillion: 0.01, cacheCreatePerMillion: 0.125),
        "claude-haiku-4-5": ModelPricing(inputPerMillion: 1, outputPerMillion: 5, cacheReadPerMillion: 0.1, cacheCreatePerMillion: 1.25),
        // OpenAI
        "gpt-6.3-astra": ModelPricing(inputPerMillion: 8, outputPerMillion: 40, cacheReadPerMillion: 0.4, cacheCreatePerMillion: 10),
        "gpt-6.2-astra": ModelPricing(inputPerMillion: 8, outputPerMillion: 40, cacheReadPerMillion: 0.4, cacheCreatePerMillion: 10),
        "gpt-6-astra": ModelPricing(inputPerMillion: 10, outputPerMillion: 50, cacheReadPerMillion: 1, cacheCreatePerMillion: 12.5),
        "gpt-6.2-sol": ModelPricing(inputPerMillion: 2, outputPerMillion: 10, cacheReadPerMillion: 0.1, cacheCreatePerMillion: 2.5),
        "gpt-6.1-sol": ModelPricing(inputPerMillion: 2, outputPerMillion: 10, cacheReadPerMillion: 0.1, cacheCreatePerMillion: 2.5),
        "gpt-6-sol": ModelPricing(inputPerMillion: 2, outputPerMillion: 10, cacheReadPerMillion: 0.2, cacheCreatePerMillion: 2.5),
        "gpt-6.1-terra": ModelPricing(inputPerMillion: 1, outputPerMillion: 5, cacheReadPerMillion: 0.05, cacheCreatePerMillion: 1.25),
        "gpt-6-luna": ModelPricing(inputPerMillion: 0.1, outputPerMillion: 0.5, cacheReadPerMillion: 0.01, cacheCreatePerMillion: 0.125),
        "gpt-5.6-sol": ModelPricing(inputPerMillion: 5, outputPerMillion: 30, cacheReadPerMillion: 0.5, cacheCreatePerMillion: 6.25),
        "gpt-5.6-terra": ModelPricing(inputPerMillion: 2, outputPerMillion: 12, cacheReadPerMillion: 0.2, cacheCreatePerMillion: 2.5),
        "gpt-5.6-luna": ModelPricing(inputPerMillion: 0.2, outputPerMillion: 1.2, cacheReadPerMillion: 0.02, cacheCreatePerMillion: 0.25),
        "gpt-5.5": ModelPricing(inputPerMillion: 5, outputPerMillion: 30, cacheReadPerMillion: 0.5, cacheCreatePerMillion: 5),
        "gpt-5.4": ModelPricing(inputPerMillion: 2.5, outputPerMillion: 15, cacheReadPerMillion: 0.25, cacheCreatePerMillion: 2.5),
        "gpt-5.4-mini": ModelPricing(inputPerMillion: 0.75, outputPerMillion: 4.5, cacheReadPerMillion: 0.075, cacheCreatePerMillion: 0.75),
        "gpt-5.4-nano": ModelPricing(inputPerMillion: 0.2, outputPerMillion: 1.25, cacheReadPerMillion: 0.02, cacheCreatePerMillion: 0.2),
        "gpt-5.3-codex": ModelPricing(inputPerMillion: 1.75, outputPerMillion: 14, cacheReadPerMillion: 0.175, cacheCreatePerMillion: 1.75),
        "gpt-5.2-codex": ModelPricing(inputPerMillion: 1.75, outputPerMillion: 14, cacheReadPerMillion: 0.175, cacheCreatePerMillion: 1.75),
        "gpt-5.2": ModelPricing(inputPerMillion: 1.75, outputPerMillion: 14, cacheReadPerMillion: 0.175, cacheCreatePerMillion: 1.75),
        "gpt-5.1-codex-max": ModelPricing(inputPerMillion: 1.25, outputPerMillion: 10, cacheReadPerMillion: 0.125, cacheCreatePerMillion: 1.25),
        "gpt-5.1-codex-mini": ModelPricing(inputPerMillion: 0.25, outputPerMillion: 2, cacheReadPerMillion: 0.025, cacheCreatePerMillion: 0.25),
        "gpt-5.1-codex": ModelPricing(inputPerMillion: 1.25, outputPerMillion: 10, cacheReadPerMillion: 0.125, cacheCreatePerMillion: 1.25),
        "gpt-5.1": ModelPricing(inputPerMillion: 1.25, outputPerMillion: 10, cacheReadPerMillion: 0.125, cacheCreatePerMillion: 1.25),
        "gpt-5-codex": ModelPricing(inputPerMillion: 1.25, outputPerMillion: 10, cacheReadPerMillion: 0.125, cacheCreatePerMillion: 1.25),
        "gpt-5-mini": ModelPricing(inputPerMillion: 0.25, outputPerMillion: 2, cacheReadPerMillion: 0.025, cacheCreatePerMillion: 0.25),
        "gpt-5": ModelPricing(inputPerMillion: 1.25, outputPerMillion: 10, cacheReadPerMillion: 0.125, cacheCreatePerMillion: 1.25),
        "codex-mini": ModelPricing(inputPerMillion: 1.5, outputPerMillion: 6, cacheReadPerMillion: 0.375, cacheCreatePerMillion: 1.5),
        // Google
        "gemini-4-argon": ModelPricing(inputPerMillion: 4, outputPerMillion: 20, cacheReadPerMillion: 0.2, cacheCreatePerMillion: 4),
        "gemini-4-carbon": ModelPricing(inputPerMillion: 4, outputPerMillion: 20, cacheReadPerMillion: 0.2, cacheCreatePerMillion: 4),
        "gemini-4-neon": ModelPricing(inputPerMillion: 3, outputPerMillion: 15, cacheReadPerMillion: 0.15, cacheCreatePerMillion: 3),
        "gemini-4-neon-s": ModelPricing(inputPerMillion: 3, outputPerMillion: 15, cacheReadPerMillion: 0.15, cacheCreatePerMillion: 3),
        "gemini-4-hydrogen": ModelPricing(inputPerMillion: 1.5, outputPerMillion: 7.5, cacheReadPerMillion: 0.075, cacheCreatePerMillion: 1.5),
        "gemini-helium": ModelPricing(inputPerMillion: 1.5, outputPerMillion: 7.5, cacheReadPerMillion: 0.075, cacheCreatePerMillion: 1.5),
        "gemini-3.8-flash": ModelPricing(inputPerMillion: 0.75, outputPerMillion: 3.75, cacheReadPerMillion: 0.075, cacheCreatePerMillion: 0.75),
        "gemini-3.6-flash": ModelPricing(inputPerMillion: 0.75, outputPerMillion: 3.75, cacheReadPerMillion: 0.075, cacheCreatePerMillion: 0.75),
        "gemini-3.5-flash": ModelPricing(inputPerMillion: 1.5, outputPerMillion: 9, cacheReadPerMillion: 0.15, cacheCreatePerMillion: 1.5),
        "gemini-3.5-flash-lite": ModelPricing(inputPerMillion: 0.3, outputPerMillion: 2.5, cacheReadPerMillion: 0.03, cacheCreatePerMillion: 0.3),
        "gemini-3.1-pro": ModelPricing(inputPerMillion: 2, outputPerMillion: 12, cacheReadPerMillion: 0.2, cacheCreatePerMillion: 2),
        "gemini-3.1-flash-lite": ModelPricing(inputPerMillion: 0.25, outputPerMillion: 1.5, cacheReadPerMillion: 0.025, cacheCreatePerMillion: 0.25),
        "gemini-3-flash": ModelPricing(inputPerMillion: 0.5, outputPerMillion: 3, cacheReadPerMillion: 0.05, cacheCreatePerMillion: 0.5),
        "gemini-2.5-pro": ModelPricing(inputPerMillion: 1.25, outputPerMillion: 10, cacheReadPerMillion: 0.125, cacheCreatePerMillion: 1.25),
        "gemini-2.5-flash": ModelPricing(inputPerMillion: 0.3, outputPerMillion: 2.5, cacheReadPerMillion: 0.03, cacheCreatePerMillion: 0.3),
        "gemini-2.5-flash-lite": ModelPricing(inputPerMillion: 0.1, outputPerMillion: 0.4, cacheReadPerMillion: 0.01, cacheCreatePerMillion: 0.1),
        // 历史模型：旧会话还会用到
        "claude-haiku-legacy": ModelPricing(inputPerMillion: 0.8, outputPerMillion: 4, cacheReadPerMillion: 0.08, cacheCreatePerMillion: 1),
        "gpt-5.5-pro": ModelPricing(inputPerMillion: 30, outputPerMillion: 180, cacheReadPerMillion: 30, cacheCreatePerMillion: 30),
        "gpt-5.4-pro": ModelPricing(inputPerMillion: 30, outputPerMillion: 180, cacheReadPerMillion: 30, cacheCreatePerMillion: 30),
        "chat-latest": ModelPricing(inputPerMillion: 5, outputPerMillion: 30, cacheReadPerMillion: 0.5, cacheCreatePerMillion: 5),
        "gpt-5.3-chat-latest": ModelPricing(inputPerMillion: 5, outputPerMillion: 30, cacheReadPerMillion: 0.5, cacheCreatePerMillion: 5),
        "gpt-4o": ModelPricing(inputPerMillion: 2.5, outputPerMillion: 10, cacheReadPerMillion: 1.25, cacheCreatePerMillion: 2.5),
        "gpt-4o-mini": ModelPricing(inputPerMillion: 0.15, outputPerMillion: 0.6, cacheReadPerMillion: 0.075, cacheCreatePerMillion: 0.15),
        "o1": ModelPricing(inputPerMillion: 15, outputPerMillion: 60, cacheReadPerMillion: 7.5, cacheCreatePerMillion: 15),
        "o3": ModelPricing(inputPerMillion: 10, outputPerMillion: 40, cacheReadPerMillion: 2.5, cacheCreatePerMillion: 10),
        "o3-mini": ModelPricing(inputPerMillion: 1.1, outputPerMillion: 4.4, cacheReadPerMillion: 0.55, cacheCreatePerMillion: 1.1),
        "o4-mini": ModelPricing(inputPerMillion: 1.1, outputPerMillion: 4.4, cacheReadPerMillion: 0.55, cacheCreatePerMillion: 1.1),
        "gemini-2.0-flash": ModelPricing(inputPerMillion: 0.1, outputPerMillion: 0.4, cacheReadPerMillion: 0.025, cacheCreatePerMillion: 0.1),
    ]

    static func estimateCost(tokenUsage: [String: TokenDetail]) -> Double {
        var total = 0.0
        for (model, detail) in tokenUsage {
            let p = matchPricing(model)
            total += Double(detail.inputTokens) / 1_000_000 * p.inputPerMillion
            total += Double(detail.outputTokens) / 1_000_000 * p.outputPerMillion
            total += Double(detail.cacheReadInputTokens) / 1_000_000 * p.cacheReadPerMillion
            total += Double(detail.cacheCreationInputTokens) / 1_000_000 * p.cacheCreatePerMillion
        }
        return total
    }

    static func estimateCostForModel(_ model: String, detail: TokenDetail) -> Double {
        let p = matchPricing(model)
        var cost = 0.0
        cost += Double(detail.inputTokens) / 1_000_000 * p.inputPerMillion
        cost += Double(detail.outputTokens) / 1_000_000 * p.outputPerMillion
        cost += Double(detail.cacheReadInputTokens) / 1_000_000 * p.cacheReadPerMillion
        cost += Double(detail.cacheCreationInputTokens) / 1_000_000 * p.cacheCreatePerMillion
        return cost
    }

    static func pricingForModel(_ model: String) -> ModelPricing {
        matchPricing(model)
    }

    static func isClaudeModel(_ model: String) -> Bool {
        let lower = model.lowercased()
        return lower.contains("claude")
            || lower.contains("sonnet")
            || lower.contains("opus")
            || lower.contains("haiku")
            || lower.contains("fable")
            || lower.contains("mythos")
    }

    /// 名字后面不影响单价的尾巴，一次剥一个：上下文标记、云厂商版本、日期、思考档位、预览标记
    private static let suffixPattern = #"(?:\[[^\]]*\]|-v\d+(?::\d+)?|[-@]20\d{6}|-20\d{2}-\d{2}-\d{2}|-(?:minimal|low|medium|high|xhigh|max|tiered|thinking|preview|latest))$"#
    private static let cloudPrefixPattern = #"^(?:[a-z]{2,6}\.)?anthropic\."#

    /// 整名对得上才算认得，长短名字不会互相抢。和 prices.py 的 find_price 同一套规则。
    private static func knownPricing(_ model: String) -> ModelPricing? {
        let cleaned = model.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        var name = (cleaned.components(separatedBy: "/").last ?? "")
            .replacingOccurrences(of: cloudPrefixPattern, with: "", options: .regularExpression)
        if name.hasPrefix("claude") {
            name = name.replacingOccurrences(of: ".", with: "-")
        }
        while !name.isEmpty {
            if let found = pricing[name] { return found }
            let shorter = name.replacingOccurrences(of: suffixPattern, with: "", options: .regularExpression)
            if shorter == name { return nil }
            name = shorter
        }
        return nil
    }

    private static func matchPricing(_ model: String) -> ModelPricing {
        knownPricing(model) ?? fallbackPricing(model.lowercased())
    }

    /// 历史模型，以及表里没有的新名字：按名字里的关键词找，再按厂商回退。
    private static func fallbackPricing(_ lower: String) -> ModelPricing {
        if lower == "agy-unknown" {
            return ModelPricing(inputPerMillion: 0, outputPerMillion: 0, cacheReadPerMillion: 0, cacheCreatePerMillion: 0)
        }

        // OpenAI / Codex
        if lower.contains("gpt-5.5-pro") { return pricing["gpt-5.5-pro"]! }
        if lower.contains("gpt-5.5") { return pricing["gpt-5.5"]! }
        if lower.contains("gpt-5.4-pro") { return pricing["gpt-5.4-pro"]! }
        if lower.contains("gpt-5.4-mini") { return pricing["gpt-5.4-mini"]! }
        if lower.contains("gpt-5.4-nano") { return pricing["gpt-5.4-nano"]! }
        if lower.contains("gpt-5.4") { return pricing["gpt-5.4"]! }
        if lower.contains("chat-latest") { return pricing["chat-latest"]! }
        if lower.contains("gpt-5.3-chat-latest") { return pricing["gpt-5.3-chat-latest"]! }
        if lower.contains("gpt-5.3-codex") { return pricing["gpt-5.3-codex"]! }
        if lower.contains("gpt-5") && lower.contains("codex") { return pricing["gpt-5.3-codex"]! }
        if lower.contains("gpt-5") { return pricing["gpt-5.5"]! }
        if lower.contains("gpt-4o-mini") { return pricing["gpt-4o-mini"]! }
        if lower.contains("gpt-4o") { return pricing["gpt-4o"]! }
        if lower.contains("o4-mini") { return pricing["o4-mini"]! }
        if lower.contains("o3-mini") { return pricing["o3-mini"]! }
        if lower.contains("o3") { return pricing["o3"]! }
        if lower.contains("o1") { return pricing["o1"]! }

        // Gemini
        if lower.contains("gemini-4-argon") { return pricing["gemini-4-argon"]! }
        if lower.contains("gemini-4-carbon") { return pricing["gemini-4-carbon"]! }
        if lower.contains("gemini-4-neon") { return pricing["gemini-4-neon"]! }
        if lower.contains("gemini-4-hydrogen") { return pricing["gemini-4-hydrogen"]! }
        if lower.contains("gemini-3.5-flash") { return pricing["gemini-3.5-flash"]! }
        if lower.contains("gemini-3.1-pro") { return pricing["gemini-3.1-pro"]! }
        if lower.contains("gemini-3.1-flash-lite") { return pricing["gemini-3.1-flash-lite"]! }
        if lower.contains("gemini-3-flash") { return pricing["gemini-3-flash"]! }
        if lower.contains("gemini-3") { return pricing["gemini-3.5-flash"]! }
        if lower.contains("gemini-2.5-pro") { return pricing["gemini-2.5-pro"]! }
        if lower.contains("gemini-2.5-flash-lite") { return pricing["gemini-2.5-flash-lite"]! }
        if lower.contains("gemini-2.5-flash") { return pricing["gemini-2.5-flash"]! }
        if lower.contains("gemini-2.0-flash") { return pricing["gemini-2.0-flash"]! }
        if lower.contains("gemini") { return pricing["gemini-3.5-flash"]! }

        // Claude
        if lower.contains("fable") { return pricing["claude-fable-5"]! }
        if lower.contains("mythos") { return pricing["claude-mythos-5"]! }
        if lower.contains("opus") {
            if lower.contains("4.8") || lower.contains("4-8") {
                return pricing["claude-opus-4-8"]!
            }
            if lower.contains("4.7") || lower.contains("4-7") {
                return pricing["claude-opus-4-7"]!
            }
            if lower.contains("4.6") || lower.contains("4-6") {
                return pricing["claude-opus-4-6"]!
            }
            if lower.contains("4.5") || lower.contains("4-5") {
                return pricing["claude-opus-4-5"]!
            }
            if lower.contains("4.1") || lower.contains("4-1") {
                return pricing["claude-opus-4-1"]!
            }
            if lower.contains("4") {
                return pricing["claude-opus-4"]!
            }
            return pricing["claude-opus-4-8"]!
        }
        if lower.contains("haiku") {
            if lower.contains("4.5") || lower.contains("4-5") {
                return pricing["claude-haiku-4-5"]!
            }
            return pricing["claude-haiku-legacy"]!
        }
        if lower.contains("sonnet") {
            if lower.contains("4.6") || lower.contains("4-6") {
                return pricing["claude-sonnet-4-6"]!
            }
            if lower.contains("4.5") || lower.contains("4-5") {
                return pricing["claude-sonnet-4-5"]!
            }
            return pricing["claude-sonnet-4"]!
        }

        // Vendor fallback for unknown model strings
        if lower.contains("gpt") || lower.hasPrefix("o1") || lower.hasPrefix("o3") || lower.hasPrefix("o4") {
            return pricing["gpt-5.5"]!
        }
        if lower.contains("gemini") { return pricing["gemini-3.5-flash"]! }
        return pricing["claude-sonnet-4-6"]!
    }

    static func formatCost(_ cost: Double) -> String {
        if cost >= 100 {
            return String(format: "$%.0f", cost)
        } else if cost >= 1 {
            return String(format: "$%.2f", cost)
        } else if cost >= 0.01 {
            return String(format: "$%.3f", cost)
        } else {
            return String(format: "$%.4f", cost)
        }
    }
}
