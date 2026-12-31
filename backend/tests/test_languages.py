"""
Tests for TOKENFUSE multi-language support:
  - All 13 programming languages registered & normalized (with aliases)
  - Code-fence detection across all 13 languages
  - Syntax-heuristic detection across all 13 languages
  - Explicit hint priority and honest 'unknown' fallback for prose
  - POST /api/v1/chat optional `language` metadata (backward compatible)
  - Safe SQLite migration adding `usage_ledger.language` without losing rows
  - GET /api/v1/languages, POST /api/v1/languages/detect, GET /api/v1/analytics/languages
  - ?language= filtering on /api/v1/usage and /api/v1/usage/summary
"""

from __future__ import annotations

import os
import sqlite3
import tempfile
import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app.engines.language import (
    SUPPORTED_LANGUAGES,
    SUPPORTED_LANGUAGE_IDS,
    detect_language_from_text,
    normalize_language,
)
from app.engines.runtime_monitor import runtime_monitor
from app.gateway import _default_budget_guardian, reset_circuit_breaker, tracker
from app.gateway.persistence import LedgerDB
from app.gateway.tracker import RequestStatus, UsageRecord
from app.main import app


EXPECTED_13 = {
    "python", "javascript", "typescript", "java", "c", "cpp",
    "csharp", "go", "rust", "php", "ruby", "kotlin", "swift",
}


@pytest.fixture()
def lang_env():
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    orig_ledger = tracker.store._ledger
    ledger = LedgerDB(db_path)
    tracker.store._ledger = ledger
    runtime_monitor.reset_in_memory()
    runtime_monitor.attach_ledger(ledger, budget_guardian=_default_budget_guardian)
    _default_budget_guardian.reset()
    reset_circuit_breaker()
    try:
        with TestClient(app) as client:
            runtime_monitor.attach_ledger(ledger, budget_guardian=_default_budget_guardian)
            tracker.store._ledger = ledger
            yield client, ledger, db_path
    finally:
        runtime_monitor.detach_ledger()
        runtime_monitor.reset_in_memory()
        tracker.store._ledger = orig_ledger
        _default_budget_guardian.reset()
        reset_circuit_breaker()
        ledger.close()
        if os.path.exists(db_path):
            os.remove(db_path)


def test_all_13_languages_registered() -> None:
    assert set(SUPPORTED_LANGUAGE_IDS) == EXPECTED_13
    assert len(SUPPORTED_LANGUAGES) == 13


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Python", "python"),
        ("py", "python"),
        ("js", "javascript"),
        ("TypeScript", "typescript"),
        ("tsx", "typescript"),
        ("java", "java"),
        ("c", "c"),
        ("C++", "cpp"),
        ("cxx", "cpp"),
        ("C#", "csharp"),
        ("cs", "csharp"),
        ("golang", "go"),
        ("rs", "rust"),
        ("PHP", "php"),
        ("rb", "ruby"),
        ("kt", "kotlin"),
        ("Swift", "swift"),
    ],
)
def test_alias_normalization(raw: str, expected: str) -> None:
    assert normalize_language(raw) == expected


def test_invalid_language_rejected() -> None:
    with pytest.raises(ValueError):
        normalize_language("brainfuck-999")


@pytest.mark.parametrize(
    "fence,expected",
    [
        ("python", "python"),
        ("js", "javascript"),
        ("ts", "typescript"),
        ("java", "java"),
        ("c", "c"),
        ("cpp", "cpp"),
        ("c++", "cpp"),
        ("c#", "csharp"),
        ("go", "go"),
        ("rust", "rust"),
        ("php", "php"),
        ("ruby", "ruby"),
        ("kotlin", "kotlin"),
        ("swift", "swift"),
    ],
)
def test_code_fence_detection_all_13(fence: str, expected: str) -> None:
    res = detect_language_from_text(f"Please review:\n```{fence}\nx = 1\n```")
    assert res.language == expected
    assert res.method == "code_fence"
    assert res.supported is True
    assert res.confidence >= 0.9


@pytest.mark.parametrize(
    "snippet,expected",
    [
        ("def add(a, b):\n    return a + b", "python"),
        ("const sum = (a, b) => a + b; console.log(sum(1, 2));", "javascript"),
        ("interface User { id: string; }\nfunction greet(name: string): Promise<void> {}", "typescript"),
        ("public static void main(String[] args) { System.out.println(\"hi\"); }", "java"),
        ("#include <stdio.h>\nint main(void) { printf(\"hi\"); return 0; }", "c"),
        ("#include <iostream>\nstd::cout << \"hi\" << std::endl;", "cpp"),
        ("using System;\nConsole.WriteLine(\"hi\");", "csharp"),
        ("package main\nfunc main() { fmt.Println(\"hi\") }", "go"),
        ("fn main() { let mut x = 1; println!(\"{}\", x); }", "rust"),
        ("<?php $x = 1; echo $x; ?>", "php"),
        ("def greet\n  puts 'hi'\nend", "ruby"),
        ("fun main() { val x: Int = 1 }", "kotlin"),
        ("import Foundation\nguard let name = input else { return }", "swift"),
    ],
)
def test_syntax_heuristic_detection_all_13(snippet: str, expected: str) -> None:
    res = detect_language_from_text(snippet)
    assert res.language == expected
    assert res.method == "syntax_heuristic"
    assert res.supported is True


def test_prose_returns_unknown_honestly() -> None:
    res = detect_language_from_text("Summarize our quarterly planning meeting notes.")
    assert res.language == "unknown"
    assert res.method == "none"
    assert res.supported is False


def test_explicit_hint_overrides_text() -> None:
    res = detect_language_from_text("hello world", hint="golang")
    assert res.language == "go"
    assert res.method == "explicit_hint"
    assert res.confidence == 1.0


def test_sqlite_migration_preserves_existing_rows() -> None:
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        # Create legacy table WITHOUT `language` column
        conn = sqlite3.connect(db_path)
        conn.execute(
            """
            CREATE TABLE usage_ledger (
                request_id TEXT PRIMARY KEY,
                model TEXT NOT NULL,
                provider TEXT NOT NULL,
                started_at TEXT NOT NULL,
                duration_ms REAL NOT NULL,
                prompt_tokens INTEGER NOT NULL,
                completion_tokens INTEGER NOT NULL,
                total_tokens INTEGER NOT NULL,
                tokens_are_estimated INTEGER NOT NULL,
                status TEXT NOT NULL,
                error_detail TEXT
            )
            """
        )
        conn.execute(
            "INSERT INTO usage_ledger VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("legacy-1", "mock-v1", "mock-provider", datetime.now(tz=timezone.utc).isoformat(),
             1.2, 5, 10, 15, 1, "success", None),
        )
        conn.commit()
        conn.close()

        # Re-open with LedgerDB -> safe migration must keep legacy-1
        with LedgerDB(db_path) as ledger:
            rec = ledger.load_one("legacy-1")
            assert rec is not None
            assert rec.total_tokens == 15
            assert rec.language == "unknown"
    finally:
        if os.path.exists(db_path):
            os.remove(db_path)


def test_chat_api_language_metadata_and_analytics(lang_env) -> None:
    client, _, _ = lang_env

    # 1. Explicit language hint in POST /api/v1/chat
    r_go = client.post(
        "/api/v1/chat",
        json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "Write a worker pool"}],
            "max_tokens": 16,
            "language": "golang",
        },
    )
    assert r_go.status_code == 200
    assert r_go.json()["language"] == "go"

    # 2. Auto-detect via code fence when language omitted (backward compatible!)
    r_rs = client.post(
        "/api/v1/chat",
        json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "```rust\nfn main() {}\n```"}],
            "max_tokens": 16,
        },
    )
    assert r_rs.status_code == 200
    assert r_rs.json()["language"] == "rust"

    # 3. Invalid language rejected with 422
    r_bad = client.post(
        "/api/v1/chat",
        json={
            "model": "mock-v1",
            "messages": [{"role": "user", "content": "hi"}],
            "language": "not-a-lang",
        },
    )
    assert r_bad.status_code == 422

    # 4. GET /api/v1/languages reports all 13 + live counts
    langs = client.get("/api/v1/languages").json()
    assert langs["total"] == 13
    go_entry = next(x for x in langs["languages"] if x["id"] == "go")
    rs_entry = next(x for x in langs["languages"] if x["id"] == "rust")
    assert go_entry["request_count"] == 1
    assert rs_entry["request_count"] == 1

    # 5. GET /api/v1/analytics/languages groups tokens accurately
    la = client.get("/api/v1/analytics/languages").json()
    assert la["supported_language_count"] == 13
    assert la["total_requests"] == 2
    assert {x["language"] for x in la["languages"]} == {"go", "rust"}

    # 6. ?language= filter works on /usage and /usage/summary
    u_go = client.get("/api/v1/usage?language=go").json()
    assert u_go["total"] == 1
    assert u_go["records"][0]["language"] == "go"
    s_rs = client.get("/api/v1/usage/summary?language=rust").json()
    assert s_rs["total_requests"] == 1

    # 7. POST /api/v1/languages/detect endpoint
    det = client.post(
        "/api/v1/languages/detect",
        json={"text": "```typescript\nconst x: number = 42;\n```"},
    ).json()
    assert det["language"] == "typescript"
    assert det["method"] == "code_fence"
