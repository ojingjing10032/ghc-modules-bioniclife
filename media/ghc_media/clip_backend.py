"""中文 CLIP ONNX 推理后端：BERT 分词、图像预处理、分塔懒加载与闲置卸载。"""
from __future__ import annotations

import gc
import json
import os
import threading
import time
from collections import OrderedDict
from pathlib import Path

import numpy as np
from PIL import Image, ImageFile

import onnxruntime as ort

ImageFile.LOAD_TRUNCATED_IMAGES = True

_DEFAULT_MEAN = (0.48145466, 0.4578275, 0.40821073)
_DEFAULT_STD = (0.26862954, 0.26130258, 0.27577711)
_EMBED_CACHE_MAX = 256


class ClipBackend:
    """文本塔与视觉塔分开懒加载，各自独立锁与闲置卸载。"""

    def __init__(self, model_dir: str, intra_threads: int = 2, idle_seconds: int = 300, cpu_mem_arena: bool = True):
        self.model_dir = str(Path(model_dir).resolve())
        self.intra_threads = max(1, int(intra_threads or 1))
        self.idle_seconds = max(0, int(idle_seconds or 0))
        self.cpu_mem_arena = bool(cpu_mem_arena)

        config_path = os.path.join(self.model_dir, "model_config.json")
        with open(config_path, "r", encoding="utf-8") as handle:
            self._config = json.load(handle)
        self.model_id = str(self._config.get("model_id") or self._config.get("family") or "unknown")

        text_config = self._config.get("text", {})
        image_config = self._config.get("image", {})
        preprocess = image_config.get("preprocess", {})
        self._context_length = max(8, int(text_config.get("context_length", 52)))
        self._image_size = int(preprocess.get("image_size", 224))
        self._mean = np.asarray(preprocess.get("mean", _DEFAULT_MEAN), dtype=np.float32).reshape(3)
        self._std = np.asarray(preprocess.get("std", _DEFAULT_STD), dtype=np.float32).reshape(3)
        self._text_path = os.path.join(self.model_dir, str(text_config.get("onnx", "text.onnx")))
        self._visual_path = os.path.join(self.model_dir, str(image_config.get("onnx", "visual.onnx")))
        self._text_output_cfg = str(text_config.get("output_name", ""))
        self._visual_output_cfg = str(image_config.get("output_name", ""))
        self._text_input_cfg = text_config.get("input", {})

        self._vocab = self._load_vocab(os.path.join(self.model_dir, str(text_config.get("tokenizer", "vocab.txt"))))
        self._pad_id = self._vocab.get("[PAD]", 0)
        self._unk_id = self._vocab.get("[UNK]", 100)
        self._cls_id = self._vocab.get("[CLS]", 101)
        self._sep_id = self._vocab.get("[SEP]", 102)

        self._text = None
        self._visual = None
        self._text_input_names: list[str] = []
        self._visual_input_name = ""
        self._text_output_name = ""
        self._visual_output_name = ""
        self._text_lock = threading.Lock()
        self._visual_lock = threading.Lock()
        self._text_last = 0.0
        self._visual_last = 0.0
        self._text_cache: OrderedDict[str, np.ndarray] = OrderedDict()
        self._dim = int(self._config.get("embedding_dim") or 512)

    @staticmethod
    def _load_vocab(path: str) -> dict[str, int]:
        vocab: dict[str, int] = {}
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.read().split("\n")
        for index, line in enumerate(lines):
            token = line[:-1] if line.endswith("\r") else line
            if token and token not in vocab:
                vocab[token] = index
        return vocab

    @staticmethod
    def _is_cjk(char: str) -> bool:
        code = ord(char)
        return (0x3400 <= code <= 0x4DBF) or (0x4E00 <= code <= 0x9FFF) or (0x3040 <= code <= 0x30FF)

    def _flush_word(self, word: str, ids: list[int]) -> None:
        if not word:
            return
        size = len(word)
        start = 0
        while start < size:
            found = False
            for end in range(size, start, -1):
                piece = word[start:end]
                if start > 0:
                    piece = "##" + piece
                token_id = self._vocab.get(piece)
                if token_id is not None:
                    ids.append(token_id)
                    start = end
                    found = True
                    break
            if not found:
                ids.append(self._unk_id)
                break

    def tokenize(self, text: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        ids: list[int] = []
        word = ""
        for char in text.lower():
            if char.isspace():
                self._flush_word(word, ids)
                word = ""
                continue
            if self._is_cjk(char):
                self._flush_word(word, ids)
                word = ""
                ids.append(self._vocab.get(char, self._unk_id))
                continue
            if char.isalnum():
                word += char
                continue
            self._flush_word(word, ids)
            word = ""
            ids.append(self._vocab.get(char, self._unk_id))
        self._flush_word(word, ids)

        max_length = self._context_length
        tokens = [self._cls_id] + ids[: max(0, max_length - 2)] + [self._sep_id]
        input_ids = np.full((1, max_length), self._pad_id, dtype=np.int64)
        mask = np.zeros((1, max_length), dtype=np.int64)
        types = np.zeros((1, max_length), dtype=np.int64)
        count = min(len(tokens), max_length)
        input_ids[0, :count] = tokens[:count]
        mask[0, :count] = 1
        return input_ids, mask, types

    def _session_options(self) -> ort.SessionOptions:
        options = ort.SessionOptions()
        options.intra_op_num_threads = self.intra_threads
        options.inter_op_num_threads = 1
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        options.enable_cpu_mem_arena = self.cpu_mem_arena
        options.enable_mem_pattern = self.cpu_mem_arena
        return options

    @staticmethod
    def _pick_output(session, configured: str) -> str:
        names = [item.name for item in session.get_outputs()]
        if configured and configured in names:
            return configured
        return names[0]

    @staticmethod
    def _normalize(vector: np.ndarray) -> np.ndarray:
        vector = np.asarray(vector, dtype=np.float32)
        norm = float(np.linalg.norm(vector))
        if norm > 0:
            vector = vector / norm
        return vector

    def _ensure_text_locked(self) -> None:
        if self._text is not None:
            return
        self._text = ort.InferenceSession(self._text_path, self._session_options(), providers=["CPUExecutionProvider"])
        self._text_input_names = [item.name for item in self._text.get_inputs()]
        self._text_output_name = self._pick_output(self._text, self._text_output_cfg)

    def _ensure_visual_locked(self) -> None:
        if self._visual is not None:
            return
        self._visual = ort.InferenceSession(self._visual_path, self._session_options(), providers=["CPUExecutionProvider"])
        self._visual_input_name = self._visual.get_inputs()[0].name
        self._visual_output_name = self._pick_output(self._visual, self._visual_output_cfg)

    def embed_text(self, text: str) -> np.ndarray:
        with self._text_lock:
            cached = self._text_cache.get(text)
            if cached is not None:
                self._text_cache.move_to_end(text)
                self._text_last = time.monotonic()
                return cached
            input_ids, mask, types = self.tokenize(text)
            self._ensure_text_locked()
            names = self._text_input_names
            configured = [
                str(self._text_input_cfg.get("input_ids_name", "")),
                str(self._text_input_cfg.get("attention_mask_name", "")),
                str(self._text_input_cfg.get("token_type_ids_name", "")),
            ]
            arrays = [input_ids, mask, types]
            feeds: dict[str, np.ndarray] = {}
            if all(name and name in names for name in configured):
                for name, array in zip(configured, arrays):
                    feeds[name] = array
            else:
                for name, array in zip(names, arrays):
                    feeds[name] = array
            output = self._text.run([self._text_output_name], feeds)[0][0]
            self._text_last = time.monotonic()
            vector = self._normalize(output)
            self._dim = int(vector.size)
            self._text_cache[text] = vector
            if len(self._text_cache) > _EMBED_CACHE_MAX:
                self._text_cache.popitem(last=False)
            return vector

    def _preprocess(self, image: Image.Image) -> np.ndarray:
        if image.mode != "RGB":
            image = image.convert("RGB")
        width, height = image.size
        size = self._image_size
        scale = size / max(1, min(width, height))
        new_width = max(size, int(round(width * scale)))
        new_height = max(size, int(round(height * scale)))
        resample = Image.Resampling.BICUBIC if hasattr(Image, "Resampling") else Image.BICUBIC
        if new_width != width or new_height != height:
            image = image.resize((new_width, new_height), resample)
        left = (new_width - size) // 2
        top = (new_height - size) // 2
        if new_width != size or new_height != size:
            image = image.crop((left, top, left + size, top + size))
        pixels = np.asarray(image, dtype=np.float32) / 255.0
        pixels = (pixels - self._mean) / self._std
        tensor = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None, ...])
        return tensor

    def embed_image(self, image) -> np.ndarray:
        if isinstance(image, (str, os.PathLike)):
            with Image.open(image) as handle:
                picture = handle.convert("RGB")
        else:
            picture = image.convert("RGB") if getattr(image, "mode", "") != "RGB" else image
        tensor = self._preprocess(picture)
        with self._visual_lock:
            self._ensure_visual_locked()
            output = self._visual.run([self._visual_output_name], {self._visual_input_name: tensor})[0][0]
            self._visual_last = time.monotonic()
        vector = self._normalize(output)
        self._dim = int(vector.size)
        return vector

    def embed_image_center(self, image: Image.Image, ratio: float = 0.6) -> np.ndarray:
        width, height = image.size
        side = int(round(min(width, height) * ratio))
        if side < 32:
            return np.zeros(self._dim, dtype=np.float32)
        left = (width - side) // 2
        top = (height - side) // 2
        cropped = image.crop((left, top, left + side, top + side))
        return self.embed_image(cropped)

    @property
    def dim(self) -> int:
        return self._dim

    def status(self) -> dict:
        return {"text": self._text is not None, "visual": self._visual is not None}

    def unload_if_idle(self, now: float | None = None) -> list[str]:
        if self.idle_seconds <= 0:
            return []
        current = time.monotonic() if now is None else now
        unloaded: list[str] = []
        with self._text_lock:
            if self._text is not None and current - self._text_last >= self.idle_seconds:
                self._text = None
                self._text_input_names = []
                self._text_output_name = ""
                unloaded.append("text")
        with self._visual_lock:
            if self._visual is not None and current - self._visual_last >= self.idle_seconds:
                self._visual = None
                self._visual_input_name = ""
                self._visual_output_name = ""
                unloaded.append("visual")
        if unloaded:
            gc.collect()
        return unloaded

    def release(self) -> None:
        with self._text_lock:
            self._text = None
            self._text_input_names = []
            self._text_output_name = ""
        with self._visual_lock:
            self._visual = None
            self._visual_input_name = ""
            self._visual_output_name = ""
        self._text_cache.clear()
        gc.collect()
