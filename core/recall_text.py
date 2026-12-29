from __future__ import annotations

import re
import threading
import time
from pathlib import Path

RECALL_TEXT_DIRS = ("bonds", "memory")
RECALL_TEXT_SUFFIXES = (".md", ".txt")
RECALL_TEXT_SCAN_TTL = 5.0
_RECALL_TEXT_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_RECALL_TEXT_TRIM_RE = re.compile(r"^[\s#>*\-\u2022\u00b7]+")


def _snippet(text: str, text_limit: int) -> str:
    return text if len(text) <= text_limit else text[:text_limit] + "…"


class RecallTextIndex:
    def __init__(self, root: Path):
        self.root = Path(root)
        self._lock = threading.Lock()
        self._paths: list[Path] = []
        self._files: dict[Path, tuple[int, int, str, list[tuple[int, str]]]] = {}
        self._lines: list[tuple[str, int, str, str, str]] = []
        self._list_at = 0.0

    def _scan(self) -> list[Path]:
        paths: list[Path] = []
        for name in RECALL_TEXT_DIRS:
            base = self.root / name
            if not base.is_dir():
                continue
            for path in base.rglob("*"):
                if path.suffix.lower() in RECALL_TEXT_SUFFIXES and path.is_file():
                    paths.append(path)
        return paths

    def _date_of(self, path: Path, mtime: float) -> str:
        match = _RECALL_TEXT_DATE_RE.search(path.name)
        if match:
            return match.group(0)
        return time.strftime("%Y-%m-%d", time.localtime(mtime))

    def refresh(self) -> None:
        with self._lock:
            now = time.monotonic()
            if now - self._list_at >= RECALL_TEXT_SCAN_TTL:
                self._paths = self._scan()
                self._list_at = now
            changed = False
            seen: set[Path] = set()
            for path in self._paths:
                seen.add(path)
                try:
                    stat = path.stat()
                except OSError:
                    if path in self._files:
                        del self._files[path]
                        changed = True
                    continue
                stamp = (stat.st_mtime_ns, stat.st_size)
                cached = self._files.get(path)
                if cached is not None and cached[0] == stamp[0] and cached[1] == stamp[1]:
                    continue
                try:
                    content = path.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                lines: list[tuple[int, str]] = []
                for line_no, raw in enumerate(content.splitlines(), 1):
                    text = _RECALL_TEXT_TRIM_RE.sub("", raw).strip()
                    if text:
                        lines.append((line_no, text))
                self._files[path] = (stamp[0], stamp[1], self._date_of(path, stat.st_mtime), lines)
                changed = True
            for path in list(self._files):
                if path not in seen:
                    del self._files[path]
                    changed = True
            if changed:
                self._rebuild()

    def _rebuild(self) -> None:
        lines: list[tuple[str, int, str, str, str]] = []
        for path, (_, _, date, items) in self._files.items():
            rel = path.relative_to(self.root).as_posix()
            for line_no, text in items:
                lines.append((rel, line_no, date, text.lower(), text))
        self._lines = lines

    def _frequency(self, term: str) -> int:
        return sum(1 for line in self._lines if term in line[3])

    def probe_terms(self, terms: list[str], df_limit: int, max_terms: int) -> list[str]:
        with self._lock:
            freqs = [(term, self._frequency(term)) for term in terms]
        kept: list[str] = []
        tiers = (
            [term for term, df in freqs if 0 < df <= df_limit],
            [term for term, df in freqs if df == 0],
        )
        for tier in tiers:
            for term in sorted(tier, key=len, reverse=True):
                if len(kept) >= max_terms:
                    break
                if any(term in other or other in term for other in kept):
                    continue
                kept.append(term)
            if len(kept) >= max_terms:
                break
        return kept

    def search(self, terms: list[str], strong: list[str], limit: int, df_limit: int, text_limit: int) -> list[dict]:
        with self._lock:
            strong_terms = [term for term in strong if term]
            weak_terms = [term for term in terms if term not in strong_terms and 0 < self._frequency(term) <= df_limit]
            scored: list[tuple[int, str, int, str, str]] = []
            for rel, line_no, date, lower, text in self._lines:
                score = 0
                for term in strong_terms:
                    if term in lower:
                        score += 2
                for term in weak_terms:
                    if term in lower:
                        score += 1
                if score:
                    scored.append((score, date, line_no, rel, text))
            scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
            hits: list[dict] = []
            for _, date, line_no, rel, text in scored[:limit]:
                hits.append({"path": rel + ":" + str(line_no), "date": date[5:], "text": _snippet(text, text_limit)})
            return hits

    def query(self, terms: list[str], scope: str, limit: int, text_limit: int) -> dict:
        clean = [str(term).strip().lower() for term in terms if str(term).strip()]
        prefix = str(scope or "").strip().replace("\\", "/").strip("/")
        with self._lock:
            scored: list[tuple[int, str, int, str, str]] = []
            for rel, line_no, date, lower, text in self._lines:
                if prefix and rel != prefix and not rel.startswith(prefix + "/"):
                    continue
                matched = sum(1 for term in clean if term in lower)
                if matched:
                    scored.append((matched, date, line_no, rel, text))
            scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
            items = [
                {"path": rel, "line": line_no, "date": date, "text": _snippet(text, text_limit)}
                for _, date, line_no, rel, text in scored[:limit]
            ]
            return {"total": len(scored), "items": items}


_INDEXES: dict[str, RecallTextIndex] = {}
_INDEXES_LOCK = threading.Lock()


def recall_text_index(root: Path | None) -> RecallTextIndex | None:
    if root is None:
        return None
    key = str(Path(root).resolve())
    with _INDEXES_LOCK:
        index = _INDEXES.get(key)
        if index is None:
            index = RecallTextIndex(Path(root))
            _INDEXES[key] = index
        return index
