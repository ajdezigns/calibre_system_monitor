"""Scan configuration files for entity and action references.

This is a line-based text scan (fast, no YAML tag handling needed). It is run
in an executor thread and only *reads* files.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fnmatch import fnmatch
import os
from pathlib import Path
import re
import time

# Directories never worth scanning.
_SKIP_DIRS = {
    ".git",
    ".cloud",
    ".storage",
    "deps",
    "tts",
    "node_modules",
    "__pycache__",
    "backups",
    "image",
    "media",
}
_MAX_FILE_BYTES = 5 * 1024 * 1024

# Object ids that are really file extensions ("!include input_number.yaml").
_FILE_EXTENSIONS = {
    "yaml", "yml", "json", "py", "jinja", "js", "css", "png", "jpg", "jpeg",
    "svg", "gif", "mp3", "wav", "txt", "log", "db", "html", "csv", "xml",
}

_ACTION_KEY_RE = re.compile(
    r"""^\s*-?\s*["']?(service|action|perform_action)["']?\s*:"""
)
_AUTOMATION_ID_RE = re.compile(r"""^-\s+id:\s*["']?([^"'\s#]+)""")


@dataclass
class Reference:
    """One reference to an entity or action."""

    kind: str  # "entity" or "action"
    ref_id: str
    file: str
    line: int
    automation_id: str | None = None


@dataclass
class ScanResult:
    """Output of a config scan."""

    references: list[Reference] = field(default_factory=list)
    files_scanned: list[str] = field(default_factory=list)
    duration: float = 0.0
    errors: list[str] = field(default_factory=list)


def _strip_comment(line: str) -> str:
    """Remove a YAML comment ('#' at line start or after whitespace)."""
    if line.lstrip().startswith("#"):
        return ""
    idx = line.find(" #")
    return line if idx == -1 else line[:idx]


def build_ref_regex(domains: set[str]) -> re.Pattern[str]:
    """Regex matching `<domain>.<object_id>` for the given domains."""
    alt = "|".join(sorted((re.escape(d) for d in domains), key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9_\-/@])({alt})\.([a-z0-9_]+)")


def _iter_refs(line: str, regex: re.Pattern[str]):
    """Yield `domain.object_id` strings found in a line."""
    for match in regex.finditer(line):
        start, end = match.span()
        if start > 0 and line[start - 1] == ".":
            # Allow `states.sensor.x`, reject `foo.sensor.x`.
            if not line[:start].endswith("states."):
                continue
        nxt = line[end : end + 1]
        if nxt in ("*", "("):  # wildcard or a function call
            continue
        if match.group(2) in _FILE_EXTENSIONS:
            continue
        yield f"{match.group(1)}.{match.group(2)}"


def _is_ignored(rel_path: str, ignored: list[str]) -> bool:
    return any(fnmatch(rel_path, pat) for pat in ignored)


def _collect_files(
    config_dir: Path, ignored: list[str], scan_dashboards: bool
) -> list[Path]:
    files: list[Path] = []
    for root, dirs, names in os.walk(config_dir):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and not d.startswith(".")]
        for name in names:
            if not name.endswith((".yaml", ".yml")):
                continue
            path = Path(root, name)
            if _is_ignored(path.relative_to(config_dir).as_posix(), ignored):
                continue
            files.append(path)
    if scan_dashboards:
        storage = config_dir / ".storage"
        if storage.is_dir():
            for path in storage.iterdir():
                if path.name == "lovelace" or path.name.startswith("lovelace."):
                    files.append(path)
    return sorted(files)


def scan_config(
    config_dir: str,
    domains: set[str],
    ignored_files: list[str],
    scan_dashboards: bool,
) -> ScanResult:
    """Scan configuration (blocking; run in an executor)."""
    started = time.monotonic()
    result = ScanResult()
    base = Path(config_dir)
    regex = build_ref_regex(domains)

    for path in _collect_files(base, ignored_files, scan_dashboards):
        rel = path.relative_to(base).as_posix()
        try:
            if path.stat().st_size > _MAX_FILE_BYTES:
                result.errors.append(f"{rel}: skipped (too large)")
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as err:
            result.errors.append(f"{rel}: {err}")
            continue

        result.files_scanned.append(rel)
        is_automations = path.name == "automations.yaml"
        current_automation: str | None = None

        for lineno, raw in enumerate(text.splitlines(), start=1):
            if is_automations and (m := _AUTOMATION_ID_RE.match(raw)):
                current_automation = m.group(1)
            line = _strip_comment(raw)
            if not line.strip() or "!secret" in line:
                continue
            kind = "action" if _ACTION_KEY_RE.match(line) else "entity"
            for ref in _iter_refs(line, regex):
                result.references.append(
                    Reference(kind, ref, rel, lineno, current_automation)
                )

    result.duration = round(time.monotonic() - started, 3)
    return result
