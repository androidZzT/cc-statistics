import Foundation
import SwiftUI
import Combine
import UserNotifications

// MARK: - TimeFilter

enum TimeFilter: String, CaseIterable, Identifiable {
    case today
    case week
    case month
    case all

    var id: String { rawValue }

    var displayName: String {
        switch self {
        case .today: return L10n.today
        case .week: return L10n.week
        case .month: return L10n.month
        case .all: return L10n.allTime
        }
    }

    var startDate: Date? {
        let calendar = Calendar.current
        let now = Date()
        switch self {
        case .today:
            return calendar.startOfDay(for: now)
        case .week:
            return calendar.date(byAdding: .day, value: -7, to: now)
        case .month:
            return calendar.date(byAdding: .month, value: -1, to: now)
        case .all:
            return nil
        }
    }
}

// MARK: - StatsViewModel

@MainActor
final class StatsViewModel: ObservableObject {
    @Published var projects: [ProjectInfo] = []
    @Published var selectedProject: ProjectInfo?
    @Published var selectedSource: DataSource = .all
    @Published var timeFilter: TimeFilter = .today
    @Published var stats: SessionStats?
    @Published var isLoading = false
    @Published var loadingDetail: LoadingProgressState = .idle
    @Published var lastRefreshed: Date?
    @Published var recentSessions: [Session] = []
    @Published var showConversationPanel: Bool = false
    @Published var conversationSessions: [Session] = []
    @Published var isConversationLoading: Bool = false
    @Published var cursorStats: CursorStats?
    @Published var activeTab: StatsTab = .claudeCode
    @Published var todayTokens: Int = 0
    @Published var todayCost: Double = 0
    @Published var todaySessions: Int = 0
    @Published var dailyStats: [DailyStatPoint] = []
    @Published var showSettings: Bool = false
    @Published var languageVersion: Int = 0  // 递增以触发 UI 刷新
    @Published var themeMode: String = UserDefaults.standard.string(forKey: "cc_stats_theme") ?? "auto"
    @Published var alertMessages: [String] = []
    @Published var isOverDailyLimit: Bool = false
    @Published var isOverWeeklyLimit: Bool = false
    @Published var rateLimitData: UsageAPI.UsageData?
    @Published var isTokenExpired: Bool = false
    @Published var burnAlertLevel5h: BurnAlertLevel = .none
    @Published var burnAlertLevel7d: BurnAlertLevel = .none
    @Published var loadingProgress: Double = 0
    @Published var loadingPhase: String = ""
    /// 本机没有 zstd、读不了的 Codex 压缩记录数
    @Published var unreadArchives: Int = 0

    enum StatsTab: String, CaseIterable {
        case claudeCode = "Claude Code"
        case cursor = "Cursor"
    }

    /// Filter 阶段的计算结果（不含 projects，projects 在 loadData 中独立加载）
    struct FilterResult {
        let stats: SessionStats
        let recentSessions: [Session]
        let filteredSessions: [Session]
        let todayTokens: Int
        let todayCost: Double
        let todaySessions: Int
        let dailyStats: [DailyStatPoint]
        let weeklyCost: Double
    }

    private let burnMonitor = UsageBurnMonitor()
    private static let hugeDatasetFileThreshold = 3000
    private static let hugeDatasetByteThreshold: Int64 = 512 * 1024 * 1024
    private static let hugeDatasetRecentDays = 30
    private static let chartHistoryDays = 14
    nonisolated private static let firstPaintFileBatchSize = 24
    nonisolated private static let fastInitialFileByteThreshold: Int64 = 2 * 1024 * 1024
    private static let progressiveInitialDelayNanoseconds: UInt64 = 2_000_000_000
    nonisolated private static let progressiveChunkSize = 8
    private static let progressiveChunkPauseNanoseconds: UInt64 = 900_000_000
    private var refreshTimer: Timer?
    private var refreshTask: Task<Void, Never>?
    /// 刷新代次：每次 refresh/setTimeFilter 递增，
    /// 只有最新代次的 Task 能重置 isLoading，避免旧 Task 竞态覆盖。
    private var refreshGeneration: UInt = 0

    /// 面板是否可见。不可见时暂停定时刷新，降低 CPU 占用。
    var isPanelVisible: Bool = false {
        didSet {
            guard isPanelVisible != oldValue else { return }
            if isPanelVisible {
                startAutoRefresh()
                triggerProgressiveInitialLoadIfNeeded()
                // Reopening the panel should let an in-flight refresh finish.
                if !isLoading {
                    refresh()
                }
            } else {
                pauseAutoRefresh()
                progressiveLoadTask?.cancel()
                progressiveLoadTask = nil
                historicalLoadTask?.cancel()
                historicalLoadTask = nil
                historicalLoadID = nil
            }
        }
    }

    // MARK: - Cache
    // 缓存已解析的全量 sessions，避免 filter 切换时重复磁盘 IO。
    // 仅当 source 或 project 变更时才清除。
    private var cachedSessions: [Session] = []
    private var cachedProjects: [ProjectInfo] = []
    private var cachedSource: DataSource?
    private var cachedProject: ProjectInfo?
    /// Sessions currently contributing to `stats` (after time filter).
    private var currentFilteredSessions: [Session] = []
    /// 上次完整解析时各 JSONL 文件的修改时间快照。key = 文件绝对路径。
    private var cachedFileModTimes: [String: Date] = [:]
    private var deferredHistoricalFilePaths: [String] = []
    private var lastRateLimitFetch: Date?
    private var conversationLoadTask: Task<Void, Never>?
    private var historicalLoadTask: Task<Void, Never>?
    private var historicalLoadID: UUID?
    private var progressiveLoadTask: Task<Void, Never>?
    private var progressiveLoadID: UUID?
    private var deferredInitialFilePaths: [String] = []
    private var didFinishInitialRefresh = false

    // MARK: - Version Update
    @Published var updateAvailable: String?  // 新版本号（nil = 无更新）

    init() {
        // 初始加载数据（状态栏需要），但不启动定时刷新。
        // 定时刷新仅在面板可见时运行（通过 isPanelVisible didSet 控制）。
        isLoading = true
        updateLoadingProgress(0.04, phase: Self.loadingText(zh: "扫描会话文件", en: "Scanning sessions"))
        let gen = refreshGeneration
        refreshTask = Task {
            defer {
                if gen == refreshGeneration {
                    isLoading = false
                    updateLoadingProgress(1.0, phase: Self.loadingText(zh: "加载完成", en: "Loaded"))
                }
                didFinishInitialRefresh = true
            }
            await fullRefresh(generation: gen)
        }
        startVersionCheck()
    }

    deinit {
        refreshTask?.cancel()
        progressiveLoadTask?.cancel()
        historicalLoadTask?.cancel()
        conversationLoadTask?.cancel()
        refreshTimer?.invalidate()
        versionCheckTimer?.invalidate()
    }

    // MARK: - Loading Progress

    private func updateLoadingProgress(
        stage: String,
        detail: String = "",
        completed: Int = 0,
        total: Int = 0,
        fraction: Double? = nil
    ) {
        guard isLoading, !Task.isCancelled else { return }
        updateLoadingProgress(fraction ?? loadingProgress, phase: stage)
        loadingDetail = LoadingProgressState(
            stage: stage, detail: detail, completed: completed,
            total: total, fraction: loadingProgress
        )
    }

    // MARK: - Public API

    /// 完整刷新：磁盘加载 + 内存筛选
    func refresh() {
        refreshTask?.cancel()
        isLoading = true
        updateLoadingProgress(0.04, phase: Self.loadingText(zh: "扫描会话文件", en: "Scanning sessions"))
        refreshGeneration &+= 1
        let gen = refreshGeneration
        refreshTask = Task {
            defer {
                if gen == refreshGeneration {
                    isLoading = false
                    updateLoadingProgress(1.0, phase: Self.loadingText(zh: "加载完成", en: "Loaded"))
                }
            }
            await fullRefresh(generation: gen)
        }
    }

    func selectSource(_ source: DataSource) {
        selectedSource = source
        activeTab = (source == .cursor) ? .cursor : .claudeCode
        invalidateCache()
        refresh()
    }

    func selectProject(_ project: ProjectInfo?) {
        selectedProject = project
        invalidateCache()
        refresh()
    }

    /// 切换时间筛选器。
    /// 如果缓存存在，走快速路径（纯内存），否则走完整刷新。
    func setTimeFilter(_ filter: TimeFilter) {
        timeFilter = filter
        triggerDeferredHistoricalLoadIfNeeded()
        if !cachedSessions.isEmpty {
            refreshTask?.cancel()
            isLoading = true
            updateLoadingProgress(0.72, phase: Self.loadingText(zh: "更新筛选结果", en: "Updating filters"))
            refreshGeneration &+= 1
            let gen = refreshGeneration
            refreshTask = Task {
                defer {
                    if gen == refreshGeneration {
                        isLoading = false
                        updateLoadingProgress(1.0, phase: Self.loadingText(zh: "加载完成", en: "Loaded"))
                    }
                }
                await applyFilterAndUpdate()
            }
        } else {
            refresh()
        }
    }

    func toggleConversationPanel() {
        let willShow = !showConversationPanel
        showConversationPanel = willShow
        if willShow {
            prepareConversationSessions()
            loadConversationSessionsInBackground()
        } else {
            conversationLoadTask?.cancel()
            conversationLoadTask = nil
            isConversationLoading = false
            conversationSessions = []
        }
    }

    private func updateLoadingProgress(_ progress: Double, phase: String) {
        let clamped = min(max(progress, 0), 1)
        // 只允许同一轮加载向前走，避免阶段切换时进度条来回跳。
        if clamped >= loadingProgress || clamped <= 0.05 || !isLoading {
            loadingProgress = clamped
        }
        loadingPhase = phase
        loadingDetail = LoadingProgressState(stage: phase, fraction: loadingProgress)
    }

    private static func loadingText(zh: String, en: String) -> String {
        L10n.isChinese ? zh : en
    }

    // MARK: - Core Refresh Pipeline

    /// 完整刷新 = 磁盘加载（重） + 内存筛选（轻）
    /// isLoading 由调用方设置为 true，applyFilterAndUpdate 通过 generation 检查清除。
    private func fullRefresh(generation: UInt) async {
        guard !Task.isCancelled else { return }
        await loadData(generation: generation)
        guard !Task.isCancelled else { return }
        await applyFilterAndUpdate()
    }

    // MARK: - Phase 1: Load Data (disk I/O)

    /// 从磁盘解析 sessions 并缓存。
    /// - 缓存为空或 source/project 变更时：全量解析
    /// - 缓存存在且 source/project 未变：增量检查文件修改时间，只解析变化文件
    private func loadData(generation: UInt) async {
        let currentSource = selectedSource
        let currentProject = selectedProject
        updateLoadingProgress(
            stage: L10n.loadingScanning,
            detail: currentSource.displayName,
            fraction: 0.05
        )

        unreadArchives = await Self.runDiskTask(priority: .utility) {
            [.all, .codex].contains(currentSource) ? CodexParser().unreadArchiveCount() : 0
        }
        guard !Task.isCancelled else { return }

        let needFullReparse = cachedSessions.isEmpty
            || cachedSource != currentSource
            || cachedProject != currentProject

        if needFullReparse {
            // 全量解析路径（支持渐进式首屏渲染）
            progressiveLoadTask?.cancel()
            progressiveLoadTask = nil
            deferredInitialFilePaths = []
            if currentProject == nil {
                let (loadedProjects, currentModTimes, changedFiles) = await Self.runDiskTask(priority: .userInitiated) {
                    Self.incrementalCheckForSource(currentSource, project: nil, oldModTimes: [:])
                }
                guard !Task.isCancelled else { return }
                updateLoadingProgress(0.18, phase: Self.loadingText(zh: "发现会话文件", en: "Indexing session files"))

                updateLoadingProgress(
                    stage: L10n.loadingScanning,
                    detail: L10n.loadingFilesFound(changedFiles.count),
                    completed: 0,
                    total: changedFiles.count,
                    fraction: 0.12
                )

                let sortedFiles = changedFiles.sorted {
                    (currentModTimes[$0] ?? .distantPast) > (currentModTimes[$1] ?? .distantPast)
                }
                let totalBytes = await Self.runDiskTask(priority: .utility) {
                    Self.totalFileBytes(sortedFiles)
                }
                guard !Task.isCancelled else { return }
                updateLoadingProgress(0.28, phase: Self.loadingText(zh: "准备首屏数据", en: "Preparing first paint"))

                cachedProjects = loadedProjects
                cachedSource = currentSource
                cachedProject = currentProject
                cachedFileModTimes = currentModTimes
                historicalLoadTask?.cancel()
                historicalLoadTask = nil

                guard !sortedFiles.isEmpty else {
                    cachedSessions = []
                    deferredHistoricalFilePaths = []
                    updateLoadingProgress(
                        stage: L10n.loadingAggregating,
                        detail: L10n.loadingNoChanges,
                        fraction: 0.85
                    )
                    return
                }

                var initialFiles = sortedFiles
                var deferredFiles: [String] = []
                if let cutoff = Self.initialLoadCutoff(for: timeFilter) {
                    initialFiles = sortedFiles.filter { (currentModTimes[$0] ?? .distantPast) >= cutoff }
                    deferredFiles = sortedFiles.filter { (currentModTimes[$0] ?? .distantPast) < cutoff }
                } else if sortedFiles.count >= Self.hugeDatasetFileThreshold
                    || totalBytes >= Self.hugeDatasetByteThreshold {
                    let cutoff = Self.recentCutoff(days: Self.hugeDatasetRecentDays)
                    let recentFiles = sortedFiles.filter { (currentModTimes[$0] ?? .distantPast) >= cutoff }
                    let oldFiles = sortedFiles.filter { (currentModTimes[$0] ?? .distantPast) < cutoff }
                    if !recentFiles.isEmpty {
                        initialFiles = recentFiles
                        deferredFiles = oldFiles
                    }
                }

                let (dueFiles, laterFiles) = (initialFiles, deferredFiles)
                let kin = await Self.runDiskTask(priority: .utility) { Self.codexKin(of: dueFiles, among: laterFiles) }
                let filesForFirstPaint = initialFiles + kin
                let early = Set(kin)
                deferredFiles.removeAll { early.contains($0) }
                let (firstBatch, remaining) = await Self.runDiskTask(priority: .utility) {
                    Self.waitForKin(Self.firstPaintBatches(filesForFirstPaint))
                }
                guard !Task.isCancelled else { return }

                updateLoadingProgress(0.42, phase: Self.loadingText(zh: "解析最近会话", en: "Parsing recent sessions"))
                let firstSessions = await parseFilesWithProgress(
                    firstBatch, source: currentSource, compactForMemory: true,
                    priority: .userInitiated, stage: L10n.loadingInitialBatch,
                    baseProgress: 0.42, progressSpan: 0.24, chunkSize: 8
                )
                guard !Task.isCancelled else { return }
                updateLoadingProgress(0.68, phase: Self.loadingText(zh: "生成统计结果", en: "Building statistics"))

                cachedSessions = firstSessions
                deferredHistoricalFilePaths = deferredFiles

                // 先渲染第一屏，避免等待全量文件解析完成
                await applyFilterAndUpdate(lightweight: true)
                guard !Task.isCancelled else { return }
                if generation == refreshGeneration {
                    isLoading = false
                    updateLoadingProgress(1.0, phase: Self.loadingText(zh: "首屏已就绪", en: "First paint ready"))
                }
                deferredInitialFilePaths = remaining
                if isPanelVisible {
                    startProgressiveInitialLoad(
                        remaining,
                        sourceAtStart: currentSource,
                        projectAtStart: currentProject
                    )
                }
            } else {
                // 指定项目时按原路径解析，保证路径筛选语义准确
                updateLoadingProgress(0.32, phase: Self.loadingText(zh: "解析项目会话", en: "Parsing project sessions"))
                let (loadedProjects, sessions, fileModTimes) = await Self.runDiskTask(priority: .userInitiated) {
                    Self.fullParseForSource(currentSource, project: currentProject)
                }
                guard !Task.isCancelled else { return }

                updateLoadingProgress(0.72, phase: Self.loadingText(zh: "压缩历史会话", en: "Compacting history"))
                let compacted = await Self.runDiskTask(priority: .utility) {
                    Self.compactSessionsForMemory(sessions)
                }
                guard !Task.isCancelled else { return }

                cachedProjects = loadedProjects
                cachedSessions = compacted
                cachedSource = currentSource
                cachedProject = currentProject
                cachedFileModTimes = fileModTimes
                deferredHistoricalFilePaths = []
                historicalLoadTask?.cancel()
                historicalLoadTask = nil
            }
            Self.releaseMemoryPressureIfPossible()
        } else {
            // 增量检查路径：source/project 未变，只检查文件是否有变化
            let oldModTimes = cachedFileModTimes

            updateLoadingProgress(0.24, phase: Self.loadingText(zh: "检查新增会话", en: "Checking for changes"))
            let (loadedProjects, currentModTimes, changedFiles) = await Self.runDiskTask(priority: .userInitiated) {
                Self.incrementalCheckForSource(currentSource, project: currentProject, oldModTimes: oldModTimes)
            }
            guard !Task.isCancelled else { return }

            updateLoadingProgress(
                stage: L10n.loadingScanning,
                detail: L10n.loadingFilesFound(changedFiles.count),
                completed: 0,
                total: changedFiles.count,
                fraction: 0.15
            )

            // 更新 projects 列表（轻量操作，始终刷新）
            cachedProjects = loadedProjects

            // 如果没有任何文件变化，纯缓存命中，直接 return
            let removedFiles = Self.disappearedFiles(from: Array(oldModTimes.keys), now: Array(currentModTimes.keys))
            guard !changedFiles.isEmpty || !removedFiles.isEmpty else {
                updateLoadingProgress(
                    stage: L10n.loadingAggregating,
                    detail: L10n.loadingNoChanges,
                    fraction: 0.78
                )
                return
            }

            // 只解析变化的文件
            updateLoadingProgress(0.52, phase: Self.loadingText(zh: "解析新增会话", en: "Parsing changes"))
            let pendingFiles = deferredHistoricalFilePaths
            let filesToRead = await Self.runDiskTask(priority: .userInitiated) {
                Self.withPendingKin(changedFiles, pending: pendingFiles)
            }
            guard !Task.isCancelled else { return }
            let newSessions = await parseFilesWithProgress(
                filesToRead, source: currentSource, compactForMemory: true,
                priority: .userInitiated, stage: L10n.loadingRemaining,
                baseProgress: 0.52, progressSpan: 0.25, chunkSize: 8
            )
            guard !Task.isCancelled else { return }

            // 将变化文件的路径收集为 Set，用于替换/追加
            let changedPaths = Set(filesToRead).union(removedFiles)

            // 移除旧的同路径 session，追加新解析的 session
            var updated = cachedSessions.filter { !changedPaths.contains($0.filePath) }
            updated.append(contentsOf: newSessions)
            cachedSessions = updated
            cachedFileModTimes = currentModTimes
            if !deferredHistoricalFilePaths.isEmpty {
                deferredHistoricalFilePaths.removeAll { changedPaths.contains($0) }
            }
            Self.releaseMemoryPressureIfPossible()
        }
    }

    // MARK: - Static Parse Helpers (called from Task.detached)

    nonisolated private static func runDiskTask<T: Sendable>(
        priority: TaskPriority,
        _ operation: @escaping @Sendable () -> T
    ) async -> T {
        let task = Task.detached(priority: priority, operation: operation)
        return await withTaskCancellationHandler {
            await task.value
        } onCancel: {
            task.cancel()
        }
    }

    private func parseFilesWithProgress(
        _ files: [String],
        source: DataSource,
        compactForMemory: Bool,
        priority: TaskPriority,
        stage: String,
        baseProgress: Double,
        progressSpan: Double,
        chunkSize: Int
    ) async -> [Session] {
        guard !files.isEmpty else { return [] }

        var parsed: [Session] = []
        parsed.reserveCapacity(files.count)

        var idx = 0
        while idx < files.count {
            if Task.isCancelled { return parsed }
            let end = min(idx + chunkSize, files.count)
            let chunk = Array(files[idx..<end])
            let parsedChunk = await Self.runDiskTask(priority: priority) {
                Self.parseSessions(forFiles: chunk, source: source, compactForMemory: compactForMemory)
            }
            guard !Task.isCancelled else { return parsed }
            parsed.append(contentsOf: parsedChunk)
            idx = end

            let chunkFraction = Double(idx) / Double(max(files.count, 1))
            updateLoadingProgress(
                stage: stage,
                detail: L10n.loadingParsedFiles(idx, files.count),
                completed: idx,
                total: files.count,
                fraction: baseProgress + progressSpan * chunkFraction
            )
        }

        return parsed
    }

    /// 和这些会话抄过同一段用量的其他 Codex 会话。要一起读，才认得出哪些用量是抄来的。
    nonisolated private static func codexKin(of paths: [String], among others: [String]) -> [String] {
        CodexHeads.shared.relatives(of: paths.filter(CodexArchive.isRollout), among: others.filter(CodexArchive.isRollout))
    }

    /// 变了的文件，加上还没轮到读的亲属。不一起读的话，新分叉抄来的老用量会算成今天的。
    nonisolated static func withPendingKin(_ changed: [String], pending: [String]) -> [String] {
        changed + codexKin(of: changed, among: pending)
    }

    /// 首屏只读一小部分文件。父会话还没轮到的先不读，不然会把抄来的用量算进今天。
    nonisolated private static func waitForKin(_ batches: ([String], [String])) -> ([String], [String]) {
        let (first, remaining) = batches
        let families = CodexHeads.shared.families(of: (first + remaining).filter(CodexArchive.isRollout))
        let later = Set(remaining.compactMap { families[$0] })
        let waiting = Set(first.filter { families[$0].map(later.contains) ?? false })
        return (first.filter { !waiting.contains($0) }, first.filter(waiting.contains) + remaining)
    }

    /// 压缩的归档几十个共用一个 zstd 进程，一批可以比普通文件多放些。
    nonisolated private static func nextChunkEnd(_ paths: [String], from start: Int) -> Int {
        let share = CodexParser.archivesPerProcess / progressiveChunkSize
        var room = CodexParser.archivesPerProcess
        var end = start
        while end < paths.count {
            room -= CodexArchive.isPacked(paths[end]) ? 1 : share
            if room < 0 { break }
            end += 1
        }
        return max(end, start + 1)
    }

    /// 读一批，顺带说明是不是全从缓存里来的：没真的去读，就不用停下来让出 CPU。
    private static func loadChunk(_ paths: [String], source: DataSource) async -> (sessions: [Session], remembered: Bool) {
        await runDiskTask(priority: .utility) {
            let remembered = paths.allSatisfy(CodexArchiveStore.holds)
            return (parseSessions(forFiles: paths, source: source, compactForMemory: true), remembered)
        }
    }

    private static func initialLoadCutoff(for filter: TimeFilter) -> Date? {
        guard let filterStart = filter.startDate else { return nil }
        let chartStart = recentCutoff(days: chartHistoryDays)
        return min(filterStart, chartStart)
    }

    private static func recentCutoff(days: Int) -> Date {
        let calendar = Calendar.current
        let today = calendar.startOfDay(for: Date())
        return calendar.date(byAdding: .day, value: -(days - 1), to: today) ?? .distantPast
    }

    nonisolated private static func firstPaintBatches(_ paths: [String]) -> ([String], [String]) {
        var first: [String] = []
        var remaining: [String] = []
        var smallest: (index: Int, bytes: Int64)?
        for path in paths {
            if Task.isCancelled { break }
            if first.count < firstPaintFileBatchSize {
                let bytes = fileByteSize(path)
                if bytes <= fastInitialFileByteThreshold {
                    first.append(path)
                    continue
                }
                if smallest.map({ bytes < $0.bytes }) ?? true {
                    smallest = (remaining.count, bytes)
                }
            }
            remaining.append(path)
        }

        if first.isEmpty, let smallest {
            first.append(remaining.remove(at: smallest.index))
        }
        return (first, remaining)
    }

    nonisolated private static func fileByteSize(_ path: String) -> Int64 {
        let attrs = try? FileManager.default.attributesOfItem(atPath: path)
        return (attrs?[.size] as? NSNumber)?.int64Value ?? 0
    }

    nonisolated private static func totalFileBytes(_ paths: [String]) -> Int64 {
        let fm = FileManager.default
        var total: Int64 = 0
        for path in paths {
            if Task.isCancelled { break }
            guard let attrs = try? fm.attributesOfItem(atPath: path) else { continue }
            if let size = attrs[.size] as? NSNumber {
                total += size.int64Value
            } else if let size = attrs[.size] as? Int64 {
                total += size
            } else if let size = attrs[.size] as? Int {
                total += Int64(size)
            }
        }
        return total
    }

    /// 全量解析：返回 (projects, sessions, fileModTimes)
    nonisolated private static func fullParseForSource(
        _ source: DataSource,
        project: ProjectInfo?
    ) -> ([ProjectInfo], [Session], [String: Date]) {
        let claudeParser = SessionParser()
        let codexParser = CodexParser()
        let geminiParser = GeminiParser()
        let agyParser = AgyParser()
        let fm = FileManager.default

        var projects: [ProjectInfo] = []
        var sessions: [Session] = []

        switch source {
        case .all:
            projects = claudeParser.findAllProjects()
                + codexParser.findAllProjects()
                + geminiParser.findAllProjects()
                + agyParser.findAllProjects()
            if let project = project {
                sessions = claudeParser.parseSessions(forProject: project.path)
                    + codexParser.parseSessionFiles(codexParser.sessionFilePaths(forProject: project.path), compact: true)
                    + geminiParser.parseSessions(forProject: project.path)
            } else {
                sessions = claudeParser.parseAllSessions()
                    + codexParser.parseSessionFiles(codexParser.allSessionFilePaths(), compact: true)
                    + geminiParser.parseAllSessions()
            }
        case .claudeCode:
            projects = claudeParser.findAllProjects()
            if let project = project {
                sessions = claudeParser.parseSessions(forProject: project.path)
            } else {
                sessions = claudeParser.parseAllSessions()
            }
        case .codex:
            projects = codexParser.findAllProjects()
            let paths = project.map { codexParser.sessionFilePaths(forProject: $0.path) } ?? codexParser.allSessionFilePaths()
            sessions = codexParser.parseSessionFiles(paths, compact: true)
        case .gemini:
            projects = geminiParser.findAllProjects()
            if let project = project {
                sessions = geminiParser.parseSessions(forProject: project.path)
            } else {
                sessions = geminiParser.parseAllSessions()
            }
        case .agy:
            projects = agyParser.findAllProjects()
        case .cursor:
            projects = claudeParser.findAllProjects()
            sessions = []
        }
        if source == .all || source == .agy {
            sessions += agyParser.allSessionFilePaths(for: project?.path)
                .compactMap { agyParser.parseSessionFile(atPath: $0) }
        }

        // 构建文件修改时间快照
        var modTimes: [String: Date] = [:]
        for session in sessions {
            let path = session.filePath
            if modTimes[path] == nil,
               let attrs = try? fm.attributesOfItem(atPath: path),
               let mtime = attrs[.modificationDate] as? Date {
                modTimes[path] = mtime
            }
        }

        return (projects, sessions, modTimes)
    }

    /// 不在了的会话文件。Codex 的会话写完会压缩或挪进归档目录，旧路径不撤掉就会算两遍。
    nonisolated static func disappearedFiles(from old: [String], now: [String]) -> Set<String> {
        Set(old).subtracting(now).filter { CodexArchive.isRollout($0) || AgyParser.conversationID(for: $0) != nil }
    }

    /// 增量检查：收集当前文件修改时间，与旧快照对比，返回变化文件列表。
    nonisolated private static func incrementalCheckForSource(
        _ source: DataSource,
        project: ProjectInfo?,
        oldModTimes: [String: Date]
    ) -> ([ProjectInfo], [String: Date], [String]) {
        let claudeParser = SessionParser()
        let codexParser = CodexParser()
        let geminiParser = GeminiParser()
        let agyParser = AgyParser()

        var projects: [ProjectInfo] = []
        var allFilePaths: [String] = []

        switch source {
        case .all:
            projects = claudeParser.findAllProjects()
                + codexParser.findAllProjects()
                + geminiParser.findAllProjects()
                + agyParser.findAllProjects()
            if let project = project {
                // Claude 和 Codex 只看这个项目的；Gemini 按 project 后过滤，需收集全量文件
                allFilePaths = claudeParser.allSessionFilePaths(forProject: project.path)
                    + codexParser.sessionFilePaths(forProject: project.path)
                    + geminiParser.allSessionFilePaths()
            } else {
                allFilePaths = claudeParser.allSessionFilePaths()
                    + codexParser.allSessionFilePaths()
                    + geminiParser.allSessionFilePaths()
            }
        case .claudeCode:
            projects = claudeParser.findAllProjects()
            if let project = project {
                allFilePaths = claudeParser.allSessionFilePaths(forProject: project.path)
            } else {
                allFilePaths = claudeParser.allSessionFilePaths()
            }
        case .codex:
            projects = codexParser.findAllProjects()
            allFilePaths = project.map { codexParser.sessionFilePaths(forProject: $0.path) }
                ?? codexParser.allSessionFilePaths()
        case .gemini:
            projects = geminiParser.findAllProjects()
            allFilePaths = geminiParser.allSessionFilePaths()
        case .agy:
            projects = agyParser.findAllProjects()
        case .cursor:
            projects = claudeParser.findAllProjects()
            allFilePaths = []
        }
        if source == .all || source == .agy {
            allFilePaths += agyParser.allSessionFilePaths(for: project?.path)
        }

        // 收集当前文件修改时间
        let fm = FileManager.default
        var currentModTimes: [String: Date] = [:]
        for path in allFilePaths {
            if Task.isCancelled { break }
            if let attrs = try? fm.attributesOfItem(atPath: path),
               let mtime = attrs[.modificationDate] as? Date {
                currentModTimes[path] = mtime
            }
        }

        // 与旧快照对比，找出变化文件（新增 + 已修改）
        var changedFiles: [String] = []
        for (path, mtime) in currentModTimes {
            if let oldMtime = oldModTimes[path] {
                if mtime != oldMtime {
                    changedFiles.append(path)
                }
            } else {
                // 新文件
                changedFiles.append(path)
            }
        }

        return (projects, currentModTimes, changedFiles)
    }

    /// 仅解析指定文件路径列表中的 session。
    nonisolated private static func parseSessions(
        forFiles files: [String],
        source: DataSource,
        compactForMemory: Bool
    ) -> [Session] {
        _ = source
        let claudeParser = SessionParser()
        let codexParser = CodexParser()
        let geminiParser = GeminiParser()
        let agyParser = AgyParser()

        var parsed: [Session] = []
        parsed.reserveCapacity(files.count)

        // Codex 的一批一起读：压缩的归档共用一个 zstd 进程
        let codexFiles = files.filter(isCodexFile)
        let codexSessions = Dictionary(
            codexParser.parseSessionFiles(codexFiles, compact: compactForMemory).map { ($0.filePath, $0) },
            uniquingKeysWith: { $1 }
        )

        for filePath in files {
            if Task.isCancelled { break }
            if let session = codexSessions[filePath] {
                parsed.append(compactForMemory ? compactSession(session) : session)
                continue
            }
            let session: Session? = autoreleasepool {
                if AgyParser.conversationID(for: filePath) != nil {
                    return agyParser.parseSessionFile(atPath: filePath)
                } else if filePath.contains("/.claude/") {
                    return claudeParser.parseSessionFile(atPath: filePath)
                } else if filePath.contains("/.gemini/") {
                    return geminiParser.parseSessionFile(atPath: filePath)
                }
                return nil
            }
            guard let session else { continue }
            parsed.append(compactForMemory ? compactSession(session) : session)
        }
        return parsed
    }

    nonisolated private static func isCodexFile(_ path: String) -> Bool {
        CodexArchive.isRollout(path) || path.contains("/.codex/")
    }

    // MARK: - Memory Compaction

    /// 仅为最近会话保留完整消息内容，其余历史会话压缩为统计所需字段，降低常驻内存。
    nonisolated private static func compactSessionsForMemory(
        _ sessions: [Session],
        keepRecentCount: Int = 0
    ) -> [Session] {
        guard sessions.count > keepRecentCount else { return sessions }

        let keepPaths = Set(
            sessions
                .sorted { ($0.endTime ?? .distantPast) > ($1.endTime ?? .distantPast) }
                .prefix(keepRecentCount)
                .map(\.filePath)
        )

        return sessions.map { session in
            guard !keepPaths.contains(session.filePath) else { return session }
            return compactSession(session)
        }
    }

    nonisolated private static func compactSession(_ session: Session) -> Session {
        let compactedMessages = session.messages.map { message in
            let compactedCalls = message.toolCalls.map(compactToolCall)
            return Message(
                role: message.role,
                content: "",
                model: message.model,
                timestamp: message.timestamp,
                toolCalls: compactedCalls,
                toolResultInfos: message.toolResultInfos,
                tokenUsage: message.tokenUsage,
                isToolResult: message.isToolResult,
                isMeta: message.isMeta,
                messageId: message.messageId
            )
        }

        return Session(
            filePath: session.filePath,
            messages: compactedMessages,
            projectPath: session.projectPath,
            usage: session.usage
        )
    }

    nonisolated private static func compactToolCall(_ call: ToolCall) -> ToolCall {
        var input: [String: Any] = [:]

        if let filePath = call.input["file_path"] as? String { input["file_path"] = filePath }
        if let targetFile = call.input["target_file"] as? String { input["target_file"] = targetFile }
        if let skill = call.input["skill"] as? String { input["skill"] = skill }

        if let oldLines = call.input["__old_lines"] as? Int { input["__old_lines"] = oldLines }
        if let newLines = call.input["__new_lines"] as? Int { input["__new_lines"] = newLines }
        if let contentLines = call.input["__content_lines"] as? Int { input["__content_lines"] = contentLines }

        if call.name == "Write", input["__content_lines"] == nil {
            let content = call.input["content"] as? String ?? ""
            input["__content_lines"] = fastLineCount(content)
        } else if call.name == "Edit", input["__new_lines"] == nil {
            let oldString = call.input["old_string"] as? String ?? ""
            var newString = call.input["new_string"] as? String ?? ""
            if oldString.isEmpty && newString.isEmpty {
                newString = call.input["code_edit"] as? String ?? ""
            }
            input["__old_lines"] = fastLineCount(oldString)
            input["__new_lines"] = fastLineCount(newString)
        }

        // 仅保留少量可读字段，避免大字符串常驻内存
        if let cmd = call.input["cmd"] as? String, !cmd.isEmpty {
            input["cmd"] = String(cmd.prefix(200))
        }
        if let query = call.input["query"] as? String, !query.isEmpty {
            input["query"] = String(query.prefix(200))
        }
        if let q = call.input["q"] as? String, !q.isEmpty {
            input["q"] = String(q.prefix(200))
        }

        return ToolCall(
            name: call.name,
            timestamp: call.timestamp,
            inputLength: call.inputLength,
            input: input,
            toolUseId: call.toolUseId
        )
    }

    nonisolated private static func fastLineCount(_ text: String) -> Int {
        let trimmed = text.trimmingCharacters(in: .newlines)
        guard !trimmed.isEmpty else { return 0 }
        var count = 1
        for b in trimmed.utf8 where b == 10 { // '\n'
            count += 1
        }
        return count
    }

    /// Ask malloc to release unused pages after heavy parse/compaction work.
    nonisolated private static func releaseMemoryPressureIfPossible() {
        #if canImport(Darwin)
        if let zone = malloc_default_zone() {
            _ = malloc_zone_pressure_relief(zone, 1_000_000_000)
        }
        #endif
    }


    // MARK: - Phase 2: Apply Filter (in-memory)

    /// 基于缓存 sessions 做时间过滤、统计分析、日统计。无磁盘 I/O。
    private func applyFilterAndUpdate(lightweight: Bool = false) async {
        updateLoadingProgress(
            stage: L10n.loadingAggregating,
            detail: L10n.loadingSessionsFound(cachedSessions.count),
            fraction: lightweight ? 0.51 : 0.82
        )

        let loadedSessions = cachedSessions
        let loadedProject = cachedProject
        let loadedProjects = cachedProjects
        let currentFilter = timeFilter
        let currentSource = selectedSource
        let previousDaily = dailyStats
        let previousTodayTokens = todayTokens
        let previousTodayCost = todayCost
        let previousTodaySessions = todaySessions

        let result: FilterResult = await Task.detached(priority: .userInitiated) {
            // 选了项目时，项目外的亲属会话只用来认出抄来的用量，不算进这个项目
            let sessions = CodexLedger.settle(loadedSessions).filter { session in
                loadedProject == nil || !CodexArchive.isRollout(session.filePath)
                    || session.projectPath == loadedProject?.path
            }

            // 按时间范围过滤 sessions
            var filteredSessions = sessions
            if let startDate = currentFilter.startDate {
                filteredSessions = sessions.filter { $0.isActive(since: startDate) }
            }

            let stats = SessionAnalyzer.analyze(
                sessions: filteredSessions,
                since: currentFilter.startDate
            )

            // 会话列表按最近活跃时间排序（不受时间筛选影响）
            let recent = sessions
                .sorted { ($0.endTime ?? .distantPast) > ($1.endTime ?? .distantPast) }
                .prefix(30).map { $0 }

            let daily: [DailyStatPoint]
            let todayTokensValue: Int
            let todayCostValue: Double
            let todaySessionsValue: Int
            let weeklyCost: Double
            if lightweight {
                daily = previousDaily
                todayTokensValue = previousTodayTokens
                todayCostValue = previousTodayCost
                todaySessionsValue = previousTodaySessions
                weeklyCost = previousDaily.suffix(7).reduce(0.0) { $0 + $1.cost }
            } else {
                // 14 天日统计（单次分桶算法，today 是最后一个桶）
                daily = Self.computeDailyStats(from: sessions)
                let todayPoint = daily.last
                todayTokensValue = todayPoint?.tokens ?? 0
                todayCostValue = todayPoint?.cost ?? 0
                todaySessionsValue = todayPoint?.sessions ?? 0
                weeklyCost = daily.suffix(7).reduce(0.0) { $0 + $1.cost }
            }

            return FilterResult(
                stats: stats,
                recentSessions: recent,
                filteredSessions: filteredSessions,
                todayTokens: todayTokensValue,
                todayCost: todayCostValue,
                todaySessions: todaySessionsValue,
                dailyStats: daily,
                weeklyCost: weeklyCost
            )
        }.value
        guard !Task.isCancelled else { return }

        // 仅在值变化时赋值，避免无效的 SwiftUI 重渲染
        if self.projects != loadedProjects { self.projects = loadedProjects }
        if self.stats != result.stats { self.stats = result.stats }
        if self.recentSessions != result.recentSessions { self.recentSessions = result.recentSessions }
        if self.todayTokens != result.todayTokens { self.todayTokens = result.todayTokens }
        if self.todayCost != result.todayCost { self.todayCost = result.todayCost }
        if self.todaySessions != result.todaySessions { self.todaySessions = result.todaySessions }
        if self.dailyStats != result.dailyStats { self.dailyStats = result.dailyStats }

        if !lightweight {
            // Parse Cursor stats only when relevant
            if currentSource == .cursor || currentSource == .all {
                updateLoadingProgress(
                    stage: L10n.loadingCursor,
                    detail: "",
                    fraction: 0.92
                )
                let cursorSince = currentFilter.startDate
                let cursorResult: CursorStats = await Task.detached(priority: .userInitiated) {
                    CursorParser.parse(since: cursorSince)
                }.value
                guard !Task.isCancelled else { return }
                self.cursorStats = cursorResult
            } else {
                self.cursorStats = nil
            }
        }

        self.currentFilteredSessions = result.filteredSessions
        self.lastRefreshed = Date()
        updateLoadingProgress(
            stage: L10n.loadingDone,
            detail: L10n.loadingSessionsFound(result.filteredSessions.count),
            fraction: 0.98
        )

        if showConversationPanel {
            prepareConversationSessions()
            loadConversationSessionsInBackground()
        }

        triggerDeferredHistoricalLoadIfNeeded()

        if !lightweight {
            // 懒加载 git stats（后台异步，不阻塞 UI）
            triggerGitStatsCollection(for: result.filteredSessions)

            // 获取用量额度（如果配置了 token），60 秒节流
            fetchRateLimitIfNeeded()

            // 检查用量预警
            checkAlerts(dailyCost: result.todayCost, weeklyCost: result.weeklyCost)
        }
    }

    // MARK: - Daily Stats (Single-Pass Bucketing)

    /// 单次遍历将 sessions 按天分桶，替代 14 次循环遍历。
    /// 复杂度从 O(14 × N × M) 降到 O(N × M + 14 × bucket_size)。
    /// 最后一个桶（index 13）是今天的数据，可直接用于 todayTokens/todayCost。
    nonisolated static func computeDailyStats(from sessions: [Session]) -> [DailyStatPoint] {
        let calendar = Calendar.current
        let today = calendar.startOfDay(for: Date())
        guard let rangeStart = calendar.date(byAdding: .day, value: -13, to: today) else {
            return []
        }

        // 一次遍历，按天分桶
        var buckets: [[Session]] = Array(repeating: [], count: 14)

        for session in sessions {
            var seenDays = Set<Int>()
            for ts in session.times(since: rangeStart) {
                let dayOffset = calendar.dateComponents([.day], from: rangeStart, to: ts).day ?? 0
                guard dayOffset >= 0 && dayOffset < 14 else { continue }
                seenDays.insert(dayOffset)
            }
            for day in seenDays {
                buckets[day].append(session)
            }
        }

        // 逐桶分析
        let formatter = DateFormatter()
        formatter.dateFormat = "MM/dd"

        return (0..<14).map { i in
            let dayStart = calendar.date(byAdding: .day, value: i, to: rangeStart)!
            let dayEnd = calendar.date(byAdding: .day, value: i + 1, to: rangeStart)!
            // 传入 until 使跨日 session 的 token 只计入当天部分
            let dayStats = SessionAnalyzer.analyze(sessions: buckets[i], since: dayStart, until: dayEnd)

            return DailyStatPoint(
                date: dayStart,
                label: formatter.string(from: dayStart),
                sessions: buckets[i].count,
                messages: dayStats.userInstructions,
                tokens: dayStats.totalTokens,
                cost: dayStats.estimatedCost,
                activeMinutes: dayStats.aiProcessingTime / 60 + dayStats.userActiveTime / 60
            )
        }
    }

    // MARK: - Alerts

    private func checkAlerts(dailyCost: Double, weeklyCost: Double) {
        let dailyLimit = UserDefaults.standard.double(forKey: "cc_stats_daily_cost_limit")
        let weeklyLimit = UserDefaults.standard.double(forKey: "cc_stats_weekly_cost_limit")

        var alerts: [String] = []
        let wasDailyOver = isOverDailyLimit
        let wasWeeklyOver = isOverWeeklyLimit

        if dailyLimit > 0 && dailyCost > dailyLimit {
            isOverDailyLimit = true
            let msg = L10n.alertExceeded(
                CostEstimator.formatCost(dailyCost),
                CostEstimator.formatCost(dailyLimit) + " " + L10n.alertDaily
            )
            alerts.append(msg)
            // 刚超限时弹通知
            if !wasDailyOver {
                sendSystemNotification(title: L10n.tokenAlert, body: msg)
            }
        } else {
            isOverDailyLimit = false
        }

        if weeklyLimit > 0 && weeklyCost > weeklyLimit {
            isOverWeeklyLimit = true
            let msg = L10n.alertExceeded(
                CostEstimator.formatCost(weeklyCost),
                CostEstimator.formatCost(weeklyLimit) + " " + L10n.alertWeekly
            )
            alerts.append(msg)
            if !wasWeeklyOver {
                sendSystemNotification(title: L10n.tokenAlert, body: msg)
            }
        } else {
            isOverWeeklyLimit = false
        }

        alertMessages = alerts
    }

    private func sendSystemNotification(title: String, body: String) {
        NotificationManager.shared.send(title: title, body: body)
    }

    private func startProgressiveInitialLoad(
        _ filePaths: [String],
        sourceAtStart: DataSource,
        projectAtStart: ProjectInfo?
    ) {
        guard !filePaths.isEmpty else { return }
        guard isPanelVisible else { return }
        progressiveLoadTask?.cancel()

        let loadID = UUID()
        progressiveLoadID = loadID
        progressiveLoadTask = Task { [filePaths] in
            defer {
                if self.progressiveLoadID == loadID {
                    self.progressiveLoadTask = nil
                    self.progressiveLoadID = nil
                }
            }

            try? await Task.sleep(nanoseconds: Self.progressiveInitialDelayNanoseconds)

            var idx = 0
            var didAppend = false

            while idx < filePaths.count {
                if Task.isCancelled { return }
                let end = Self.nextChunkEnd(filePaths, from: idx)
                let chunk = Array(filePaths[idx..<end])
                self.deferredInitialFilePaths = Array(filePaths[idx..<filePaths.count])
                let (parsedChunk, remembered) = await Self.loadChunk(chunk, source: sourceAtStart)
                if Task.isCancelled { return }
                guard self.selectedSource == sourceAtStart, self.selectedProject == projectAtStart else { return }
                guard self.isPanelVisible else { return }

                didAppend = self.addNewSessions(parsedChunk) || didAppend

                idx = end
                self.deferredInitialFilePaths = Array(filePaths[idx..<filePaths.count])
                if !remembered { try? await Task.sleep(nanoseconds: Self.progressiveChunkPauseNanoseconds) }
            }

            guard didAppend else { return }
            guard self.selectedSource == sourceAtStart, self.selectedProject == projectAtStart else { return }

            Self.releaseMemoryPressureIfPossible()
            await self.applyFilterAndUpdate()
        }
    }

    /// 排队等着读的文件要是还在写，自动刷新可能已经先读过了，不能再加一份。返回有没有加进去新的。
    @discardableResult
    private func addNewSessions(_ sessions: [Session]) -> Bool {
        let known = Set(cachedSessions.map(\.filePath))
        let fresh = sessions.filter { !known.contains($0.filePath) }
        cachedSessions += fresh
        return !fresh.isEmpty
    }

    private func triggerProgressiveInitialLoadIfNeeded() {
        guard isPanelVisible else { return }
        guard progressiveLoadTask == nil else { return }
        guard !deferredInitialFilePaths.isEmpty else { return }

        let paths = deferredInitialFilePaths
        startProgressiveInitialLoad(
            paths,
            sourceAtStart: selectedSource,
            projectAtStart: selectedProject
        )
    }

    private func triggerDeferredHistoricalLoadIfNeeded() {
        // Keep menu-bar startup lightweight. Historical backfill can be expensive
        // on large Codex datasets, so only read what the visible dashboard needs:
        // everything for all-time, files touched since the start date otherwise.
        guard didFinishInitialRefresh, isPanelVisible else { return }
        guard historicalLoadTask == nil else { return }

        let cachedPaths = Set(cachedSessions.map(\.filePath))
        deferredHistoricalFilePaths.removeAll { cachedPaths.contains($0) }
        let start = timeFilter.startDate ?? .distantPast
        let (duePaths, laterPaths) = deferredHistoricalFilePaths.reduce(into: ([String](), [String]())) {
            // 不知道什么时候改过的也读，不能漏
            if (cachedFileModTimes[$1] ?? .distantFuture) >= start { $0.0.append($1) } else { $0.1.append($1) }
        }
        guard !duePaths.isEmpty else { return }
        let sourceAtStart = selectedSource
        let projectAtStart = selectedProject
        let loadID = UUID()
        historicalLoadID = loadID

        historicalLoadTask = Task { [duePaths, laterPaths] in
            defer {
                // A canceled task must not clear a newer load's handle.
                if self.historicalLoadID == loadID {
                    self.historicalLoadTask = nil
                    self.historicalLoadID = nil
                }
            }

            let kin = await Self.runDiskTask(priority: .utility) { Self.codexKin(of: duePaths, among: laterPaths) }
            let deferredPaths = duePaths + kin
            var idx = 0

            while idx < deferredPaths.count {
                guard !Task.isCancelled, self.isPanelVisible else { return }
                let end = Self.nextChunkEnd(deferredPaths, from: idx)
                let chunk = Array(deferredPaths[idx..<end])
                let (parsedChunk, remembered) = await Self.loadChunk(chunk, source: sourceAtStart)
                guard !Task.isCancelled, self.isPanelVisible else { return }
                guard self.selectedSource == sourceAtStart, self.selectedProject == projectAtStart else { return }

                // Commit completed chunks so closing/reopening the panel resumes
                // pending files instead of discarding work or losing history.
                self.addNewSessions(parsedChunk)
                idx = end
                if remembered { continue }
                do {
                    try await Task.sleep(nanoseconds: Self.progressiveChunkPauseNanoseconds)
                } catch {
                    return
                }
            }

            guard !Task.isCancelled, self.isPanelVisible else { return }
            // Empty or malformed files have also been attempted; do not keep
            // retrying them on every refresh when they yield no Session.
            let completedPaths = Set(self.cachedSessions.map(\.filePath)).union(deferredPaths)
            self.deferredHistoricalFilePaths.removeAll { completedPaths.contains($0) }
            Self.releaseMemoryPressureIfPossible()
            await self.applyFilterAndUpdate()
            // 读的时候可能又换成了更长的时间范围，接着读剩下的
            guard self.historicalLoadID == loadID else { return }
            self.historicalLoadTask = nil
            self.triggerDeferredHistoricalLoadIfNeeded()
        }
    }

    // MARK: - Conversation Lazy Loading

    private func prepareConversationSessions() {
        let base = currentFilteredSessions.isEmpty ? recentSessions : currentFilteredSessions
        let ordered = base
            .sorted { ($0.endTime ?? .distantPast) > ($1.endTime ?? .distantPast) }
            .prefix(30)
            .map { $0 }
        if conversationSessions != ordered {
            conversationSessions = ordered
        }
    }

    private func loadConversationSessionsInBackground() {
        guard showConversationPanel else { return }
        let targetPaths = conversationSessions.map(\.filePath)
        guard !targetPaths.isEmpty else { return }

        conversationLoadTask?.cancel()
        isConversationLoading = true

        let source = selectedSource
        conversationLoadTask = Task { [targetPaths] in
            let fullSessions = await Task.detached(priority: .utility) {
                Self.parseSessions(forFiles: targetPaths, source: source, compactForMemory: false)
            }.value

            guard !Task.isCancelled else { return }
            let fullByPath = Dictionary(uniqueKeysWithValues: fullSessions.map { ($0.filePath, $0) })
            let ordered = targetPaths.compactMap { fullByPath[$0] }
            if self.showConversationPanel {
                self.conversationSessions = ordered
            }
            self.isConversationLoading = false
        }
    }

    private func invalidateCache() {
        cachedSessions = []
        cachedProjects = []
        cachedSource = nil
        cachedProject = nil
        cachedFileModTimes = [:]
        deferredInitialFilePaths = []
        deferredHistoricalFilePaths = []
        conversationLoadTask?.cancel()
        conversationLoadTask = nil
        historicalLoadTask?.cancel()
        historicalLoadTask = nil
        progressiveLoadTask?.cancel()
        progressiveLoadTask = nil
        conversationSessions = []
        isConversationLoading = false
        GitStatsCollector.shared.clearCache()
    }

    // MARK: - Git Stats Lazy Loading

    /// Trigger background git stats collection for sessions with a project path.
    /// When a repository's git stats arrive, merge them into the published `stats`.
    private func triggerGitStatsCollection(for sessions: [Session]) {
        mergeGitStats()  // 已经查过的先补上
        GitStatsCollector.shared.collect(for: sessions) { [weak self] in
            self?.mergeGitStats()
        }
    }

    /// Re-merge git stats from cache into the current stats snapshot.
    private func mergeGitStats() {
        guard let current = self.stats else { return }
        let git = GitStatsCollector.shared.cachedTotal(for: currentFilteredSessions)

        let updated = SessionStats(
            userInstructions: current.userInstructions,
            toolCalls: current.toolCalls,
            totalDuration: current.totalDuration,
            aiProcessingTime: current.aiProcessingTime,
            userActiveTime: current.userActiveTime,
            codeChanges: current.codeChanges,
            tokenUsage: current.tokenUsage,
            sessionCount: current.sessionCount,
            gitCommits: git.commits,
            gitAdditions: git.additions,
            gitDeletions: git.deletions,
            skillStats: current.skillStats
        )

        if self.stats != updated {
            self.stats = updated
        }
    }

    private func fetchRateLimitIfNeeded() {
        let now = Date()
        if let last = lastRateLimitFetch, now.timeIntervalSince(last) < 60 { return }
        lastRateLimitFetch = now
        fetchRateLimit()
    }

    private func fetchRateLimit() {
        UsageAPI.fetch { [weak self] result in
            DispatchQueue.main.async {
                guard let self else { return }
                switch result {
                case .success(let data):
                    self.rateLimitData = data
                    self.isTokenExpired = false
                    self.burnMonitor.process(data: data)
                    let new5h = self.burnMonitor.alertLevel5h
                    let new7d = self.burnMonitor.alertLevel7d
                    if self.burnAlertLevel5h != new5h { self.burnAlertLevel5h = new5h }
                    if self.burnAlertLevel7d != new7d { self.burnAlertLevel7d = new7d }
                case .tokenExpired:
                    self.rateLimitData = nil
                    self.isTokenExpired = true
                case .networkError:
                    break  // keep stale data, don't change expired state
                case .noToken:
                    self.rateLimitData = nil
                    self.isTokenExpired = false
                }
            }
        }
    }

    // MARK: - Auto Refresh

    private func startAutoRefresh() {
        guard refreshTimer == nil else { return }
        refreshTimer = Timer.scheduledTimer(withTimeInterval: 300, repeats: true) { [weak self] _ in
            guard let self else { return }
            Task { @MainActor in
                guard self.isPanelVisible, !self.isLoading else { return }
                self.refresh()
            }
        }
    }

    private func pauseAutoRefresh() {
        refreshTimer?.invalidate()
        refreshTimer = nil
    }

    // MARK: - Version Check

    private var versionCheckTimer: Timer?
    private var hasNotifiedVersion: String?  // 已通知过的版本，避免重复通知

    private func startVersionCheck() {
        // 首次延迟 30 秒检查（让 app 先完成启动）
        DispatchQueue.main.asyncAfter(deadline: .now() + 30) { [weak self] in
            self?.performVersionCheck()
        }
        // 之后每 4 小时检查
        versionCheckTimer = Timer.scheduledTimer(withTimeInterval: 4 * 3600, repeats: true) { [weak self] _ in
            Task { @MainActor in
                self?.performVersionCheck()
            }
        }
    }

    private func performVersionCheck() {
        Task.detached(priority: .utility) {
            guard let latestVersion = Self.fetchLatestVersionFromPyPI() else { return }
            let currentVersion = Self.readCurrentVersion()
            guard Self.isNewer(remote: latestVersion, local: currentVersion) else { return }

            await MainActor.run { [weak self] in
                guard let self else { return }
                self.updateAvailable = latestVersion

                // 仅在首次发现新版本时触发自动升级
                if self.hasNotifiedVersion != latestVersion {
                    self.hasNotifiedVersion = latestVersion
                    self.autoUpgrade(to: latestVersion)
                }
            }
        }
    }

    /// 后台自动升级 cc-statistics 到指定版本
    private func autoUpgrade(to version: String) {
        sendSystemNotification(
            title: "cc-statistics 自动升级",
            body: "正在自动升级到 v\(version)..."
        )

        Task.detached(priority: .utility) {
            let (exitCode, stderr) = Self.runUpgradeProcess()

            await MainActor.run { [weak self] in
                guard let self else { return }
                if exitCode == 0 {
                    self.sendSystemNotification(
                        title: "cc-statistics 升级完成",
                        body: "已升级到 v\(version)，请重启 CCStats"
                    )
                } else {
                    let errorMsg = stderr.isEmpty ? "未知错误" : stderr
                    self.sendSystemNotification(
                        title: "cc-statistics 升级失败",
                        body: "升级失败：\(errorMsg)"
                    )
                }
            }
        }
    }

    private struct InstallInfo: Decodable {
        let version: String?
        let manager: String?
        let pythonExecutable: String?
        let upgradeCommand: String?

        private enum CodingKeys: String, CodingKey {
            case version
            case manager
            case pythonExecutable = "python_executable"
            case upgradeCommand = "upgrade_command"
        }
    }

    private struct UpgradeCommand {
        let executable: String
        let arguments: [String]
    }

    nonisolated private static func readInstallInfo() -> InstallInfo? {
        let url = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".cc-stats/install_info.json")
        guard let data = try? Data(contentsOf: url) else { return nil }
        return try? JSONDecoder().decode(InstallInfo.self, from: data)
    }

    nonisolated private static func firstExecutablePath(_ candidates: [String]) -> String? {
        candidates.first { FileManager.default.isExecutableFile(atPath: $0) }
    }

    nonisolated private static func resolvedUpgradeCommand() -> UpgradeCommand? {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let installInfo = readInstallInfo()
        let manager = installInfo?.manager ?? "pip"

        let uvPath = firstExecutablePath([
            "\(home)/.local/bin/uv",
            "\(home)/.local/share/mise/shims/uv",
            "/opt/homebrew/bin/uv",
            "/usr/local/bin/uv",
            "/usr/bin/uv",
        ])
        let pipxPath = firstExecutablePath([
            "\(home)/.local/bin/pipx",
            "\(home)/.local/share/mise/shims/pipx",
            "/opt/homebrew/bin/pipx",
            "/usr/local/bin/pipx",
            "/usr/bin/pipx",
        ])

        switch manager {
        case "uv-tool":
            guard let uvPath else { return nil }
            return UpgradeCommand(
                executable: uvPath,
                arguments: ["tool", "upgrade", "cc-statistics"]
            )
        case "pipx":
            guard let pipxPath else { return nil }
            return UpgradeCommand(
                executable: pipxPath,
                arguments: ["upgrade", "cc-statistics"]
            )
        default:
            if let python = installInfo?.pythonExecutable,
               python.hasPrefix("/"),
               !python.contains("\n"),
               FileManager.default.isExecutableFile(atPath: python) {
                return UpgradeCommand(
                    executable: python,
                    arguments: ["-m", "pip", "install", "--upgrade", "cc-statistics"]
                )
            }
            return UpgradeCommand(
                executable: "/usr/bin/env",
                arguments: ["python3", "-m", "pip", "install", "--upgrade", "cc-statistics"]
            )
        }
    }

    /// 执行升级命令，返回 (exitCode, stderr)
    nonisolated private static func runUpgradeProcess() -> (Int32, String) {
        guard let command = resolvedUpgradeCommand() else {
            let info = readInstallInfo()
            let hint = info?.upgradeCommand ?? "uv tool upgrade cc-statistics / pipx upgrade cc-statistics"
            return (1, "无法找到当前安装方式对应的升级工具，请手动运行：\(hint)")
        }

        let process = Process()
        process.environment = ProcessInfo.processInfo.environment
        process.executableURL = URL(fileURLWithPath: command.executable)
        process.arguments = command.arguments

        let stderrPipe = Pipe()
        process.standardOutput = FileHandle.nullDevice
        process.standardError = stderrPipe

        do {
            try process.run()
            process.waitUntilExit()
        } catch {
            return (1, error.localizedDescription)
        }

        let stderrData = stderrPipe.fileHandleForReading.readDataToEndOfFile()
        let stderrStr = String(data: stderrData, encoding: .utf8)?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""

        return (process.terminationStatus, stderrStr)
    }

    /// 从 PyPI 获取最新版本号
    nonisolated private static func fetchLatestVersionFromPyPI() -> String? {
        guard let url = URL(string: "https://pypi.org/pypi/cc-statistics/json") else { return nil }
        var request = URLRequest(url: url)
        request.timeoutInterval = 5
        request.setValue("application/json", forHTTPHeaderField: "Accept")

        let semaphore = DispatchSemaphore(value: 0)
        var result: String?

        let task = URLSession.shared.dataTask(with: request) { data, _, error in
            defer { semaphore.signal() }
            guard error == nil, let data = data else { return }
            guard let json = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let info = json["info"] as? [String: Any],
                  let version = info["version"] as? String else { return }
            result = version
        }
        task.resume()
        semaphore.wait()
        return result
    }

    /// 从 SettingsView 或 fallback 读取当前版本
    nonisolated private static func readCurrentVersion() -> String {
        // 尝试从 version_cache 或已知路径读取
        let home = FileManager.default.homeDirectoryForCurrentUser
        let versionFile = home.appendingPathComponent(".cc-stats/current_version")
        if let version = try? String(contentsOf: versionFile, encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
           !version.isEmpty {
            return version
        }
        if let version = readInstallInfo()?.version?.trimmingCharacters(in: .whitespacesAndNewlines),
           !version.isEmpty {
            return version
        }
        // Fallback: 从 __init__.py 读取 __version__
        let possiblePaths = [
            "/usr/local/lib/python3.12/site-packages/cc_stats/__init__.py",
            "/usr/local/lib/python3.11/site-packages/cc_stats/__init__.py",
            "/opt/homebrew/lib/python3.12/site-packages/cc_stats/__init__.py",
            "/opt/homebrew/lib/python3.11/site-packages/cc_stats/__init__.py",
        ]
        for path in possiblePaths {
            if let content = try? String(contentsOfFile: path, encoding: .utf8) {
                for line in content.components(separatedBy: "\n") {
                    if line.contains("__version__") && line.contains("=") {
                        let parts = line.components(separatedBy: "\"")
                        if parts.count >= 2 { return parts[1] }
                        let squoteParts = line.components(separatedBy: "'")
                        if squoteParts.count >= 2 { return squoteParts[1] }
                    }
                }
            }
        }
        // 最终 fallback: 用 python3 -c 获取
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/env")
        process.arguments = ["python3", "-c", "from cc_stats import __version__; print(__version__)"]
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice
        if let _ = try? process.run() {
            process.waitUntilExit()
            let data = pipe.fileHandleForReading.readDataToEndOfFile()
            if let version = String(data: data, encoding: .utf8)?.trimmingCharacters(in: .whitespacesAndNewlines),
               !version.isEmpty {
                return version
            }
        }
        return "0.0.0"
    }

    /// 比较版本号：remote > local ?
    nonisolated private static func isNewer(remote: String, local: String) -> Bool {
        let remoteParts = parseVersion(remote)
        let localParts = parseVersion(local)
        let maxLen = max(remoteParts.count, localParts.count)
        for i in 0..<maxLen {
            let r = i < remoteParts.count ? remoteParts[i] : 0
            let l = i < localParts.count ? localParts[i] : 0
            if r > l { return true }
            if r < l { return false }
        }
        return false
    }

    nonisolated private static func parseVersion(_ version: String) -> [Int] {
        version
            .trimmingCharacters(in: .whitespacesAndNewlines)
            .replacingOccurrences(of: #"^[vV]"#, with: "", options: .regularExpression)
            .split(separator: ".")
            .map { Int($0) ?? 0 }
    }
}
