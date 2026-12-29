"""HTTP 服务层：标准库 ThreadingHTTPServer，接口兼容旧 7301 的 /album/* 与 /identify。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import SERVICE_NAME, __version__
from .catalog import GhcError, normalize_root
from .engine import Engine

MAX_BODY_BYTES = 32 * 1024 * 1024


def _int_of(value, default: int) -> int:
    if value is None or value == "":
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        raise GhcError("BAD_REQUEST", "invalid integer value: " + str(value), 400)


class MediaRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "GhcMediaSearchPy/" + __version__
    server: "MediaHttpServer"

    def log_message(self, format, *args) -> None:
        if getattr(self.server, "verbose", False):
            super().log_message(format, *args)

    def do_GET(self) -> None:
        self._process("GET")

    def do_POST(self) -> None:
        self._process("POST")

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _read_json(self) -> dict:
        length = _int_of(self.headers.get("Content-Length"), 0)
        if length <= 0:
            return {}
        if length > MAX_BODY_BYTES:
            raise GhcError("BAD_REQUEST", "request body too large", 400)
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise GhcError("BAD_REQUEST", "invalid json body", 400)
        if not isinstance(data, dict):
            raise GhcError("BAD_REQUEST", "json body must be an object", 400)
        return data

    def _query(self) -> dict:
        parsed = urllib.parse.urlparse(self.path)
        pairs = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        return {key: value for key, value in pairs}

    def _dispatch(self, method: str, path: str, query: dict, body: dict) -> tuple[int, dict]:
        engine = self.server.engine
        if method == "GET" and path == "/health":
            return 200, engine.health()
        if method == "POST" and path == "/release":
            return 200, engine.unload_models()
        if method == "GET" and path == "/jobs":
            return 200, {"jobs": engine.list_jobs()}
        if method == "GET" and path.startswith("/jobs/"):
            job_id = path[len("/jobs/") :]
            job = engine.get_job(job_id)
            if job is None:
                return 404, {"ok": False, "error": {"code": "JOB_NOT_FOUND", "message": "no such job: " + job_id}}
            return 200, {"job": job}
        if method == "POST" and path == "/identify":
            return 200, engine.identify(str(body.get("path") or "").strip(), body.get("refs"))
        if path.startswith("/album/"):
            return self._dispatch_album(method, path, query, body)
        raise GhcError("NOT_FOUND", "no route: " + method + " " + path, 404)

    def _dispatch_album(self, method: str, path: str, query: dict, body: dict) -> tuple[int, dict]:
        engine = self.server.engine
        if method == "POST" and path == "/album/status":
            return 200, engine.status(normalize_root(body.get("root")))
        if method == "POST" and path == "/album/list":
            return 200, engine.list_album(
                normalize_root(body.get("root")),
                offset=_int_of(body.get("offset"), 0),
                limit=_int_of(body.get("limit"), 60),
                tag=str(body.get("tag") or "").strip(),
            )
        if method == "POST" and path == "/album/tags":
            return 200, engine.tags(normalize_root(body.get("root")))
        if method == "POST" and path == "/album/index":
            root = normalize_root(body.get("root"))
            job_id = engine.start_index_job(root, force=bool(body.get("force")), include_private=bool(body.get("includePrivate")))
            return 200, {"ok": True, "root": root, "jobId": job_id, "message": "索引重建已在后台开始"}
        if method == "POST" and path == "/album/search":
            text = str(body.get("text") or "").strip()
            if not text:
                raise GhcError("BAD_REQUEST", "text is required", 400)
            return 200, engine.search(normalize_root(body.get("root")), text, top=_int_of(body.get("top"), 24))
        if method == "POST" and path == "/album/similar":
            return 200, engine.similar(
                normalize_root(body.get("root")),
                str(body.get("image") or "").strip(),
                top=_int_of(body.get("top"), 12),
            )
        if method == "POST" and path == "/album/alias":
            aliases = body.get("aliases") if isinstance(body.get("aliases"), list) else []
            return 200, engine.set_aliases(normalize_root(body.get("root")), str(body.get("path") or "").strip(), aliases)
        if method == "GET" and path == "/album/alias":
            return 200, engine.get_aliases(normalize_root(query.get("root")), query.get("path") or "")
        if method == "POST" and path == "/album/save":
            aliases = body.get("aliases") if isinstance(body.get("aliases"), list) else []
            return 200, engine.save_image(
                normalize_root(body.get("root")),
                str(body.get("src") or "").strip(),
                name=str(body.get("name") or "").strip(),
                aliases=aliases,
            )
        if method == "GET" and path == "/album/detail":
            return 200, engine.detail(normalize_root(query.get("root")), query.get("path") or "")
        raise GhcError("NOT_FOUND", "no route: " + method + " " + path, 404)

    def _process(self, method: str) -> None:
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = self._query()
        try:
            body = self._read_json() if method == "POST" else {}
            status, payload = self._dispatch(method, path, query, body)
        except GhcError as err:
            status, payload = err.status, err.to_body()
        except Exception as exc:
            status, payload = 500, {"ok": False, "error": {"code": "INTERNAL", "message": str(exc)}}
        self._send_json(status, payload)


class MediaHttpServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, engine: Engine, verbose: bool = False):
        super().__init__(address, MediaRequestHandler)
        self.engine = engine
        self.verbose = verbose


def create_server(engine: Engine, host: str = "127.0.0.1", port: int = 7301, verbose: bool = False) -> MediaHttpServer:
    return MediaHttpServer((host, int(port)), engine, verbose)


def load_config(config_path: str, overrides: dict | None = None) -> dict:
    config: dict = {
        "host": "127.0.0.1",
        "port": 7301,
        "model_dir": "models",
        "cache_dir": "cache",
        "index_dir": "",
        "intra_op_threads": 2,
        "idle_unload_seconds": 300,
        "idle_check_seconds": 5,
        "cpu_mem_arena": True,
        "ocr_enabled": True,
    }
    base_dir = os.getcwd()
    if config_path:
        config_path = os.path.abspath(config_path)
        base_dir = os.path.dirname(config_path)
        with open(config_path, "r", encoding="utf-8") as handle:
            file_config = json.load(handle)
        if isinstance(file_config, dict):
            config.update(file_config)
    for key, value in (overrides or {}).items():
        if value is not None:
            config[key] = value
    for key in ("model_dir", "cache_dir"):
        value = str(config.get(key) or "")
        if value and not os.path.isabs(value):
            config[key] = os.path.normpath(os.path.join(base_dir, value))
    index_dir = str(config.get("index_dir") or "")
    if index_dir and not os.path.isabs(index_dir):
        index_dir = os.path.normpath(os.path.join(base_dir, index_dir))
    config["index_dir"] = index_dir
    return config


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="GhcMediaSearchPy - 轻量级纯 Python 图库检索引擎")
    parser.add_argument("--config", default="", help="config.json 路径")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    parser.add_argument("--model-dir", default=None)
    parser.add_argument("--cache-dir", default=None)
    parser.add_argument("--index-dir", default=None)
    parser.add_argument("--intra-threads", type=int, default=None)
    parser.add_argument("--idle-seconds", type=int, default=None)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    overrides = {
        "host": args.host,
        "port": args.port,
        "model_dir": args.model_dir,
        "cache_dir": args.cache_dir,
        "index_dir": args.index_dir,
        "intra_op_threads": args.intra_threads,
        "idle_unload_seconds": args.idle_seconds,
    }
    config = load_config(args.config, overrides)
    engine = Engine(config)
    server = create_server(engine, config["host"], int(config["port"]), args.verbose)
    address = server.server_address
    print(f"{SERVICE_NAME} {__version__} listening on http://{address[0]}:{address[1]}", flush=True)
    try:
        server.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        engine.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
