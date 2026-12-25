# Changelog

## [1.3.0] - 2026-12-25

**Your totals will change after this update.** Earlier versions read only part of the Codex history and priced newer models with an outdated table. Nothing was recalculated by an online service: the same local logs are now read completely and priced correctly.

### Which numbers change, and why
- **Codex sessions, tokens, cost, and active time go up, often by a lot.** Codex compresses older sessions to `.jsonl.zst` and moves some to `archived_sessions/`. Earlier versions read only uncompressed files under `sessions/`. The CLI, reports, webhooks, web dashboard, and macOS app now read both folders and both formats. A session present in both formats counts once.
- **Some Codex sessions show fewer tokens than before.** Forked sessions and sub-agents copy their parent's usage records. Copied records now count once, in the session where they first appeared.
- **Codex usage lands on the day it happened.** A session spanning several days no longer puts all of its tokens on one day.
- **Codex usage goes to the model that produced it.** Changing the model in the middle of a turn takes effect from the next turn.
- **Costs change for GPT-5.6, GPT-6, and newer Claude models.** Prices were checked against vendor pages on 2026-12-24. Names such as `terra`, `luna`, and `mini` are no longer priced as their larger siblings, and dated names are recognized. Models that only exist in old sessions keep their previous price.
- **Commit counts from `--git` and the dashboards can go down slightly.** A commit whose message ended in a long line could be counted twice.
- **The macOS month view covers the whole month.** It could miss sessions last written more than two weeks ago.
- **The macOS app no longer counts an active session twice.** This could happen when the panel was opened while a session was still being written.

Costs still use standard rates. Long-context surcharges, one-hour cache writes, and fast mode are not included, so they can be lower than the total on `--receipt`.

### Added
- Add `cc-stats --receipt [YEAR]`: turn a year of token usage from Codex, Claude Code, and Antigravity into eight receipt cards in one offline HTML file, with PNG export. Pick one tool with `--source`, or a different location with `--output`.
- Say how many compressed records could not be read when neither Python 3.14+ nor the `zstd` command is available (the macOS app needs the `zstd` command), instead of silently leaving them out.
- Accept a `.jsonl.zst` file as a direct argument to `cc-stats`.

### Performance
- Read large histories in a few worker processes, and read only the beginning of a Codex file to learn which project it belongs to.
- Run `git log` once per repository instead of once per session.
- The macOS app remembers finished Codex archives, so they are decoded only once. The cache is in `~/Library/Caches/<app id>/codex-archives-1`; it holds statistics, project paths, and edited file names, not conversation text or commands, and can be deleted at any time.
- The default `cc-stats` command does more work than before when there are thousands of Codex archives, because it has to check which of them belong to the current project.

### Fixed
- Keep the macOS project filter during automatic refresh for Codex sessions, and keep line counts of Codex edits.
- Keep one price table for all Python commands, with a test that compares it to the macOS app.
- Skip a malformed session file when listing or filtering projects instead of failing the whole request.

## [1.2.0] - 2026-12-11

### Added
- Read Antigravity CLI (`agy`) sessions from local transcripts in the CLI, web dashboard, and macOS app.
- Add `cc-stats --source agy` and include Antigravity in all-source reports.
- Estimate known Gemini 4 model costs using standard API rates and count cached input separately.

### Fixed
- Keep large session logs out of the macOS first batch when smaller logs are available.
- Stop canceled refreshes from reading logs in the background or publishing stale results.

## [1.1.4] - 2026-10-21

### Performance
- Drive island avatar sprites and motion from one throttled animation clock; unmount animations when the island is hidden and respect Reduce Motion.
- Pause historical parsing when the dashboard closes, propagate cancellation to background parsers, and retain completed chunks when resuming.
- Scan JSONL bytes once instead of repeatedly searching accumulated long lines and removing buffer prefixes.

### Fixed
- Prevent canceled background loads from clearing newer task handles.
- Recover malformed hook activity state and write updates atomically.

### Validation
- Add regressions for background loading pause/resume and JSONL chunk boundaries, UTF-8, malformed rows, early termination, and cancellation.
- On the test machine, a 40-second resident CPU sample averaged 5.0%, compared with 97.7% for the previously installed v1.0.4; this comparison includes changes between those versions. Data loading can still briefly approach one CPU core.
- A synthetic file containing an 8 MiB line and 50,000 short lines read in 0.019 seconds versus 7.86 seconds before the reader change; results depend on workload and hardware.

## [1.1.3] - 2026-09-30

### Added
- Add source labels, message selection, share controls, and Claude/Codex session summaries to the macOS conversation view.
- Show detailed loading stages, file counts, and smooth progress while retaining progressive background loading.
- Add rule-based GitHub issue/PR triage with maintainer plan/fix commands.
- Include iOS Island protocol, integration documentation, and shared Xcode scheme.

### Fixed
- Preserve Skill/tool calls when merging duplicate Claude streaming records.
- Apply date filters to Skill statistics without re-reading unchanged sessions in the web dashboard.
- Pair duplicate Codex event/response records without dropping repeated user turns; hide injected context from the conversation view.
- Quote copied resume commands and avoid subprocess output pipe deadlocks when generating summaries.


## [1.1.2] - 2026-09-30

### Fixed
- Stop treating ordinary tool calls as permission prompts, including when the legacy notification flag is set.
- Read bypass permission metadata consistently in Python, JavaScript hooks, and bridge ingestion.
- Clear resolved approval indicators and hide pending approvals for completed tasks.
- Keep idle input notifications separate from permission notifications and respect explicit non-pending approval state on macOS.
- Sign macOS app bundles before packaging release archives and wheels.


## v1.1.0 (2026-06-29)

### Windows Tray
- Add the Windows Tauri tray MVP with a bundled dashboard shell and single-instance guard.
- Start the Python web dashboard in desktop-shell mode with structured startup output and health monitoring.
- Add local-only external browser opening and clearer failed/running/stopped status handling.

### Sources & Dashboard
- Add a shared source registry for Claude, Codex, Gemini, and Cursor session sources.
- Improve dashboard caching and source/project filtering for the cross-platform shell.
- Add Gemini JSONL and Cursor composer session parsing coverage.

### Release
- Sync Windows tray shell package, Cargo, and Tauri versions with the cc-statistics release version.
- Link WebKit in the macOS release build workflow to match the local wheel build script.

## v1.0.4 (2026-06-12)

### Pricing
- Refresh official model pricing for OpenAI, Claude, and Gemini model families.
- Add pricing coverage for newer GPT-5.5, Claude Fable/Mythos/Opus, and Gemini 3.x models.
- Reuse the shared Python pricing matcher in the web API to prevent CLI/Web cost-estimation drift.

## v1.0.3 (2026-06-02)

### Fixes
- Prevent macOS island from showing Permission Request panels when Claude Code runs in bypass permission mode.
- Treat regular `PreToolUse` events as live progress only; approvals now require an explicit `PermissionRequest` or `approval_required=true`.
- Auto-allow anomalous bypass-mode `PermissionRequest` hook events without creating pending approvals.

## v1.0.2 (2026-05-22)

### Fixes
- Fix Claude Code subagent token accounting in CLI and macOS app discovery.
- Keep date-filtered token totals, model breakdown, cost, and rhythm views aligned.
- Fix update detection for installed packages by reading package metadata when source files are unavailable.
- Preserve uv tool and pipx installation managers during app-triggered upgrades.
- Add `cc-stats -v/--version` and `cc-stats-app -v/--version`.

## v1.0.1 (2026-05-08)

### Island
- Add a live bridge client for macOS island task state, including running, approval, completed, failed, and canceled snapshots
- Expand Clawd island animations with thinking, typing, building, juggling, conducting, notification, error, happy, sweeping, carrying, idle, and sleeping motions
- Keep failed/canceled terminal states visible until dismissed so late completion/progress events cannot overwrite errors
- Refine island layout, sizing, outside-click dismissal, and approval controls; remove the orange approval dot from the header

### App & Data
- Improve large-session loading with streaming JSONL reads and lower peak memory usage
- Add cache-efficiency stats and token display support up to billion-scale units
- Improve Codex/Gemini/Cursor parsing, model attribution, and dashboard aggregation paths

### Hooks & Bridge
- Improve Claude Code hook event coverage for live task progress, permission requests, failures, compaction, subagents, and worktree events
- Harden bridge state transitions and approval resolution tests

## v1.0.0 (2026-04-21)

### Major Release
- Ship the first complete `1.0.0` release of CCStats across CLI, macOS app, web dashboard, hooks, and bridge tooling
- Stabilize Claude Code approval workflow with local bridge support, actionable Allow/Deny controls, and better hook coverage
- Add macOS notch-style island overlay with compact/expanded states aligned to the Claude island interaction model

### Performance
- Reduce dashboard memory pressure with streaming-style parsing and progressive rendering for large session histories
- Lazy-load full conversation details only when the conversation panel opens to lower startup overhead

### Data Coverage
- Add Codex session ingestion from `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl`
- Improve model attribution, token accounting, and cost estimation for Codex/OpenAI, Claude, and Gemini families

### Sharing
- Rebuild conversation share export on top of HTML + WebKit rendering for sharper PNG/PDF output and more reliable long-content export
- Add preset-specific share themes for different social and communication surfaces

## v0.12.19 (2026-04-17)

### Share Export
- Rebuild conversation share export pipeline with HTML + WebKit rendering (instead of direct SwiftUI snapshot), improving content completeness and stability
- Fix truncated share content and pagination/cropping issues in exported PNG/PDF
- Add preset-specific visual themes (Balanced / X / LinkedIn / Slack / Telegram) with clearly different style languages

### macOS App
- Restore status bar usage text to white for stable readability
- Adjust panel/floating window behavior to avoid interfering with Dock auto-show

### Build
- Link WebKit framework in app compile scripts for local/dev and wheel builds

## v0.12.18 (2026-04-16)

### Pricing
- Recalibrate model pricing with latest official rates for OpenAI, Claude, and Gemini
- Add dedicated pricing matcher for Codex/OpenAI model families (including `gpt-5.3-codex`)
- Unify Python-side cost estimation across reporter/webhook/hooks to avoid drift

### Accuracy
- Improve Claude cache savings estimation by using per-model input vs cache-read price delta
- Keep app-side Swift pricing map aligned with CLI/backend pricing behavior

## v0.12.17 (2026-04-16)

### Performance
- Reduce macOS app memory pressure in parser/analyzer path (streaming-style line parsing, compact tool inputs, lower transient allocations)
- Add progressive loading for dashboard stats: render first batch quickly, then continue background parsing
- Add huge-dataset guardrail: prioritize recent 30-day sessions when file count is very large, then backfill history on demand

### UX
- Make Conversation panel lazy-load full session messages on open to shorten initial dashboard load time

## v0.12.16 (2026-04-16)

### Bug Fixes
- Add Codex sessions support for `~/.codex/sessions/YYYY/MM/DD/rollout-*.jsonl` in CLI/reporter/export/webhook
- Fix Codex parser token attribution and dedup of cumulative `token_count` events
- Fix Codex model attribution from `turn_context.payload.model` (avoid `unknown` model in token breakdown)
- Fix macOS app startup behavior in editable/development mode to recompile Swift sources when changed
- Fix macOS app Codex parser field mapping so Codex token usage is displayed correctly

## v0.12.4 (2026-03-29)

### Bug Fixes
- Fix Swift compilation error: `daySessions` undefined in daily stats calculation (#17)

## v0.12.3 (2026-03-27)

### Bug Fixes
- Fix PyPI package Swift binary version not synced with pyproject.toml (#14)

### New Features
- Cross-midnight session statistics — tokens are attributed by message timestamp date instead of session start date (#15)

## v0.12.2 (2026-03-26)

### Bug Fixes
- Fix status bar Auto Layout infinite loop causing 60%+ CPU usage
- Fix status bar text vertical centering
- Use native UNUserNotificationCenter for test notifications instead of osascript
- Auto-request notification authorization on first send

## v0.12.1 (2026-03-26)

### Bug Fixes
- Fix PyPI package missing Info.plist — pip install users could not compile Swift app locally (#14)
- Fix version mismatch: `__init__.__version__` and Swift `fallbackVersion` now sync with pyproject.toml
- Add `Info.plist` to `[tool.setuptools.package-data]` so it's included in wheel

## v0.12.0 (2026-03-26)

### New Features
- Session completion notification — macOS system notification when Claude Code tasks finish
- Cost alert notification — daily cost threshold warning with configurable limits
- Permission request notification — notify when Claude Code awaits user permission
- Smart notification suppression — auto-suppress when app window is focused
- Webhook support — send notifications to custom HTTP endpoints
- Hooks installation support (`cc-stats-hooks` CLI entry point)

## v0.11.0 (2026-03-25)

### New Features
- Add background version update checker with local cache (CLI, macOS app, web dashboard)
- Display update hint on CLI startup (cache-only, non-blocking)

### Bug Fixes
- Respect `$CODEX_HOME` env var in CodexParser (#5)

### Performance
- Split data loading from filtering + single-pass daily stats (#6)

### Refactoring
- Invalidate cache on refresh to load new session data (#12)

### Documentation
- Add security and performance review guidelines to CLAUDE.md
