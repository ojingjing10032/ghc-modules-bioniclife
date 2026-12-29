"""图库引擎懒探活/懒拉起：工具列表常驻，只有调用工具时才确保 7301 引擎可用。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path


def _media_url() -> str:
    return str(os.environ.get("GHC_MEDIA_URL") or "http://127.0.0.1:7301").rstrip("/")


def _health_ok() -> bool:
    try:
        with urllib.request.urlopen(_media_url() + "/health", timeout=1.0) as response:
            data = json.loads(response.read().decode("utf-8"))
        return isinstance(data, dict) and data.get("ok") is True
    except Exception:
        return False


def _is_local(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        return False
    return (parsed.hostname or "") in ("127.0.0.1", "localhost", "::1")


def _dsh_home() -> Path:
    explicit = str(os.environ.get("GHC_DSH_HOME") or os.environ.get("DSH_HOME") or "").strip()
    return Path(explicit) if explicit else Path.home() / ".dsh"


def _python_of(dsh_home: Path) -> str:
    explicit = str(os.environ.get("GHC_PYTHON") or os.environ.get("PYTHON") or "").strip()
    if explicit:
        return explicit
    venv = dsh_home / "ghc-modules-bioniclife" / "runtime" / "venv" / "Scripts" / "python.exe"
    if venv.is_file():
        return str(venv)
    posix_venv = dsh_home / "ghc-modules-bioniclife" / "runtime" / "venv" / "bin" / "python"
    if posix_venv.is_file():
        return str(posix_venv)
    return sys.executable


def _model_dir(dsh_home: Path) -> Path:
    explicit = str(os.environ.get("GHC_MEDIA_MODEL_DIR") or "").strip()
    if explicit:
        return Path(explicit)
    return dsh_home / "ghc-modules-bioniclife" / "models" / "media-search-int8"


def _model_files_ok(model_dir: Path) -> bool:
    config_file = model_dir / "model_config.json"
    if not config_file.is_file():
        return False
    try:
        config = json.loads(config_file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    text = config.get("text") if isinstance(config, dict) else None
    image = config.get("image") if isinstance(config, dict) else None
    if not isinstance(text, dict) or not isinstance(image, dict):
        return False
    names = [
        str(text.get("onnx") or "text.onnx"),
        str(image.get("onnx") or "visual.onnx"),
        str(text.get("tokenizer") or "vocab.txt"),
    ]
    return all((model_dir / name).is_file() for name in names)


def ensure_engine(timeout: float = 8.0) -> bool:
    if _health_ok():
        return True
    url = _media_url()
    if not _is_local(url):
        return False
    parsed = urllib.parse.urlparse(url)
    port = parsed.port or 7301
    dsh_home = _dsh_home()
    model_dir = _model_dir(dsh_home)
    if not _model_files_ok(model_dir):
        return False
    data_root = dsh_home / "ghc-modules-bioniclife"
    cache_dir = Path(os.environ.get("GHC_MEDIA_CACHE_DIR") or (data_root / "state" / "media-cache"))
    cache_dir.mkdir(parents=True, exist_ok=True)
    log_dir = data_root / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    media_dir = Path(__file__).resolve().parents[2] / "media"
    python = _python_of(dsh_home)
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONPATH"] = str(media_dir) + os.pathsep + env.get("PYTHONPATH", "")
    command = [
        python, "-m", "ghc_media",
        "--host", "127.0.0.1",
        "--port", str(port),
        "--model-dir", str(model_dir),
        "--cache-dir", str(cache_dir),
    ]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
    log_path = log_dir / "media-engine.log"
    try:
        with open(log_path, "ab") as log:
            subprocess.Popen(
                command,
                cwd=str(media_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=log,
                creationflags=flags,
                close_fds=True,
            )
    except OSError:
        return False
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _health_ok():
            return True
        time.sleep(0.2)
    return False
