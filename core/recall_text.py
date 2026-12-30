from __future__ import annotations

import datetime
import math
import re
import threading
import time
from collections import defaultdict
from pathlib import Path

RECALL_TEXT_DIRS = ("bonds", "memory")
RECALL_TEXT_SUFFIXES = (".md", ".txt")
RECALL_TEXT_SCAN_TTL = 5.0
_RECALL_TEXT_DATE_RE = re.compile(r"(\d{4})-(\d{2})-(\d{2})")
_RECALL_TEXT_TRIM_RE = re.compile(r"^[\s#>*\-\u2022\u00b7]+")
_RECALL_TOKEN_RE = re.compile(r"#[a-z0-9_]+|[a-z0-9_]{2,}|[\u4e00-\u9fff]+")
_RECALL_QUERY_MAX_TOKENS = 20
_BM25_K1 = 1.2
_BM25_B = 0.5
_BM25_MSG_TOP_K = 8
_BM25_WAKE_WEIGHT = 1.2
_BM25_THRESHOLD_RATIO = 0.2
_BM25_RRF_K = 60
_RECENCY_ALPHA = 0.15
_RECENCY_TAU = 45.0


def _snippet(text: str, text_limit: int) -> str:
    return text if len(text) <= text_limit else text[:text_limit] + "…"


def _query_weights(text: str) -> dict[str, float]:
    ranked: list[tuple[float, int, str]] = []
    for order, match in enumerate(_RECALL_TOKEN_RE.finditer(str(text or "").lower())):
        token = match.group(0)
        if token.startswith("#"):
            ranked.append((3.0, order, token))
        elif token[0] < "\u4e00":
            ranked.append((2.0, order, token))
        else:
            length = len(token)
            if 2 <= length <= 6:
                ranked.append((2.0, order, token))
            for index in range(length - 1):
                ranked.append((1.0, order, token[index:index + 2]))
    ranked.sort(key=lambda item: (-item[0], item[1]))
    weights: dict[str, float] = {}
    for weight, _, token in ranked:
        if token in weights:
            continue
        weights[token] = weight
        if len(weights) >= _RECALL_QUERY_MAX_TOKENS:
            break
    return weights


class RecallTextIndex:
    def __init__(self, root: Path):
        self.root = Path(root)
        self._lock = threading.Lock()
        self._paths: list[Path] = []
        self._files: dict[Path, tuple[int, int, str, list[tuple[int, str]]]] = {}
        self._lines: list[tuple[str, int, str, str, str]] = []
        self._df_cache: dict[str, int] = {}
        self._avg_len = 1.0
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
        self._df_cache = {}
        self._avg_len = max(1.0, sum(len(line[3]) for line in lines) / len(lines)) if lines else 1.0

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

    def search_messages(self, messages: list, wake_index: int = -1, topn: int = 8, text_limit: int = 96) -> list[dict]:
        if not isinstance(messages, list) or not messages:
            return []
        queries: list[tuple[int, dict[str, float]]] = []
        for qidx, text in enumerate(messages):
            weights = _query_weights(str(text or ""))
            if weights:
                queries.append((qidx, weights))
        if not queries:
            return []
        with self._lock:
            line_count = len(self._lines)
            if line_count == 0:
                return []
            token_targets: dict[str, list[tuple[int, float]]] = {}
            for qidx, weights in queries:
                for token, weight in weights.items():
                    token_targets.setdefault(token, []).append((qidx, weight))
            missing = [token for token in token_targets if token not in self._df_cache]
            if missing:
                counts = {token: 0 for token in missing}
                for _, _, _, lower, _ in self._lines:
                    for token in missing:
                        if token in lower:
                            counts[token] += 1
                self._df_cache.update(counts)
            active: list[tuple[str, float, list[tuple[int, float]]]] = []
            for token, targets in token_targets.items():
                df = self._df_cache.get(token, 0)
                if df <= 0:
                    continue
                idf = math.log(1 + (line_count - df + 0.5) / (df + 0.5))
                active.append((token, idf, targets))
            if not active:
                return []
            per_message: list[dict[int, float]] = [defaultdict(float) for _ in range(len(messages))]
            k1 = _BM25_K1
            b = _BM25_B
            avg_len = self._avg_len
            for line_index, (_, _, _, lower, _) in enumerate(self._lines):
                norm = k1 * (1 - b + b * len(lower) / avg_len)
                for token, idf, targets in active:
                    if token not in lower:
                        continue
                    tf = lower.count(token)
                    base = idf * (tf * (k1 + 1)) / (tf + norm)
                    for qidx, weight in targets:
                        per_message[qidx][line_index] += weight * base
            rrf: dict[int, float] = defaultdict(float)
            for qidx, scores in enumerate(per_message):
                if not scores:
                    continue
                ranked = sorted(scores.items(), key=lambda item: (item[1], self._lines[item[0]][2], self._lines[item[0]][1]), reverse=True)
                top_score = ranked[0][1] or 1.0
                weight = _BM25_WAKE_WEIGHT if qidx == wake_index else 1.0
                for rank, (line_index, score) in enumerate(ranked[:_BM25_MSG_TOP_K]):
                    if score < top_score * _BM25_THRESHOLD_RATIO:
                        break
                    rrf[line_index] += weight / (_BM25_RRF_K + rank + 1)
            if not rrf:
                return []
            today = datetime.date.today()
            scored: list[tuple[float, str, int, int]] = []
            for line_index, score in rrf.items():
                _, line_no, date_text, _, _ = self._lines[line_index]
                factor = 1.0
                try:
                    age = max(0, (today - datetime.date.fromisoformat(date_text)).days)
                    factor = 1.0 + _RECENCY_ALPHA * math.exp(-age / _RECENCY_TAU)
                except ValueError:
                    factor = 1.0
                scored.append((score * factor, date_text, line_no, line_index))
            scored.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
            hits: list[dict] = []
            for _, _, _, line_index in scored[:max(1, int(topn))]:
                rel, line_no, date_text, _, text = self._lines[line_index]
                hits.append({"path": rel + ":" + str(line_no), "date": date_text[5:], "text": _snippet(text, text_limit)})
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
