from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from cc_stats.sources import (
    SourceKind,
    collect_session_files,
    collect_session_files_by_keyword,
    list_projects,
    parse_file,
    parse_sessions,
)


def _write_jsonl(path: Path, records: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record) + "\n")
    return path


def _write_codex_session(codex_home: Path, name: str, cwd: Path, message: str = "hi") -> Path:
    path = (
        codex_home
        / "sessions"
        / "2026"
        / "06"
        / "09"
        / f"rollout-2026-06-09T00-00-00-{name}.jsonl"
    )
    return _write_jsonl(path, [
        {
            "timestamp": "2026-06-09T00:00:00Z",
            "type": "session_meta",
            "payload": {"id": name, "cwd": str(cwd)},
        },
        {
            "timestamp": "2026-06-09T00:00:01Z",
            "type": "event_msg",
            "payload": {"type": "user_message", "message": message},
        },
    ])


def _write_gemini_session(gemini_home: Path, name: str, cwd: Path) -> Path:
    path = gemini_home / "tmp" / "session-a" / "chats" / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({
            "sessionId": name,
            "directories": [str(cwd)],
            "messages": [
                {
                    "type": "user",
                    "timestamp": "2026-06-09T00:00:00Z",
                    "content": "hello",
                }
            ],
        }),
        encoding="utf-8",
    )
    return path


def _write_gemini_jsonl_session(gemini_home: Path, name: str, cwd: Path) -> Path:
    project_dir = gemini_home / "tmp" / "demo-project"
    (project_dir / "chats").mkdir(parents=True, exist_ok=True)
    (project_dir / ".project_root").write_text(str(cwd), encoding="utf-8")
    path = project_dir / "chats" / f"session-2026-06-09T17-21-{name}.jsonl"
    return _write_jsonl(path, [
        {
            "sessionId": name,
            "projectHash": "project-hash",
            "startTime": "2026-06-09T17:21:00Z",
            "lastUpdated": "2026-06-09T17:22:00Z",
            "kind": "main",
        },
        {"$set": {"summary": "needle summary"}},
        {
            "id": "user-1",
            "timestamp": "2026-06-09T17:21:01Z",
            "type": "user",
            "content": [{"text": "hello from gemini"}],
        },
        {
            "id": "gemini-1",
            "timestamp": "2026-06-09T17:21:02Z",
            "type": "gemini",
            "content": "done",
            "model": "gemini-2.5-pro",
            "tokens": {"input": 100, "output": 20, "cached": 30, "tool": 5},
            "toolCalls": [
                {
                    "id": "tool-1",
                    "name": "read_file",
                    "args": {"path": "README.md"},
                    "timestamp": "2026-06-09T17:21:02Z",
                }
            ],
        },
    ])


def _write_claude_session(claude_projects: Path, project_name: str, cwd: Path) -> Path:
    path = claude_projects / project_name / "session-a.jsonl"
    return _write_jsonl(path, [
        {
            "type": "user",
            "timestamp": "2026-06-09T00:00:00Z",
            "cwd": str(cwd),
            "sessionId": f"{project_name}-session",
            "message": {"content": "hello"},
        }
    ])


def _set_source_homes(monkeypatch, tmp_path: Path) -> tuple[Path, Path, Path]:
    claude_projects = tmp_path / "synthetic-claude" / "projects"
    codex_home = tmp_path / "synthetic-codex"
    gemini_home = tmp_path / "synthetic-gemini"
    cursor_db = tmp_path / "synthetic-cursor" / "state.vscdb"
    monkeypatch.setenv("CC_STATS_CLAUDE_PROJECTS_DIR", str(claude_projects))
    monkeypatch.setenv("CC_STATS_CODEX_HOME", str(codex_home))
    monkeypatch.setenv("CC_STATS_GEMINI_HOME", str(gemini_home))
    monkeypatch.setenv("CC_STATS_CURSOR_STATE_DB", str(cursor_db))
    monkeypatch.setenv("HOME", str(tmp_path / "unused-real-home"))
    return claude_projects, codex_home, gemini_home


def _write_cursor_state_db(cursor_db: Path, project_dir: Path, composer_id: str = "cursor-a") -> Path:
    cursor_db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(cursor_db)
    try:
        con.execute("CREATE TABLE cursorDiskKV (key TEXT PRIMARY KEY, value BLOB)")
        con.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value BLOB)")
        composer = {
            "composerId": composer_id,
            "createdAt": 1780963200000,
            "lastUpdatedAt": 1780963202000,
            "modelConfig": {"modelName": "claude-4.5-sonnet-thinking"},
            "unifiedMode": "agent",
            "totalLinesAdded": 3,
            "totalLinesRemoved": 1,
            "fullConversationHeadersOnly": [
                {"bubbleId": "user-1", "type": 1},
                {"bubbleId": "assistant-1", "type": 2},
            ],
        }
        user_bubble = {
            "bubbleId": "user-1",
            "type": 1,
            "createdAt": "2026-06-09T00:00:00Z",
            "text": "build this in Cursor",
            "workspaceUris": [project_dir.as_uri()],
            "workspaceProjectDir": str(project_dir),
        }
        assistant_bubble = {
            "bubbleId": "assistant-1",
            "type": 2,
            "createdAt": "2026-06-09T00:00:02Z",
            "text": "done",
            "modelInfo": {"modelName": "claude-4.5-sonnet-thinking"},
            "tokenCount": {"inputTokens": 10, "outputTokens": 5},
            "workspaceUris": [project_dir.as_uri()],
            "workspaceProjectDir": str(project_dir),
        }
        rows = [
            (f"composerData:{composer_id}", composer),
            (f"bubbleId:{composer_id}:user-1", user_bubble),
            (f"bubbleId:{composer_id}:assistant-1", assistant_bubble),
        ]
        con.executemany(
            "INSERT INTO cursorDiskKV (key, value) VALUES (?, ?)",
            [(key, json.dumps(value).encode("utf-8")) for key, value in rows],
        )
        con.commit()
    finally:
        con.close()
    return cursor_db


def test_collect_session_files_all_includes_codex_synthetic_sessions(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _, codex_home, gemini_home = _set_source_homes(monkeypatch, tmp_path)
    codex_file = _write_codex_session(codex_home, "codex-a", tmp_path / "demo")
    gemini_file = _write_gemini_session(gemini_home, "gemini-a", tmp_path / "gemini-demo")

    files = collect_session_files(source=SourceKind.ALL)

    assert codex_file in files
    assert gemini_file in files


def test_collect_session_files_source_gemini_includes_jsonl_sessions(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _, _, gemini_home = _set_source_homes(monkeypatch, tmp_path)
    gemini_file = _write_gemini_jsonl_session(gemini_home, "gemini-jsonl", tmp_path / "demo")

    files = collect_session_files(source=SourceKind.GEMINI)

    assert files == [gemini_file]


def test_collect_session_files_source_cursor_includes_state_db(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _set_source_homes(monkeypatch, tmp_path)
    cursor_db = tmp_path / "synthetic-cursor" / "state.vscdb"
    _write_cursor_state_db(cursor_db, tmp_path / "demo")

    files = collect_session_files(source=SourceKind.CURSOR)

    assert files == [cursor_db]


def test_parse_cursor_state_db_maps_sessions_messages_tokens_and_code_changes(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _set_source_homes(monkeypatch, tmp_path)
    cursor_db = tmp_path / "synthetic-cursor" / "state.vscdb"
    project_dir = tmp_path / "demo"
    _write_cursor_state_db(cursor_db, project_dir)

    sessions = parse_sessions(cursor_db)

    assert len(sessions) == 1
    session = sessions[0]
    assert session.source == "cursor"
    assert session.session_id == "cursor-a"
    assert session.project_path == str(project_dir)
    assert [message.role for message in session.messages[:2]] == ["user", "assistant"]
    assert session.messages[1].model == "claude-4.5-sonnet-thinking"
    assert session.messages[1].usage == {
        "input_tokens": 10,
        "output_tokens": 5,
        "cache_read_input_tokens": 0,
        "cache_creation_input_tokens": 0,
    }
    assert session.messages[-1].tool_calls[0].name == "Edit"


def test_list_projects_source_cursor_groups_by_workspace_path(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _set_source_homes(monkeypatch, tmp_path)
    cursor_db = tmp_path / "synthetic-cursor" / "state.vscdb"
    project_dir = tmp_path / "demo"
    _write_cursor_state_db(cursor_db, project_dir)

    projects = list_projects(source=SourceKind.CURSOR)

    assert len(projects) == 1
    assert projects[0].source == SourceKind.CURSOR
    assert projects[0].key == str(project_dir)
    assert projects[0].display_name == str(project_dir)
    assert projects[0].session_count == 1


def test_parse_gemini_jsonl_maps_project_tokens_and_tools(
    tmp_path: Path,
    monkeypatch,
) -> None:
    _, _, gemini_home = _set_source_homes(monkeypatch, tmp_path)
    project_dir = tmp_path / "demo"
    gemini_file = _write_gemini_jsonl_session(gemini_home, "gemini-jsonl", project_dir)

    session = parse_file(gemini_file)

    assert session.source == "gemini"
    assert session.session_id == "gemini-jsonl"
    assert session.project_path == str(project_dir)
    assert [message.role for message in session.messages] == ["user", "assistant"]
    assert session.messages[1].model == "gemini-2.5-pro"
    assert session.messages[1].usage == {
        "input_tokens": 100,
        "output_tokens": 20,
        "cache_read_input_tokens": 30,
        "cache_creation_input_tokens": 0,
    }
    assert session.messages[1].tool_calls[0].name == "Read"


def test_list_projects_source_codex_groups_by_cwd(tmp_path: Path, monkeypatch) -> None:
    _, codex_home, _ = _set_source_homes(monkeypatch, tmp_path)
    project_dir = tmp_path / "demo"
    _write_codex_session(codex_home, "codex-a", project_dir)
    _write_codex_session(codex_home, "codex-b", project_dir)

    projects = list_projects(source=SourceKind.CODEX)

    assert len(projects) == 1
    assert projects[0].source == SourceKind.CODEX
    assert projects[0].key == str(project_dir)
    assert projects[0].display_name == str(project_dir)
    assert projects[0].session_count == 2


def test_list_projects_source_claude_preserves_project_directory_key(
    tmp_path: Path,
    monkeypatch,
) -> None:
    claude_projects, _, _ = _set_source_homes(monkeypatch, tmp_path)
    shared_cwd = tmp_path / "shared-project"
    _write_claude_session(claude_projects, "-tmp-project-a", shared_cwd)
    _write_claude_session(claude_projects, "-tmp-project-b", shared_cwd)

    projects = list_projects(source=SourceKind.CLAUDE)

    assert [p.key for p in projects] == ["-tmp-project-a", "-tmp-project-b"]
    assert [p.display_name for p in projects] == [str(shared_cwd), str(shared_cwd)]
    assert [p.session_count for p in projects] == [1, 1]


def test_source_filter_excludes_other_sources(tmp_path: Path, monkeypatch) -> None:
    _, codex_home, gemini_home = _set_source_homes(monkeypatch, tmp_path)
    codex_file = _write_codex_session(codex_home, "codex-a", tmp_path / "demo")
    gemini_file = _write_gemini_session(gemini_home, "gemini-a", tmp_path / "demo")

    files = collect_session_files(source=SourceKind.CODEX)

    assert files == [codex_file]
    assert gemini_file not in files


def test_keyword_search_uses_env_overrides_for_codex(tmp_path: Path, monkeypatch) -> None:
    _, codex_home, gemini_home = _set_source_homes(monkeypatch, tmp_path)
    codex_file = _write_codex_session(
        codex_home,
        "codex-a",
        tmp_path / "demo",
        message="needle from override",
    )
    _write_gemini_session(gemini_home, "gemini-a", tmp_path / "demo")

    files = collect_session_files_by_keyword("needle", source=SourceKind.CODEX)

    assert files == [codex_file]


def test_list_projects_display_shape_for_cli(tmp_path: Path, monkeypatch) -> None:
    _, codex_home, _ = _set_source_homes(monkeypatch, tmp_path)
    _write_codex_session(codex_home, "codex-a", tmp_path / "demo")

    projects = list_projects(source="codex")

    assert [(p.source.value, Path(p.display_name).name, p.session_count) for p in projects] == [
        ("codex", "demo", 1),
    ]


def test_env_overrides_do_not_require_real_home_data(tmp_path: Path, monkeypatch) -> None:
    claude_projects, codex_home, gemini_home = _set_source_homes(monkeypatch, tmp_path)
    assert not claude_projects.exists()
    assert not codex_home.exists()
    assert not gemini_home.exists()

    assert collect_session_files() == []
    assert list_projects() == []


def test_agy_uses_one_transcript_and_counts_native_usage(tmp_path: Path, monkeypatch, capsys) -> None:
    from cc_stats.analyzer import analyze_session
    from cc_stats.cli import main
    from cc_stats.exporter import find_and_export
    from cc_stats_web.server import _get_stats

    _set_source_homes(monkeypatch, tmp_path)
    home = tmp_path / "agy-home"
    project = tmp_path / "project with spaces"
    project.mkdir()
    monkeypatch.setenv("CC_STATS_AGY_HOME", str(home))
    monkeypatch.setattr("cc_stats.cli._check_update_hint", lambda: None)
    monkeypatch.setattr("cc_stats.cli._trigger_background_check", lambda: None)

    logs = home / "brain" / "session-one" / ".system_generated" / "logs"
    short = logs / "transcript.jsonl"
    full = logs / "transcript_full.jsonl"
    start = {"type": "USER_INPUT", "source": "USER_EXPLICIT", "status": "DONE",
             "created_at": "2026-12-01T12:00:00Z", "content": "write a greeting"}
    response = {
        "type": "PLANNER_RESPONSE", "source": "MODEL", "status": "DONE",
        "created_at": "2026-12-01T12:00:02.123456789Z", "model": "gemini-4-neon-high",
        "input_tokens": 25, "cache_read_tokens": 250, "output_tokens": 12,
        "tool_calls": [None, {
            "name": "write_file", "args": {"Path": "hello.py", "Content": "print('hi')\n"},
        }, {
            "name": "edit_file", "args": json.dumps({
                "Path": "hello.py", "Edits": [{"Target": "print('hi')", "Replacement": "print('hey')"}],
            }),
        }],
    }
    _write_jsonl(short, [start, response])
    _write_jsonl(full, [
        start,
        {**start, "source": "SYSTEM"},
        {**start, "created_at": "2026-12-01"},
        response,
        {**response, "status": "RUNNING"},
        {"type": "CHECKPOINT", "source": "SYSTEM", "status": "DONE",
         "created_at": "2026-12-01T12:00:03Z", "input_tokens": 1, "output_tokens": True},
        {"type": "GENERIC", "source": "MODEL", "status": "DONE", "created_at": "2026-12-01T12:00:04Z"},
    ])
    with full.open("ab") as f:
        f.write(b'[]\n\xff\n{"type":')

    db = sqlite3.connect(home / "conversation_summaries.db")
    try:
        db.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, workspace_uris TEXT)")
        db.execute("INSERT INTO conversation_summaries VALUES (?, ?)",
                   ("session-one", json.dumps([project.as_uri()])))
        db.commit()
    finally:
        db.close()

    assert collect_session_files() == [full]
    assert collect_session_files("agy", project_dir=project) == [full]
    assert collect_session_files_by_keyword("with spaces", source="antigravity") == [full]
    assert collect_session_files("gemini") == []
    listed = list_projects("agy")
    assert [(p.source, p.key, p.session_count) for p in listed] == [(SourceKind.AGY, str(project), 1)]

    session = parse_file(full)
    assert session.session_id == "session-one"
    stats = analyze_session(session, include_git=False)
    assert stats.user_message_count == 1
    assert stats.tool_call_counts == {"Write": 1, "Edit": 1}
    assert (stats.total_added, stats.total_removed) == (2, 1)
    assert stats.token_usage.total == 288
    assert stats.token_by_model["gemini-4-neon-high"].cache_read_input_tokens == 250
    assert stats.token_by_model["agy-unknown"].input_tokens == 1

    web = _get_stats(project_dir_name=str(project), source="agy")
    assert web["session_count"] == 1
    assert web["user_message_count"] == 1
    assert web["token_by_model"][0]["cost"] == round((25 * 3 + 250 * 0.15 + 12 * 15) / 1_000_000, 4)
    assert "Antigravity CLI 对话记录" in find_and_export("session-one", source=SourceKind.AGY)

    main(["--source", "agy", "--list"])
    assert "Antigravity CLI" in capsys.readouterr().out
    main(["--source", "agy", "--all"])
    assert "gemini-4-neon-high" in capsys.readouterr().out
    full.unlink()
    assert collect_session_files("agy") == [short]
    startup_log = logs.parents[2] / "startup-only" / ".system_generated" / "logs" / short.name
    _write_jsonl(startup_log, [{**start, "type": "SYSTEM_MESSAGE"}])
    assert parse_sessions(startup_log) == []
    assert sum(project.session_count for project in list_projects("agy")) == 1
    main(["--source", "agy", "--all", "--last", "1"])
    assert "gemini-4-neon-high" in capsys.readouterr().out
