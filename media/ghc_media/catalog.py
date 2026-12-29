"""图库存储层：SQLite 元数据/向量、目录扫描、别名文件、OCR 与零样本标签辅助。"""
from __future__ import annotations

import gc
import hashlib
import json
import os
import shutil
import sqlite3
import threading
from dataclasses import dataclass

import numpy as np
from PIL import Image

IMAGE_EXTS = {"jpg", "jpeg", "png", "gif", "webp", "bmp"}
ALIAS_LIMIT = 20

VISION_TAGS = [
    "一只猫", "一只狗", "美食", "表情包", "自拍", "人物照片", "动漫插画", "风景",
    "游戏截图", "文字截图", "梗图", "宠物", "可爱", "搞笑", "聊天记录", "食物",
    "饮料", "玩具", "数码产品", "建筑", "天空", "夜景", "二次元女孩", "插画",
]
TAG_THRESHOLD = 0.20


class GhcError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status

    def to_body(self) -> dict:
        return {"ok": False, "error": {"code": self.code, "message": self.message}}


@dataclass
class LibraryPaths:
    root: str
    base: str
    config: str
    db: str
    aliases: str
    aliases_fallback: str
    legacy_index: str


def normalize_root(root: str) -> str:
    text = str(root or "").strip()
    if not text:
        raise GhcError("BAD_REQUEST", "root is required", 400)
    if not os.path.isabs(text):
        raise GhcError("BAD_REQUEST", "root must be an absolute path", 400)
    return os.path.normpath(text).replace("\\", "/")


def resolve_library(root: str, index_dir: str | None = None) -> LibraryPaths:
    root_norm = normalize_root(root)
    legacy_base = root_norm + "/.ghc-index"
    if index_dir:
        base = normalize_root(index_dir)
    else:
        base = legacy_base
    os.makedirs(base, exist_ok=True)
    paths = LibraryPaths(
        root=root_norm,
        base=base,
        config=legacy_base + "/config.json",
        db=base + "/media.db",
        aliases=base + "/aliases.json",
        aliases_fallback=legacy_base + "/aliases.json",
        legacy_index=legacy_base + "/index.json",
    )
    ensure_library_config(paths, allow_write=not index_dir)
    return paths


def ensure_library_config(paths: LibraryPaths, allow_write: bool) -> None:
    if os.path.exists(paths.config):
        return
    if not allow_write:
        return
    os.makedirs(os.path.dirname(paths.config), exist_ok=True)
    payload = {"backend": "onnx", "sources": [{"kind": "album", "type": "dir", "path": "."}]}
    with open(paths.config, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, separators=(",", ":"))


def scan_images(root: str) -> list[str]:
    if not os.path.isdir(root):
        return []
    files: list[str] = []
    for base, dirs, names in os.walk(root):
        dirs[:] = sorted(item for item in dirs if not item.startswith("."))
        for name in sorted(names):
            if name.startswith("."):
                continue
            ext = os.path.splitext(name)[1].lower().lstrip(".")
            if ext not in IMAGE_EXTS:
                continue
            full = os.path.join(base, name)
            relative = os.path.relpath(full, root).replace("\\", "/")
            files.append(relative)
    return files


def sha1_file(path: str) -> str:
    digest = hashlib.sha1()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def dup_rank(relative: str) -> int:
    if relative.startswith("quarantine/"):
        return 2
    if "/generated/" in relative:
        return 1
    return 0


def resolve_inside_root(root: str, relative: str) -> str:
    clean = str(relative or "").strip().replace("\\", "/").lstrip("/")
    full = os.path.realpath(os.path.join(root, clean))
    base = os.path.realpath(root)
    if full != base and not full.startswith(base + os.sep):
        raise GhcError("BAD_REQUEST", "path is outside library: " + str(relative), 400)
    return full


def clean_aliases(values) -> list[str]:
    result: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if text and text not in result and len(result) < ALIAS_LIMIT:
            result.append(text)
    return result


def load_aliases(paths: LibraryPaths) -> dict:
    for path in (paths.aliases, paths.aliases_fallback):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            continue
    return {}


def store_aliases(paths: LibraryPaths, mapping: dict) -> None:
    os.makedirs(os.path.dirname(paths.aliases), exist_ok=True)
    temp = paths.aliases + ".tmp"
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(mapping, handle, ensure_ascii=False, separators=(",", ":"))
    os.replace(temp, paths.aliases)


def vec_to_blob(vector) -> bytes | None:
    if vector is None:
        return None
    array = np.asarray(vector, dtype=np.float32)
    if array.size == 0:
        return None
    return array.astype(np.float16).tobytes()


def blob_to_vec(blob) -> np.ndarray | None:
    if not blob:
        return None
    array = np.frombuffer(blob, dtype=np.float16).astype(np.float32)
    return array.copy() if array.size else None


def classify_tags(image_vector: np.ndarray | None, tag_vectors: np.ndarray | None) -> list[str]:
    if image_vector is None or tag_vectors is None or len(tag_vectors) == 0:
        return []
    scores = tag_vectors @ np.asarray(image_vector, dtype=np.float32)
    order = np.argsort(-scores)[:3]
    tags: list[str] = []
    for index in order:
        if float(scores[index]) < TAG_THRESHOLD:
            break
        tags.append(VISION_TAGS[int(index)])
    return tags


class Catalog:
    """SQLite 持久层：items 表存元数据 + float16 向量 BLOB；dropped 表存同内容副本映射。"""

    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self._lock = threading.RLock()
        self._db = sqlite3.connect(db_path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.execute("PRAGMA synchronous=NORMAL")
            self._init_schema()

    def _init_schema(self) -> None:
        self._db.executescript(
            """
            CREATE TABLE IF NOT EXISTS items (
                file TEXT PRIMARY KEY,
                kind TEXT NOT NULL DEFAULT 'media',
                caption TEXT NOT NULL DEFAULT '',
                tags TEXT NOT NULL DEFAULT '[]',
                ocr TEXT NOT NULL DEFAULT '',
                category TEXT NOT NULL DEFAULT '',
                visibility TEXT NOT NULL DEFAULT 'public',
                quality REAL NOT NULL DEFAULT 0,
                favorite INTEGER NOT NULL DEFAULT 0,
                content_hash TEXT NOT NULL DEFAULT '',
                src_mtime REAL NOT NULL DEFAULT 0,
                src_size INTEGER NOT NULL DEFAULT 0,
                embedding BLOB,
                text_embedding BLOB,
                ocr_done INTEGER NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS dropped (copy TEXT PRIMARY KEY, keep TEXT NOT NULL);
            """
        )
        self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def is_empty(self) -> bool:
        with self._lock:
            row = self._db.execute("SELECT COUNT(*) AS n FROM items").fetchone()
        return int(row["n"]) == 0

    def count(self) -> int:
        with self._lock:
            row = self._db.execute("SELECT COUNT(*) AS n FROM items").fetchone()
        return int(row["n"])

    def meta_get(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def meta_set(self, key: str, value: str) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, str(value)),
            )
            self._db.commit()

    def list_items(self) -> list[dict]:
        with self._lock:
            rows = self._db.execute("SELECT * FROM items ORDER BY file").fetchall()
        items: list[dict] = []
        for row in rows:
            item = dict(row)
            try:
                item["tags"] = json.loads(item.get("tags") or "[]")
            except ValueError:
                item["tags"] = []
            item["embedding"] = blob_to_vec(item.get("embedding"))
            item["text_embedding"] = blob_to_vec(item.get("text_embedding"))
            items.append(item)
        return items

    def get_item(self, relative: str) -> dict | None:
        with self._lock:
            row = self._db.execute("SELECT * FROM items WHERE file = ?", (relative,)).fetchone()
        if not row:
            return None
        item = dict(row)
        try:
            item["tags"] = json.loads(item.get("tags") or "[]")
        except ValueError:
            item["tags"] = []
        item["embedding"] = blob_to_vec(item.get("embedding"))
        item["text_embedding"] = blob_to_vec(item.get("text_embedding"))
        return item

    def upsert_item(self, item: dict) -> None:
        tags = item.get("tags") or []
        values = (
            item["file"],
            item.get("kind", "media"),
            item.get("caption", ""),
            json.dumps(list(tags), ensure_ascii=False),
            item.get("ocr", ""),
            item.get("category", "dir"),
            item.get("visibility", "public"),
            float(item.get("quality", 0.0) or 0.0),
            1 if item.get("favorite") else 0,
            item.get("content_hash", ""),
            float(item.get("src_mtime", 0.0) or 0.0),
            int(item.get("src_size", 0) or 0),
            vec_to_blob(item.get("embedding")),
            vec_to_blob(item.get("text_embedding")),
            1 if item.get("ocr_done") else 0,
            float(item.get("updated_at", 0.0) or 0.0),
        )
        with self._lock:
            self._db.execute(
                """
                INSERT INTO items(file, kind, caption, tags, ocr, category, visibility, quality, favorite,
                                  content_hash, src_mtime, src_size, embedding, text_embedding, ocr_done, updated_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(file) DO UPDATE SET
                    kind = excluded.kind, caption = excluded.caption, tags = excluded.tags, ocr = excluded.ocr,
                    category = excluded.category, visibility = excluded.visibility, quality = excluded.quality,
                    favorite = excluded.favorite, content_hash = excluded.content_hash,
                    src_mtime = excluded.src_mtime, src_size = excluded.src_size,
                    embedding = excluded.embedding, text_embedding = excluded.text_embedding,
                    ocr_done = excluded.ocr_done, updated_at = excluded.updated_at
                """,
                values,
            )
            self._db.commit()

    def delete_item(self, relative: str) -> None:
        with self._lock:
            self._db.execute("DELETE FROM items WHERE file = ?", (relative,))
            self._db.commit()

    def find_by_hash(self, content_hash: str) -> str | None:
        if not content_hash:
            return None
        with self._lock:
            row = self._db.execute("SELECT file FROM items WHERE content_hash = ? LIMIT 1", (content_hash,)).fetchone()
        return str(row["file"]) if row else None

    def dropped_map(self) -> dict:
        with self._lock:
            rows = self._db.execute("SELECT copy, keep FROM dropped").fetchall()
        return {str(row["copy"]): str(row["keep"]) for row in rows}

    def replace_dropped(self, mapping: dict) -> None:
        with self._lock:
            self._db.execute("DELETE FROM dropped")
            self._db.executemany(
                "INSERT INTO dropped(copy, keep) VALUES(?, ?)",
                [(str(key), str(value)) for key, value in mapping.items()],
            )
            self._db.commit()

    def replace_all(self, items: list[dict], dropped: dict | None = None) -> None:
        with self._lock:
            self._db.execute("DELETE FROM items")
            for item in items:
                tags = json.dumps(list(item.get("tags") or []), ensure_ascii=False)
                self._db.execute(
                    """
                    INSERT INTO items(file, kind, caption, tags, ocr, category, visibility, quality, favorite,
                                      content_hash, src_mtime, src_size, embedding, text_embedding, ocr_done, updated_at)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["file"],
                        item.get("kind", "media"),
                        item.get("caption", ""),
                        tags,
                        item.get("ocr", ""),
                        item.get("category", "dir"),
                        item.get("visibility", "public"),
                        float(item.get("quality", 0.0) or 0.0),
                        1 if item.get("favorite") else 0,
                        item.get("content_hash", ""),
                        float(item.get("src_mtime", 0.0) or 0.0),
                        int(item.get("src_size", 0) or 0),
                        vec_to_blob(item.get("embedding")),
                        vec_to_blob(item.get("text_embedding")),
                        1 if item.get("ocr_done") else 0,
                        float(item.get("updated_at", 0.0) or 0.0),
                    ),
                )
            if dropped is not None:
                self._db.execute("DELETE FROM dropped")
                self._db.executemany(
                    "INSERT INTO dropped(copy, keep) VALUES(?, ?)",
                    [(str(key), str(value)) for key, value in dropped.items()],
                )
            self._db.commit()


class OcrRunner:
    """可选 OCR：rapidocr_onnxruntime 可用时启用，否则静默跳过。图进字出。"""

    def __init__(self, enabled: bool = True):
        self.enabled = bool(enabled)
        self._engine = None
        self._lock = threading.Lock()
        self._unavailable = False

    def _ensure_locked(self):
        if not self.enabled or self._unavailable:
            return None
        if self._engine is not None:
            return self._engine
        try:
            from rapidocr_onnxruntime import RapidOCR
        except Exception:
            self._unavailable = True
            return None
        try:
            self._engine = RapidOCR()
        except Exception:
            self._unavailable = True
            return None
        return self._engine

    def detect(self, image: Image.Image) -> str:
        with self._lock:
            engine = self._ensure_locked()
            if engine is None:
                return ""
            try:
                rgb = image.convert("RGB")
                pixels = np.ascontiguousarray(np.asarray(rgb)[:, :, ::-1])
                result, _ = engine(pixels)
                if not result:
                    return ""
                texts = [str(entry[1]).strip() for entry in result if len(entry) > 1 and str(entry[1]).strip()]
                return " ".join(texts).strip()
            except Exception:
                return ""

    def release(self) -> None:
        with self._lock:
            self._engine = None
        gc.collect()

    def status(self) -> bool:
        return self._engine is not None


def copy_file(src: str, dst: str) -> None:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copy2(src, dst)
