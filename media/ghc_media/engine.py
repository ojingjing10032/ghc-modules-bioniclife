"""检索引擎：三层融合搜索、以图搜图、识图、别名/存图/索引作业与闲置卸载。"""
from __future__ import annotations

import base64
import io
import json
import math
import os
import re
import threading
import time
import uuid
from datetime import datetime

import numpy as np
from PIL import Image, ImageOps

from . import SERVICE_NAME, __version__
from .catalog import (
    ALIAS_LIMIT,
    IMAGE_EXTS,
    VISION_TAGS,
    Catalog,
    GhcError,
    LibraryPaths,
    OcrRunner,
    classify_tags,
    clean_aliases,
    copy_file,
    dup_rank,
    load_aliases,
    normalize_root,
    resolve_inside_root,
    resolve_library,
    scan_images,
    sha1_file,
    store_aliases,
)
from .clip_backend import ClipBackend

VECTOR_IMAGE_WEIGHT = 0.75
HEX_CAPTION = re.compile(r"^[0-9a-fA-F]{24,}$")


def _is_cjk_char(char: str) -> bool:
    code = ord(char)
    return (0x3400 <= code <= 0x4DBF) or (0x4E00 <= code <= 0x9FFF) or (0x3040 <= code <= 0x30FF)


def _is_word_char(char: str) -> bool:
    return char.isalnum() and not _is_cjk_char(char)


def tokens_of(text: str) -> list[str]:
    result: list[str] = []
    lower = str(text or "").lower()
    index = 0
    size = len(lower)
    while index < size:
        char = lower[index]
        if _is_cjk_char(char):
            start = index
            while index < size and _is_cjk_char(lower[index]):
                index += 1
            for position in range(start, index):
                result.append(lower[position])
            for position in range(start, index - 1):
                result.append(lower[position : position + 2])
            continue
        if _is_word_char(char):
            start = index
            while index < size and _is_word_char(lower[index]):
                index += 1
            word = lower[start:index]
            if len(word) >= 2:
                result.append(word)
            continue
        index += 1
    return result


def meaningful_caption(caption: str) -> str:
    text = str(caption or "").strip()
    if not text or HEX_CAPTION.match(text):
        return ""
    return text[:80]


def embedding_text_of(caption: str, tags, category: str = "") -> str:
    parts: list[str] = []
    cap = meaningful_caption(caption)
    if cap:
        parts.append(cap)
    for tag in tags or []:
        text = str(tag).strip()
        if text:
            parts.append(text)
    if category and category not in ("dir", "album"):
        parts.append(str(category))
    return " ".join(parts).strip()


def _score_of(pair) -> float:
    return pair[0]


def _value_of(pair) -> float:
    return pair[1]


class _LibraryState:
    """单图库运行时缓存：元数据、向量矩阵、词频与别名。"""

    def __init__(self, paths: LibraryPaths):
        self.paths = paths
        self.catalog = Catalog(paths.db)
        self.lock = threading.RLock()
        self.loaded = False
        self.dirty = True
        self.items: list[dict] = []
        self.index_of: dict[str, int] = {}
        self.dim = 512
        self.vis_matrix = np.zeros((0, 0), dtype=np.float32)
        self.text_matrix = np.zeros((0, 0), dtype=np.float32)
        self.has_vis = np.zeros((0,), dtype=bool)
        self.has_text = np.zeros((0,), dtype=bool)
        self.eligible_public = np.ones((0,), dtype=bool)
        self.quality = np.zeros((0,), dtype=np.float32)
        self.base_meta = np.zeros((0,), dtype=np.float32)
        self.doc_tokens: list[frozenset] = []
        self.captions_lower: list[str] = []
        self.df: dict[str, int] = {}
        self.aliases: dict = {}
        self.aliases_stamp = None
        self.scan_cache: list[str] | None = None
        self.scan_at = 0.0

    @staticmethod
    def alias_stamp(paths: LibraryPaths):
        stamps = []
        for path in (paths.aliases, paths.aliases_fallback):
            try:
                stat = os.stat(path)
                stamps.append((path, stat.st_mtime, stat.st_size))
            except OSError:
                stamps.append((path, 0.0, 0))
        return tuple(stamps)

    def _refresh_aliases_locked(self) -> None:
        stamp = self.alias_stamp(self.paths)
        if stamp == self.aliases_stamp:
            return
        self.aliases = load_aliases(self.paths)
        self.aliases_stamp = stamp

    def refresh(self, dim_fallback: int = 512) -> None:
        with self.lock:
            if not self.loaded or self.dirty:
                self._build(self.catalog.list_items(), dim_fallback)
                self.loaded = True
                self.dirty = False
            self._refresh_aliases_locked()

    def _build(self, items: list[dict], dim_fallback: int) -> None:
        dim = int(dim_fallback or 512)
        for item in items:
            vector = item.get("embedding")
            if vector is not None and vector.size:
                dim = int(vector.size)
                break
        count = len(items)
        vis = np.zeros((count, dim), dtype=np.float32)
        text = np.zeros((count, dim), dtype=np.float32)
        has_vis = np.zeros((count,), dtype=bool)
        has_text = np.zeros((count,), dtype=bool)
        public = np.ones((count,), dtype=bool)
        quality = np.zeros((count,), dtype=np.float32)
        base_meta = np.zeros((count,), dtype=np.float32)
        doc_tokens: list[frozenset] = []
        captions_lower: list[str] = []
        df: dict[str, int] = {}
        index_of: dict[str, int] = {}
        for index, item in enumerate(items):
            vector = item.get("embedding")
            if vector is not None and vector.size == dim:
                vis[index] = vector
                has_vis[index] = True
            text_vector = item.get("text_embedding")
            if text_vector is not None and text_vector.size == dim:
                text[index] = text_vector
                has_text[index] = True
            public[index] = str(item.get("visibility") or "public") != "private"
            quality[index] = float(item.get("quality") or 0.0)
            base_meta[index] = 0.1 * float(quality[index]) + (0.2 if item.get("favorite") else 0.0)
            caption = str(item.get("caption") or "")
            captions_lower.append(caption.lower())
            parts = [caption]
            parts.extend(str(tag) for tag in (item.get("tags") or []))
            category = str(item.get("category") or "")
            if category:
                parts.append(category)
            token_set = frozenset(tokens_of(" ".join(parts)))
            doc_tokens.append(token_set)
            for token in token_set:
                df[token] = df.get(token, 0) + 1
            index_of[str(item["file"])] = index
        self.items = items
        self.index_of = index_of
        self.dim = dim
        self.vis_matrix = vis
        self.text_matrix = text
        self.has_vis = has_vis
        self.has_text = has_text
        self.eligible_public = public
        self.quality = quality
        self.base_meta = base_meta
        self.doc_tokens = doc_tokens
        self.captions_lower = captions_lower
        self.df = df


class Engine:
    def __init__(self, config: dict):
        self.config = dict(config or {})
        model_dir = str(self.config.get("model_dir") or "models")
        if not os.path.isabs(model_dir):
            model_dir = os.path.abspath(model_dir)
        self.model_dir = model_dir
        cache_dir = str(self.config.get("cache_dir") or "cache")
        if not os.path.isabs(cache_dir):
            cache_dir = os.path.abspath(cache_dir)
        self.cache_dir = cache_dir
        index_dir = self.config.get("index_dir") or ""
        self.default_index_dir = os.path.abspath(index_dir) if index_dir and not os.path.isabs(str(index_dir)) else (str(index_dir) or None)

        self.backend = ClipBackend(
            self.model_dir,
            intra_threads=int(self.config.get("intra_op_threads", 2) or 2),
            idle_seconds=int(self.config.get("idle_unload_seconds", 300) or 0),
            cpu_mem_arena=bool(self.config.get("cpu_mem_arena", True)),
        )
        self.ocr = OcrRunner(bool(self.config.get("ocr_enabled", True)))
        self.idle_check_seconds = max(0.2, float(self.config.get("idle_check_seconds", 5)))
        self._tag_lock = threading.Lock()
        self._states: dict[str, _LibraryState] = {}
        self._states_lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._jobs_order: list[str] = []
        self._jobs_lock = threading.Lock()
        self._ref_cache: dict[str, dict] = {}
        self._stop = threading.Event()
        self._idle_thread = threading.Thread(target=self._idle_loop, name="idle-unload", daemon=True)
        self._idle_thread.start()

    @staticmethod
    def _now_iso() -> str:
        return datetime.now().isoformat(timespec="seconds")

    @staticmethod
    def _mtime_iso(mtime: float) -> str:
        try:
            return datetime.fromtimestamp(mtime).isoformat(timespec="seconds")
        except (OverflowError, OSError, ValueError):
            return ""

    def _idle_loop(self) -> None:
        while not self._stop.wait(self.idle_check_seconds):
            try:
                self.backend.unload_if_idle()
            except Exception:
                pass

    def _effective_index_dir(self, index_dir) -> str | None:
        value = index_dir or self.default_index_dir
        if value and not os.path.isabs(str(value)):
            value = os.path.abspath(str(value))
        return value or None

    def _state(self, root: str, index_dir: str | None = None) -> _LibraryState:
        root_norm = normalize_root(root)
        effective = self._effective_index_dir(index_dir)
        key = root_norm + "|" + (normalize_root(effective) if effective else "")
        with self._states_lock:
            state = self._states.get(key)
            if state is None:
                paths = resolve_library(root_norm, effective)
                state = _LibraryState(paths)
                self._import_legacy(state)
                self._states[key] = state
            return state

    def _import_legacy(self, state: _LibraryState) -> int:
        paths = state.paths
        if not state.catalog.is_empty():
            return 0
        if not os.path.isfile(paths.legacy_index):
            return 0
        try:
            with open(paths.legacy_index, "r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return 0
        raw_items = data.get("items") if isinstance(data.get("items"), list) else []
        now = time.time()
        items: list[dict] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            file = str(raw.get("file") or "").strip()
            if not file:
                continue
            extras = raw.get("extras") if isinstance(raw.get("extras"), dict) else {}
            full = os.path.join(paths.root, file.replace("/", os.sep))
            try:
                stat = os.stat(full)
                mtime = float(stat.st_mtime)
                size = int(stat.st_size)
            except OSError:
                mtime = 0.0
                size = 0
            tags = [str(tag).strip() for tag in (raw.get("tags") or []) if str(tag).strip()]
            items.append(
                {
                    "file": file,
                    "kind": str(raw.get("kind") or "media"),
                    "caption": str(raw.get("caption") or ""),
                    "tags": tags,
                    "ocr": str(raw.get("ocr") or ""),
                    "category": str(extras.get("category") or raw.get("category") or "dir"),
                    "visibility": str(extras.get("visibility") or raw.get("visibility") or "public"),
                    "quality": float(extras.get("quality", raw.get("quality", 0.0)) or 0.0),
                    "favorite": 1 if extras.get("favorite", raw.get("favorite", False)) else 0,
                    "content_hash": str(extras.get("contentHash") or raw.get("content_hash") or ""),
                    "src_mtime": mtime,
                    "src_size": size,
                    "embedding": None,
                    "text_embedding": None,
                    "ocr_done": 1,
                    "updated_at": now,
                }
            )
        dropped = data.get("dropped") if isinstance(data.get("dropped"), dict) else {}
        state.catalog.replace_all(items, dropped)
        state.catalog.meta_set("legacy_imported", paths.legacy_index)
        return len(items)

    def _ensure_tag_bank(self) -> np.ndarray:
        path = os.path.join(self.cache_dir, "tag_bank.npz")
        model_id = self.backend.model_id
        with self._tag_lock:
            if os.path.isfile(path):
                try:
                    data = np.load(path, allow_pickle=False)
                    vectors = np.asarray(data["vectors"], dtype=np.float32)
                    saved_id = str(data["model_id"])
                    if saved_id == model_id and vectors.ndim == 2 and vectors.shape[0] == len(VISION_TAGS):
                        return vectors
                except Exception:
                    pass
            vectors = [self.backend.embed_text(label) for label in VISION_TAGS]
            matrix = np.stack(vectors).astype(np.float32)
            norms = np.linalg.norm(matrix, axis=1, keepdims=True)
            matrix = matrix / np.maximum(norms, 1e-12)
            os.makedirs(self.cache_dir, exist_ok=True)
            temp = path + ".tmp.npz"
            np.savez(temp, vectors=matrix, model_id=np.array(model_id, dtype=np.str_))
            os.replace(temp, path)
            return matrix

    def _visible_files(self, state: _LibraryState) -> list[str]:
        now = time.monotonic()
        if state.scan_cache is not None and now - state.scan_at <= 10.0:
            return state.scan_cache
        files = scan_images(state.paths.root)
        dropped = state.catalog.dropped_map()
        visible = [item for item in files if item not in dropped]
        state.scan_cache = visible
        state.scan_at = now
        return visible

    def release(self) -> None:
        self._stop.set()
        self.backend.release()
        self.ocr.release()
        with self._states_lock:
            for state in self._states.values():
                state.catalog.close()
            self._states.clear()

    def health(self) -> dict:
        with self._jobs_lock:
            pending = sum(1 for job in self._jobs.values() if job.get("state") == "pending")
            running = sum(1 for job in self._jobs.values() if job.get("state") == "running")
        return {
            "ok": True,
            "service": SERVICE_NAME,
            "version": __version__,
            "models": self.backend.status(),
            "queue": {"pending": pending, "running": running},
            "ocr": self.ocr.status(),
        }

    def unload_models(self) -> dict:
        self.backend.release()
        self.ocr.release()
        return {"ok": True, "models": self.backend.status()}

    def _text_layer_hits(self, state: _LibraryState, query: str, kind: str, include_private: bool) -> list:
        hits: list = []
        items = state.items
        for path, values in state.aliases.items():
            best = 0.0
            for value in values or []:
                alias = str(value).strip()
                if not alias:
                    continue
                if alias == query:
                    best = max(best, 0.95)
                elif alias in query or query in alias:
                    best = max(best, 0.9)
            if best > 0:
                hits.append((best, {"path": path, "name": path.rsplit("/", 1)[-1], "match": "alias"}))
        need_ocr = len(query) >= 2
        for item in items:
            path = str(item["file"])
            if kind and str(item.get("kind") or "") != kind:
                continue
            if not include_private and str(item.get("visibility") or "public") == "private":
                continue
            ocr = str(item.get("ocr") or "")
            if need_ocr and ocr and query in ocr:
                hits.append((0.85, {"path": path, "name": path.rsplit("/", 1)[-1], "match": "ocr"}))
            best = 0.0
            for tag in item.get("tags") or []:
                text = str(tag).strip()
                if not text:
                    continue
                if text == query:
                    best = max(best, 0.82)
                elif len(query) >= 2 and (query in text or (len(text) >= 2 and text in query)):
                    best = max(best, 0.78)
            if best > 0:
                hits.append((best, {"path": path, "name": path.rsplit("/", 1)[-1], "match": "tag"}))
        hits.sort(key=_score_of, reverse=True)
        return hits

    def _meta_scores(self, state: _LibraryState, query: str) -> np.ndarray:
        meta = state.base_meta.copy()
        query_tokens = set(tokens_of(query))
        if not query_tokens or not state.items:
            return meta
        total = max(1, len(state.items))
        df = state.df
        for index, doc_tokens in enumerate(state.doc_tokens):
            score = 0.0
            hits = 0
            caption = state.captions_lower[index]
            for token in query_tokens:
                if token not in doc_tokens:
                    continue
                hits += 1
                score += math.log(1.0 + total / (1.0 + df.get(token, 0)))
                if token in caption:
                    score += 0.2
            if hits:
                meta[index] += score
        return meta

    def _append_vector_rows(self, state: _LibraryState, query: str, kind: str, include_private: bool,
                            min_quality: float, limit: int, rows: list, seen: set) -> None:
        if state.vis_matrix.shape[0] == 0 or state.dim <= 0:
            return
        eligible = state.eligible_public.copy() if not include_private else np.ones((len(state.items),), dtype=bool)
        eligible &= state.has_vis | state.has_text
        if kind:
            eligible &= np.asarray([str(item.get("kind") or "") == kind for item in state.items], dtype=bool)
        if min_quality > 0:
            eligible &= state.quality >= float(min_quality)
        if not bool(eligible.any()):
            return
        query_vector = self.backend.embed_text(query)
        dim = state.dim
        if query_vector.size != dim:
            if query_vector.size > dim:
                query_vector = query_vector[:dim]
            else:
                query_vector = np.pad(query_vector, (0, dim - query_vector.size))
        image_scores = state.vis_matrix @ query_vector
        text_scores = state.text_matrix @ query_vector
        vector_scores = np.where(
            state.has_text,
            VECTOR_IMAGE_WEIGHT * image_scores + (1.0 - VECTOR_IMAGE_WEIGHT) * text_scores,
            image_scores,
        )
        meta = self._meta_scores(state, query)
        final_scores = 0.7 * vector_scores + 0.3 * np.minimum(1.0, meta / 20.0)
        order = np.argsort(-final_scores, kind="stable")
        items = state.items
        for position in order:
            if len(rows) >= limit:
                break
            index = int(position)
            if not bool(eligible[index]):
                continue
            item = items[index]
            path = str(item["file"])
            if path in seen:
                continue
            seen.add(path)
            rows.append(
                {
                    "path": path,
                    "name": path.rsplit("/", 1)[-1],
                    "score": round(float(final_scores[index]), 6),
                    "match": "vector",
                }
            )

    def search(self, root: str, text: str, top: int = 24, kind: str = "", include_private: bool = False,
               min_quality: float = 0.0, index_dir: str | None = None) -> dict:
        query = str(text or "").strip()
        if not query:
            raise GhcError("BAD_REQUEST", "text is required", 400)
        root_norm = normalize_root(root)
        if not os.path.isdir(root_norm):
            raise GhcError("BAD_REQUEST", "root directory not found: " + root_norm, 400)
        state = self._state(root_norm, index_dir)
        state.refresh(self.backend.dim)
        limit = max(1, min(50, int(top or 24)))
        hits = self._text_layer_hits(state, query, kind, include_private)
        rows: list = []
        seen: set = set()
        for score, row in hits:
            path = row["path"]
            if path in seen:
                continue
            if len(rows) >= limit:
                break
            seen.add(path)
            row["score"] = round(float(score), 6)
            rows.append(row)
        if len(rows) < limit:
            self._append_vector_rows(state, query, kind, include_private, min_quality, limit, rows, seen)
        return {"ok": True, "root": state.paths.root, "rows": rows}

    def similar(self, root: str, image: str, top: int = 12, kind: str = "", include_private: bool = False,
                index_dir: str | None = None) -> dict:
        root_norm = normalize_root(root)
        if not os.path.isdir(root_norm):
            raise GhcError("BAD_REQUEST", "root directory not found: " + root_norm, 400)
        state = self._state(root_norm, index_dir)
        state.refresh(self.backend.dim)
        limit = max(1, min(50, int(top or 12)))
        value = str(image or "").strip()
        if not value:
            raise GhcError("BAD_REQUEST", "image is required", 400)
        if value.lower().startswith("data:"):
            payload = value.split(",", 1)[1] if "," in value else ""
            try:
                raw = base64.b64decode(payload)
                with Image.open(io.BytesIO(raw)) as handle:
                    picture = handle.convert("RGB")
            except Exception as exc:
                raise GhcError("BAD_REQUEST", "image decode failed: " + str(exc), 400)
            query_vector = self.backend.embed_image(picture)
        else:
            full = resolve_inside_root(state.paths.root, value)
            if not os.path.isfile(full):
                raise GhcError("BAD_REQUEST", "图片不存在（需 data URL 或图库内相对路径）：" + value, 400)
            query_vector = self.backend.embed_image(full)
        rows: list = []
        if state.vis_matrix.shape[0] > 0 and state.dim > 0:
            dim = state.dim
            if query_vector.size != dim:
                if query_vector.size > dim:
                    query_vector = query_vector[:dim]
                else:
                    query_vector = np.pad(query_vector, (0, dim - query_vector.size))
            scores = state.vis_matrix @ query_vector
            eligible = state.has_vis.copy()
            if not include_private:
                eligible &= state.eligible_public
            if kind:
                eligible &= np.asarray([str(item.get("kind") or "") == kind for item in state.items], dtype=bool)
            order = np.argsort(-scores, kind="stable")
            items = state.items
            for position in order:
                if len(rows) >= limit:
                    break
                index = int(position)
                if not bool(eligible[index]):
                    continue
                path = str(items[index]["file"])
                rows.append({"path": path, "name": path.rsplit("/", 1)[-1], "score": round(float(scores[index]), 6)})
        return {"ok": True, "root": state.paths.root, "rows": rows}

    def _ref_vectors(self, ref_path: str):
        if not os.path.isabs(ref_path) or not os.path.isfile(ref_path):
            return None, None, False
        try:
            stat = os.stat(ref_path)
        except OSError:
            return None, None, False
        cached = self._ref_cache.get(ref_path)
        if cached and cached.get("mtime") == stat.st_mtime and cached.get("size") == stat.st_size:
            return cached["full"], cached["center"], True
        try:
            with Image.open(ref_path) as handle:
                picture = handle.convert("RGB")
            full = self.backend.embed_image(picture)
            center = self.backend.embed_image_center(picture, 0.6)
        except Exception:
            return None, None, False
        if len(self._ref_cache) > 256:
            self._ref_cache.clear()
        self._ref_cache[ref_path] = {"mtime": stat.st_mtime, "size": stat.st_size, "full": full, "center": center}
        return full, center, True

    def identify(self, path: str, refs=None) -> dict:
        file_path = str(path or "").strip()
        if not file_path or not os.path.isabs(file_path) or not os.path.isfile(file_path):
            raise GhcError("BAD_REQUEST", "path 必须是存在的绝对文件路径", 400)
        try:
            stat = os.stat(file_path)
            with Image.open(file_path) as handle:
                picture = handle.convert("RGB")
        except Exception as exc:
            raise GhcError("BAD_REQUEST", "图片读取失败: " + str(exc), 400)
        ocr_text = ""
        if self.ocr.enabled:
            try:
                with Image.open(file_path) as handle:
                    ocr_picture = ImageOps.exif_transpose(handle).convert("RGB")
                ocr_text = self.ocr.detect(ocr_picture).strip()
            except Exception:
                ocr_text = ""
        tags: list[str] = []
        matches: list = []
        ref_count = 0
        backend_name = ""
        backend_error = ""
        visual_full = None
        try:
            visual_full = self.backend.embed_image(picture)
            backend_name = "onnx"
            tag_matrix = self._ensure_tag_bank()
            tags = classify_tags(visual_full, tag_matrix)
        except Exception as exc:
            backend_error = str(exc)
        if visual_full is not None and isinstance(refs, list) and refs:
            best: dict[str, float] = {}
            used = 0
            visual_center = None
            for ref in refs[:64]:
                if not isinstance(ref, dict):
                    continue
                name = str(ref.get("name") or "").strip()
                if not name:
                    continue
                paths = [str(item).strip() for item in (ref.get("paths") or []) if str(item).strip()]
                single = str(ref.get("path") or "").strip()
                if not paths and single:
                    paths = [single]
                for ref_path in paths:
                    ref_full, ref_center, ok = self._ref_vectors(ref_path)
                    if not ok:
                        continue
                    score = float(np.dot(visual_full, ref_full))
                    if ref_center is not None and float(np.linalg.norm(ref_center)) > 0:
                        if visual_center is None:
                            visual_center = self.backend.embed_image_center(picture, 0.6)
                        score = max(score, float(np.dot(visual_center, ref_center)))
                    if score > best.get(name, -2.0):
                        best[name] = score
                    used += 1
            ref_count = used
            ordered = sorted(best.items(), key=_value_of, reverse=True)
            for name, score in ordered[:10]:
                matches.append({"name": name, "score": round(float(score), 6)})
        result = {
            "ok": True,
            "path": file_path,
            "size": int(stat.st_size),
            "ocr": ocr_text,
            "tags": tags,
            "matches": matches,
            "refCount": ref_count,
            "backend": backend_name,
        }
        if backend_error:
            result["backendError"] = backend_error
        return result

    def set_aliases(self, root: str, path: str, aliases, index_dir: str | None = None) -> dict:
        state = self._state(root, index_dir)
        relative = str(path or "").strip().replace("\\", "/")
        dropped = state.catalog.dropped_map()
        if relative in dropped:
            relative = dropped[relative]
        full = resolve_inside_root(state.paths.root, relative)
        if not relative or not os.path.isfile(full):
            raise GhcError("BAD_REQUEST", "image not found in library: " + relative, 400)
        clean = clean_aliases(aliases)
        mapping = load_aliases(state.paths)
        if clean:
            mapping[relative] = clean
        else:
            mapping.pop(relative, None)
        store_aliases(state.paths, mapping)
        state.aliases = mapping
        state.aliases_stamp = state.alias_stamp(state.paths)
        return {"ok": True, "path": relative, "aliases": clean}

    def get_aliases(self, root: str, path: str = "", index_dir: str | None = None) -> dict:
        state = self._state(root, index_dir)
        mapping = load_aliases(state.paths)
        relative = str(path or "").strip().replace("\\", "/")
        if not relative:
            return {"ok": True, "aliases": mapping}
        return {"ok": True, "path": relative, "aliases": mapping.get(relative, [])}

    def status(self, root: str, index_dir: str | None = None) -> dict:
        root_norm = normalize_root(root)
        if not os.path.isdir(root_norm):
            return {"albumDir": root_norm, "exists": False, "imageCount": 0}
        state = self._state(root_norm, index_dir)
        files = self._visible_files(state)
        return {"albumDir": state.paths.root, "exists": True, "imageCount": len(files)}

    def list_album(self, root: str, offset: int = 0, limit: int = 60, tag: str = "",
                   index_dir: str | None = None) -> dict:
        size = max(1, min(200, int(limit or 60)))
        start = max(0, int(offset or 0))
        root_norm = normalize_root(root)
        if not os.path.isdir(root_norm):
            return {"albumDir": root_norm, "total": 0, "offset": start, "limit": size, "rows": []}
        state = self._state(root_norm, index_dir)
        state.refresh(self.backend.dim)
        needle_tag = str(tag or "").strip()
        files = self._visible_files(state)
        item_by_file = {str(item["file"]): item for item in state.items}
        entries: list = []
        for path in files:
            item = item_by_file.get(path)
            if needle_tag and (item is None or needle_tag not in (item.get("tags") or [])):
                continue
            full = state.paths.root + "/" + path
            try:
                stat = os.stat(full)
                entries.append((stat.st_mtime, path, stat))
            except OSError:
                continue
        entries.sort(key=_score_of, reverse=True)
        rows: list = []
        for mtime, path, stat in entries[start : start + size]:
            item = item_by_file.get(path)
            tags = list(item.get("tags") or []) if item else []
            rows.append(
                {
                    "path": path,
                    "name": path.rsplit("/", 1)[-1],
                    "dir": path.rsplit("/", 1)[0] if "/" in path else "",
                    "size": int(stat.st_size),
                    "mtime": self._mtime_iso(mtime),
                    "tags": tags,
                }
            )
        return {"albumDir": state.paths.root, "total": len(entries), "offset": start, "limit": size, "rows": rows}

    def tags(self, root: str, index_dir: str | None = None) -> dict:
        root_norm = normalize_root(root)
        if not os.path.isdir(root_norm):
            return {"ok": True, "tags": []}
        state = self._state(root_norm, index_dir)
        state.refresh(self.backend.dim)
        counts: dict[str, int] = {}
        for item in state.items:
            for tag in item.get("tags") or []:
                text = str(tag).strip()
                if text:
                    counts[text] = counts.get(text, 0) + 1
        ordered = sorted(counts.items(), key=_value_of, reverse=True)
        return {"ok": True, "tags": [{"name": name, "count": count} for name, count in ordered]}

    def detail(self, root: str, path: str, index_dir: str | None = None) -> dict:
        relative = str(path or "").strip().replace("\\", "/")
        root_norm = normalize_root(root)
        if not os.path.isdir(root_norm):
            return {"ok": True, "path": relative, "name": relative.rsplit("/", 1)[-1],
                    "dir": relative.rsplit("/", 1)[0] if "/" in relative else "", "size": 0,
                    "mtime": "", "tags": [], "aliases": [], "ocr": ""}
        state = self._state(root_norm, index_dir)
        state.refresh(self.backend.dim)
        full = resolve_inside_root(state.paths.root, relative)
        try:
            stat = os.stat(full)
            size = int(stat.st_size)
            mtime = self._mtime_iso(stat.st_mtime)
        except OSError:
            size = 0
            mtime = ""
        item = state.index_of.get(relative)
        if item is not None:
            entry = state.items[item]
        else:
            entry = state.catalog.get_item(relative) or {}
        aliases = list(state.aliases.get(relative) or [])
        return {
            "ok": True,
            "path": relative,
            "name": relative.rsplit("/", 1)[-1],
            "dir": relative.rsplit("/", 1)[0] if "/" in relative else "",
            "size": size,
            "mtime": mtime,
            "tags": list(entry.get("tags") or []),
            "aliases": aliases,
            "ocr": str(entry.get("ocr") or ""),
        }

    def save_image(self, root: str, src: str, name: str = "", aliases=None, index_dir: str | None = None) -> dict:
        state = self._state(root, index_dir)
        paths = state.paths
        source = str(src or "").strip()
        if not source or not os.path.isfile(source):
            raise GhcError("BAD_REQUEST", "src must be a local image file: " + source, 400)
        suffix = os.path.splitext(source)[1].lower().lstrip(".")
        if suffix not in IMAGE_EXTS:
            raise GhcError("BAD_REQUEST", "src must be a local image file: " + source, 400)
        content_hash = sha1_file(source)
        existing = state.catalog.find_by_hash(content_hash)
        existed = existing is not None
        if existed:
            relative = existing
        else:
            file_name = os.path.basename(str(name or "").replace("\\", "/").strip())
            file_name = re.sub(r'[\\/:*?"<>|]', "_", file_name)
            if not file_name or os.path.splitext(file_name)[1].lower().lstrip(".") not in IMAGE_EXTS:
                file_name = content_hash[:16] + "." + suffix
            os.makedirs(paths.root + "/未整理", exist_ok=True)
            if os.path.exists(paths.root + "/未整理/" + file_name):
                file_name = content_hash[:16] + "_" + file_name
            relative = "未整理/" + file_name
            copy_file(source, paths.root + "/" + relative)
        mapping = load_aliases(paths)
        merged = clean_aliases(mapping.get(relative) or [])
        changed = False
        for alias in clean_aliases(aliases):
            if alias not in merged and len(merged) < ALIAS_LIMIT:
                merged.append(alias)
                changed = True
        if changed:
            mapping[relative] = merged
            store_aliases(paths, mapping)
            state.aliases = mapping
            state.aliases_stamp = state.alias_stamp(paths)
        result = {"ok": True, "existed": existed, "path": relative, "aliases": merged}
        if not existed:
            state.scan_at = 0.0
            result["jobId"] = self.start_index_job(root, index_dir=index_dir)
        return result

    def _migrate_aliases(self, paths: LibraryPaths, dropped: dict) -> None:
        if not dropped:
            return
        mapping = load_aliases(paths)
        changed = False
        for copy_path, keep_path in dropped.items():
            if copy_path not in mapping:
                continue
            merged = clean_aliases(list(mapping.get(keep_path) or []) + list(mapping.get(copy_path) or []))
            if merged:
                mapping[keep_path] = merged
            else:
                mapping.pop(keep_path, None)
            mapping.pop(copy_path, None)
            changed = True
        if changed:
            store_aliases(paths, mapping)

    def _set_progress(self, job_id, done: int, total: int) -> None:
        if not job_id:
            return
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job["progress"] = {"done": int(done), "total": int(total)}

    def start_index_job(self, root: str, force: bool = False, include_private: bool = False,
                        index_dir: str | None = None) -> str:
        root_norm = normalize_root(root)
        if not os.path.isdir(root_norm):
            raise GhcError("BAD_REQUEST", "root directory not found: " + root_norm, 400)
        job_id = uuid.uuid4().hex[:16]
        job = {
            "id": job_id,
            "state": "pending",
            "error": "",
            "startedAt": self._now_iso(),
            "finishedAt": "",
            "progress": {"done": 0, "total": 0},
        }
        with self._jobs_lock:
            self._jobs[job_id] = job
            self._jobs_order.append(job_id)
        thread = threading.Thread(
            target=self._run_index_job,
            args=(job_id, root_norm, force, include_private, index_dir),
            name="index-" + job_id,
            daemon=True,
        )
        thread.start()
        return job_id

    def _run_index_job(self, job_id: str, root: str, force: bool, include_private: bool, index_dir) -> None:
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job["state"] = "running"
        try:
            self.index_library(root, force=force, include_private=include_private, index_dir=index_dir, job_id=job_id)
            with self._jobs_lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    job["state"] = "done"
                    job["finishedAt"] = self._now_iso()
        except Exception as exc:
            with self._jobs_lock:
                job = self._jobs.get(job_id)
                if job is not None:
                    job["state"] = "failed"
                    job["error"] = str(exc)
                    job["finishedAt"] = self._now_iso()

    def get_job(self, job_id: str) -> dict | None:
        with self._jobs_lock:
            job = self._jobs.get(str(job_id))
            if job is None:
                return None
            copy = dict(job)
            copy["progress"] = dict(job.get("progress") or {})
            return copy

    def list_jobs(self) -> list[dict]:
        with self._jobs_lock:
            result: list[dict] = []
            for job_id in self._jobs_order:
                job = self._jobs.get(job_id)
                if job is not None:
                    copy = dict(job)
                    copy["progress"] = dict(job.get("progress") or {})
                    result.append(copy)
            return result

    def index_library(self, root: str, force: bool = False, include_private: bool = False,
                      index_dir: str | None = None, job_id: str | None = None) -> dict:
        root_norm = normalize_root(root)
        if not os.path.isdir(root_norm):
            raise GhcError("BAD_REQUEST", "root directory not found: " + root_norm, 400)
        state = self._state(root_norm, index_dir)
        paths = state.paths
        old_items = state.catalog.list_items()
        old_by_file = {str(item["file"]): item for item in old_items}
        files = scan_images(paths.root)
        info: dict[str, tuple[float, int]] = {}
        hash_of: dict[str, str] = {}
        for file in files:
            full = paths.root + "/" + file
            try:
                stat = os.stat(full)
            except OSError:
                continue
            mtime = float(stat.st_mtime)
            size = int(stat.st_size)
            info[file] = (mtime, size)
            old = old_by_file.get(file)
            stored_hash = str(old.get("content_hash") or "") if old else ""
            if old and stored_hash and abs(float(old.get("src_mtime") or 0) - mtime) < 1e-3 and int(old.get("src_size") or 0) == size:
                hash_of[file] = stored_hash
            else:
                hash_of[file] = sha1_file(full)
        keep_by_hash: dict[str, str] = {}
        for file in files:
            content_hash = hash_of.get(file) or ""
            if not content_hash:
                continue
            keep = keep_by_hash.get(content_hash)
            if keep is None:
                keep_by_hash[content_hash] = file
                continue
            keep_rank = dup_rank(keep)
            file_rank = dup_rank(file)
            if file_rank < keep_rank or (file_rank == keep_rank and file < keep):
                keep_by_hash[content_hash] = file
        dropped: dict[str, str] = {}
        active: list[str] = []
        for file in files:
            content_hash = hash_of.get(file) or ""
            if content_hash:
                keep = keep_by_hash[content_hash]
                if keep != file:
                    dropped[file] = keep
                    continue
            active.append(file)
        state.catalog.replace_dropped(dropped)
        self._migrate_aliases(paths, dropped)
        if dropped:
            state.aliases_stamp = None
        active_set = set(active)
        for file in old_by_file:
            if file not in active_set:
                state.catalog.delete_item(file)
        total = len(active)
        processed = 0
        embedded = 0
        ocr_count = 0
        reused = 0
        errors: list[str] = []
        tag_matrix = None
        tag_attempted = False
        self._set_progress(job_id, 0, total)
        for file in active:
            processed += 1
            old = old_by_file.get(file)
            mtime, size = info.get(file, (0.0, 0))
            full = paths.root + "/" + file
            unchanged = (
                old is not None
                and abs(float(old.get("src_mtime") or 0) - mtime) < 1e-3
                and int(old.get("src_size") or 0) == size
            )
            embedding = old.get("embedding") if old else None
            text_embedding = old.get("text_embedding") if old else None
            caption = str(old.get("caption") if old else os.path.splitext(os.path.basename(file))[0])
            tags = list(old.get("tags") or []) if old else []
            ocr = str(old.get("ocr") or "") if old else ""
            ocr_done = bool(old.get("ocr_done")) if old else False
            kind = str(old.get("kind") or "media") if old else "media"
            category = str(old.get("category") or "dir") if old else "dir"
            visibility = str(old.get("visibility") or "public") if old else "public"
            quality = float(old.get("quality") or 0.0) if old else 0.0
            favorite = int(old.get("favorite") or 0) if old else 0
            content_hash = hash_of.get(file) or (str(old.get("content_hash") or "") if old else "")
            changed = False
            if force or not unchanged or embedding is None:
                try:
                    embedding = self.backend.embed_image(full)
                    embedded += 1
                    changed = True
                    if not tag_attempted:
                        tag_attempted = True
                        try:
                            tag_matrix = self._ensure_tag_bank()
                        except Exception:
                            tag_matrix = None
                    if tag_matrix is not None:
                        new_tags = classify_tags(embedding, tag_matrix)
                        if new_tags:
                            tags = new_tags
                    text = embedding_text_of(caption, tags, category)
                    text_embedding = self.backend.embed_text(text) if text else None
                except Exception as exc:
                    errors.append(file + ": " + str(exc))
            if not ocr_done and self.ocr.enabled:
                try:
                    with Image.open(full) as handle:
                        ocr_picture = ImageOps.exif_transpose(handle).convert("RGB")
                    ocr = self.ocr.detect(ocr_picture) or ""
                    ocr_done = True
                    ocr_count += 1
                    changed = True
                except Exception as exc:
                    errors.append(file + " ocr: " + str(exc))
                    ocr_done = True
                    changed = True
            if unchanged and not force and not changed and old is not None:
                reused += 1
                self._set_progress(job_id, processed, total)
                continue
            item = {
                "file": file,
                "kind": kind,
                "caption": caption,
                "tags": tags,
                "ocr": ocr,
                "category": category,
                "visibility": visibility,
                "quality": quality,
                "favorite": favorite,
                "content_hash": content_hash,
                "src_mtime": mtime,
                "src_size": size,
                "embedding": embedding,
                "text_embedding": text_embedding,
                "ocr_done": 1 if ocr_done else 0,
                "updated_at": time.time(),
            }
            state.catalog.upsert_item(item)
            self._set_progress(job_id, processed, total)
        state.dirty = True
        state.scan_at = 0.0
        state.catalog.meta_set("indexed_at", self._now_iso())
        return {
            "ok": True,
            "backend": "onnx",
            "count": total,
            "embedded": embedded,
            "reused": reused,
            "ocr": ocr_count,
            "dropped": len(dropped),
            "errorCount": len(errors),
            "errors": errors[:10],
            "incremental": not force,
        }
