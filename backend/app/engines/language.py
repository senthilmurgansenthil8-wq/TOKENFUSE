"""
Multi-language registry and deterministic language detection for TOKENFUSE.

Supports 13 programming languages:
  Python, JavaScript, TypeScript, Java, C, C++, C#, Go, Rust, PHP, Ruby,
  Kotlin, Swift.

Design constraints
------------------
* Zero external dependencies (standard library `re` only).
* Deterministic and stateless.
* Privacy-preserving: NEVER stores prompt text or code snippets — returns
  only the normalized language identifier, display name, confidence, and
  detection method.
* Honest fallback: returns `"unknown"` when no explicit hint, code fence,
  or high-confidence syntax marker matches.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class LanguageSpec:
    id: str
    display_name: str
    aliases: Tuple[str, ...]
    extensions: Tuple[str, ...]


SUPPORTED_LANGUAGES: Tuple[LanguageSpec, ...] = (
    LanguageSpec("python", "Python", ("py", "python3", "py3"), (".py",)),
    LanguageSpec("javascript", "JavaScript", ("js", "mjs", "cjs", "jsx", "node", "ecmascript"), (".js", ".mjs", ".cjs", ".jsx")),
    LanguageSpec("typescript", "TypeScript", ("ts", "mts", "cts", "tsx"), (".ts", ".mts", ".cts", ".tsx")),
    LanguageSpec("java", "Java", (), (".java",)),
    LanguageSpec("c", "C", ("h",), (".c", ".h")),
    LanguageSpec("cpp", "C++", ("c++", "cxx", "cc", "hpp", "hxx"), (".cpp", ".cxx", ".cc", ".hpp")),
    LanguageSpec("csharp", "C#", ("c#", "cs", "dotnet"), (".cs",)),
    LanguageSpec("go", "Go", ("golang",), (".go",)),
    LanguageSpec("rust", "Rust", ("rs",), (".rs",)),
    LanguageSpec("php", "PHP", (), (".php",)),
    LanguageSpec("ruby", "Ruby", ("rb",), (".rb",)),
    LanguageSpec("kotlin", "Kotlin", ("kt", "kts"), (".kt", ".kts")),
    LanguageSpec("swift", "Swift", (), (".swift",)),
)

LANGUAGE_BY_ID: Dict[str, LanguageSpec] = {spec.id: spec for spec in SUPPORTED_LANGUAGES}

_ALIAS_MAP: Dict[str, str] = {}
for _spec in SUPPORTED_LANGUAGES:
    _ALIAS_MAP[_spec.id] = _spec.id
    _ALIAS_MAP[_spec.display_name.lower()] = _spec.id
    for _alias in _spec.aliases:
        _ALIAS_MAP[_alias.lower()] = _spec.id

SUPPORTED_LANGUAGE_IDS: Tuple[str, ...] = tuple(spec.id for spec in SUPPORTED_LANGUAGES)


def normalize_language(raw: Optional[str]) -> Optional[str]:
    """
    Normalize a user-supplied language name or alias to its canonical id.

    Returns ``None`` for blank/missing input, or raises ``ValueError`` for
    an unsupported non-empty value.
    """
    if raw is None:
        return None
    cleaned = raw.strip().lower()
    if not cleaned:
        return None
    canonical = _ALIAS_MAP.get(cleaned)
    if canonical is None:
        raise ValueError(
            f"Unsupported language '{raw}'. Supported languages: {', '.join(SUPPORTED_LANGUAGE_IDS)}."
        )
    return canonical


def display_name_for(lang_id: str) -> str:
    spec = LANGUAGE_BY_ID.get(lang_id)
    if spec is not None:
        return spec.display_name
    return "Unspecified / Prose" if lang_id in ("unknown", "", None) else lang_id


# Markdown fenced code block matcher: ```lang (handles c#, c++, etc.)
_FENCE_RE = re.compile(r"```([a-zA-Z0-9#+\-]+)(?=\s|$)")

# Ordered, high-signal syntax heuristics (more specific languages before C / JS).
_HEURISTIC_PATTERNS: Tuple[Tuple[str, Tuple[re.Pattern[str], ...]], ...] = (
    ("rust", (
        re.compile(r"\bfn\s+main\s*\("),
        re.compile(r"\blet\s+mut\s+\w+"),
        re.compile(r"\bprintln!\s*\("),
        re.compile(r"\bimpl\s+\w+"),
        re.compile(r"\bpub\s+fn\s+\w+"),
    )),
    ("go", (
        re.compile(r"\bpackage\s+main\b"),
        re.compile(r"\bfmt\.Print(?:ln|f)?\s*\("),
        re.compile(r"\bfunc\s+\w+\s*\([^)]*\)\s*(?:\([^)]*\)|[a-zA-Z0-9_*[\]]+)?\s*\{"),
        re.compile(r"\b:=\s*"),
    )),
    ("kotlin", (
        re.compile(r"\bfun\s+main\s*\("),
        re.compile(r"\bval\s+\w+\s*:\s*\w+"),
        re.compile(r"\bdata\s+class\s+\w+"),
        re.compile(r"\bfun\s+\w+\s*\([^)]*\)\s*:\s*\w+"),
    )),
    ("swift", (
        re.compile(r"\bimport\s+(?:Foundation|SwiftUI|UIKit)\b"),
        re.compile(r"\bfunc\s+\w+\s*\([^)]*\)\s*->\s*\w+"),
        re.compile(r"\bguard\s+let\s+\w+"),
        re.compile(r"\bstruct\s+\w+\s*:\s*(?:View|Codable|Equatable)\b"),
    )),
    ("csharp", (
        re.compile(r"\busing\s+System(?:\.\w+)*;"),
        re.compile(r"\bConsole\.Write(?:Line)?\s*\("),
        re.compile(r"\bnamespace\s+\w+(?:\.\w+)*"),
        re.compile(r"\bpublic\s+static\s+void\s+Main\s*\("),
    )),
    ("cpp", (
        re.compile(r"#include\s*<(?:iostream|vector|string|memory|algorithm|map)>"),
        re.compile(r"\bstd::(?:cout|cin|vector|string|endl|unique_ptr)\b"),
        re.compile(r"\btemplate\s*<"),
    )),
    ("c", (
        re.compile(r"#include\s*<(?:stdio\.h|stdlib\.h|string\.h|stdint\.h|stdbool\.h)>"),
        re.compile(r"\bprintf\s*\("),
        re.compile(r"\bmalloc\s*\("),
        re.compile(r"\bint\s+main\s*\(\s*(?:void|int\s+argc)"),
    )),
    ("java", (
        re.compile(r"\bpublic\s+static\s+void\s+main\s*\(\s*String"),
        re.compile(r"\bSystem\.out\.println\s*\("),
        re.compile(r"\bpublic\s+class\s+\w+"),
        re.compile(r"\bimport\s+java\.\w+"),
    )),
    ("php", (
        re.compile(r"<\?php\b"),
        re.compile(r"\$\w+\s*=\s*"),
        re.compile(r"\bfunction\s+\w+\s*\([^)]*\$\w+"),
        re.compile(r"\becho\s+['\"$]"),
    )),
    ("ruby", (
        re.compile(r"\bdef\s+\w+(?:\([^)]*\))?\s*\n[\s\S]*?\bend\b"),
        re.compile(r"\bputs\s+['\"]"),
        re.compile(r"\brequire\s+['\"][\w/]+['\"]"),
        re.compile(r"\battr_(?:accessor|reader|writer)\b"),
    )),
    ("typescript", (
        re.compile(r"\binterface\s+\w+\s*\{"),
        re.compile(r"\btype\s+\w+\s*="),
        re.compile(r"\bfunction\s+\w+\s*\([^)]*:\s*(?:string|number|boolean|unknown|any)\b"),
        re.compile(r"\b(?:const|let)\s+\w+\s*:\s*(?:string|number|boolean|Array<|Record<)\b"),
        re.compile(r":\s*Promise<"),
    )),
    ("javascript", (
        re.compile(r"\bconsole\.log\s*\("),
        re.compile(r"\bconst\s+\w+\s*=\s*(?:async\s*)?\([^)]*\)\s*=>"),
        re.compile(r"\bexport\s+(?:default\s+)?function\b"),
        re.compile(r"\bmodule\.exports\s*="),
        re.compile(r"\bdocument\.querySelector\s*\("),
    )),
    ("python", (
        re.compile(r"(?m)^\s*def\s+\w+\s*\([^)]*\)\s*(?:->\s*[\w\[\], |]+)?\s*:"),
        re.compile(r"(?m)^\s*from\s+[\w.]+\s+import\s+"),
        re.compile(r"(?m)^\s*import\s+(?:os|sys|json|re|math|asyncio|pytest|typing)\b"),
        re.compile(r"\bif\s+__name__\s*==\s*['\"]__main__['\"]\s*:"),
        re.compile(r"\bprint\s*\("),
    )),
)


@dataclass(frozen=True)
class LanguageDetectionResult:
    language: str
    display_name: str
    confidence: float
    method: str  # explicit_hint | code_fence | syntax_heuristic | none
    supported: bool

    def as_dict(self) -> Dict[str, object]:
        return {
            "language": self.language,
            "display_name": self.display_name,
            "confidence": self.confidence,
            "method": self.method,
            "supported": self.supported,
        }


def detect_language_from_text(
    text: str,
    *,
    hint: Optional[str] = None,
) -> LanguageDetectionResult:
    """Detect programming language deterministically from text and optional hint."""
    # 1. Explicit hint wins when valid.
    if hint is not None and hint.strip():
        try:
            canonical = normalize_language(hint)
        except ValueError:
            canonical = None
        if canonical is not None:
            return LanguageDetectionResult(
                language=canonical,
                display_name=display_name_for(canonical),
                confidence=1.0,
                method="explicit_hint",
                supported=True,
            )

    if not text or not text.strip():
        return LanguageDetectionResult(
            language="unknown",
            display_name=display_name_for("unknown"),
            confidence=0.0,
            method="none",
            supported=False,
        )

    # 2. Markdown code fence tag (e.g. ```typescript, ```rust, ```cpp).
    for match in _FENCE_RE.finditer(text):
        tag = match.group(1).lower()
        canonical = _ALIAS_MAP.get(tag)
        if canonical is not None:
            return LanguageDetectionResult(
                language=canonical,
                display_name=display_name_for(canonical),
                confidence=0.95,
                method="code_fence",
                supported=True,
            )

    # 3. High-signal syntax heuristics (best match score).
    best_lang: Optional[str] = None
    best_hits = 0
    for lang_id, patterns in _HEURISTIC_PATTERNS:
        hits = sum(1 for p in patterns if p.search(text))
        if hits > best_hits:
            best_hits = hits
            best_lang = lang_id

    if best_lang is not None and best_hits >= 1:
        confidence = min(0.90, 0.55 + 0.15 * (best_hits - 1))
        return LanguageDetectionResult(
            language=best_lang,
            display_name=display_name_for(best_lang),
            confidence=round(confidence, 2),
            method="syntax_heuristic",
            supported=True,
        )

    # 4. Honest fallback for plain prose / unsupported languages.
    return LanguageDetectionResult(
        language="unknown",
        display_name=display_name_for("unknown"),
        confidence=0.0,
        method="none",
        supported=False,
    )


def detect_language(
    messages: Iterable[object],
    *,
    hint: Optional[str] = None,
) -> LanguageDetectionResult:
    """Detect programming language across a sequence of chat messages."""
    combined = "\n".join(str(getattr(m, "content", "")) for m in messages)
    return detect_language_from_text(combined, hint=hint)
