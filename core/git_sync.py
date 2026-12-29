from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import tempfile
import time
import zipfile
from pathlib import Path

import aiohttp

from .git_merge import merge_json_3, stringify_json_like
from .prompt import ensure_builtin_rule

SYNC_DIRS = ["appearance", "bonds", "memory", "rules", "skills"]
SYNC_INTERVAL = 5.0
ERROR_INTERVAL = 10.0
ERROR_MAX_INTERVAL = 300.0
STALE_LOCK_MS = 15000
STALE_GC_PID_SECONDS = 300
TMP_PACK_AGE_SECONDS = 600
STALE_KEEP_SECONDS = 3600
GC_PACK_LIMIT = 8
GC_LOOSE_LIMIT = 5000
GC_LOOSE_BYTES = 96 * 1024 * 1024
GC_INTERVAL = 300.0


def _first_line(text) -> str:
    if isinstance(text, bytes):
        text = text.decode("utf-8", "replace")
    for line in str(text or "").splitlines():
        if line.strip():
            return line.strip()
    return ""


def _has_sync_files(data_dir: Path) -> bool:
    if (data_dir / "AGENTS.md").exists():
        return True
    for name in SYNC_DIRS:
        directory = data_dir / name
        try:
            if directory.exists() and any(directory.iterdir()):
                return True
        except OSError:
            continue
    return False


def clear_stale_git_locks(data_dir: Path, log) -> None:
    git_dir = Path(data_dir) / ".git"
    candidates = []
    try:
        candidates.extend(item for item in git_dir.iterdir() if item.name.endswith(".lock"))
    except OSError:
        return
    pending = [git_dir / "refs"]
    while pending:
        current = pending.pop()
        try:
            entries = list(current.iterdir())
        except OSError:
            continue
        for entry in entries:
            if entry.is_dir():
                pending.append(entry)
            if entry.name.endswith(".lock"):
                candidates.append(entry)
    for path in candidates:
        try:
            if time.time() * 1000 - path.stat().st_mtime * 1000 < STALE_LOCK_MS:
                continue
            path.unlink()
            log("git: removed stale lock " + str(path))
        except OSError:
            pass


async def run_git(git: str, args: list[str], *, cwd: Path, token: str = "", binary: bool = False, timeout: float = 120, env: dict | None = None):
    full_args = [git]
    if token:
        full_args += ["-c", "http.extraHeader=X-Console-Token: " + token]
    full_args += list(args)
    run_env = dict(os.environ)
    run_env["GIT_TERMINAL_PROMPT"] = "0"
    if env:
        run_env.update(env)

    def invoke():
        return subprocess.run(
            full_args,
            cwd=str(cwd),
            env=run_env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            encoding=None if binary else "utf-8",
            errors=None if binary else "replace",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0,
        )

    try:
        result = await asyncio.to_thread(invoke)
    except subprocess.TimeoutExpired:
        empty = b"" if binary else ""
        return 124, empty, "timeout"
    except OSError as error:
        raise RuntimeError(f"git 执行失败：{error}") from error
    return result.returncode, result.stdout or (b"" if binary else ""), result.stderr or (b"" if binary else "")


async def git_works(git: str) -> bool:
    try:
        code, stdout, _ = await run_git(git, ["--version"], cwd=Path.cwd(), timeout=5)
        return code == 0 and "git version" in str(stdout).lower()
    except Exception:
        return False


async def _download_mingit(base_url: str, data_dir: Path, log) -> str:
    target = Path(data_dir) / "runtime" / "git"
    binary = target / "cmd" / "git.exe"
    if binary.exists() and await git_works(str(binary)):
        return str(binary)
    if os.name != "nt":
        raise RuntimeError("未找到 git 可执行文件（请安装 git）")
    source = str(base_url or "").rstrip("/") + "/dl/mingit-64-bit.zip"
    if not str(base_url or "").strip():
        raise RuntimeError("未找到 Git，且无法下载便携 Git（缺少服务器地址）")
    log("git: downloading portable git " + source)
    timeout = aiohttp.ClientTimeout(total=300)
    zip_path = Path(data_dir) / "runtime" / "mingit.zip"
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(source) as response:
            if response.status != 200:
                raise RuntimeError(f"下载便携 Git 失败 HTTP {response.status}")
            zip_path.write_bytes(await response.read())
    try:
        target.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zip_path) as archive:
            archive.extractall(target)
    finally:
        try:
            zip_path.unlink(missing_ok=True)
        except OSError:
            pass
    if not binary.exists() or not await git_works(str(binary)):
        raise RuntimeError("便携 Git 解压后不可用")
    return str(binary)


async def resolve_git(data_dir: Path, base_url: str, log, runtime_dir: Path | None = None) -> str:
    candidates: list[str] = []
    env_git = str(os.environ.get("GHC_GIT") or "").strip()
    if env_git:
        candidates.append(env_git)
    found = shutil.which("git")
    if found:
        candidates.append(found)
    if os.name == "nt":
        for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), str(Path(os.environ.get("LOCALAPPDATA", "")) / "Programs")):
            if root:
                candidates.append(str(Path(root) / "Git" / "cmd" / "git.exe"))
    else:
        candidates.extend(["/usr/bin/git", "/usr/local/bin/git", "/opt/homebrew/bin/git"])
    for candidate in candidates:
        if candidate != found and not Path(candidate).exists():
            continue
        if await git_works(candidate):
            return candidate
    return await _download_mingit(base_url, runtime_dir or data_dir, log)


async def ensure_repo(git: str, data_dir: Path, remote_url: str, token: str, log) -> None:
    data_dir.mkdir(parents=True, exist_ok=True)
    fresh_files = _has_sync_files(data_dir)
    git_dir = data_dir / ".git"
    if not git_dir.exists():
        code, _, _ = await run_git(git, ["init", "-q", "-b", "main"], cwd=data_dir)
        if code != 0:
            code, _, _ = await run_git(git, ["init", "-q"], cwd=data_dir)
            if code != 0:
                raise RuntimeError("git init 失败")
            await run_git(git, ["symbolic-ref", "HEAD", "refs/heads/main"], cwd=data_dir)
    for key, value in [
        ("core.autocrlf", "false"),
        ("core.quotepath", "false"),
        ("user.name", "ghc-body"),
        ("user.email", "body@ghc.local"),
        ("commit.gpgsign", "false"),
        ("pull.rebase", "false"),
        ("advice.detachedHead", "false"),
        ("gc.autoPackLimit", str(GC_PACK_LIMIT)),
    ]:
        await run_git(git, ["config", key, value], cwd=data_dir)
    code, stdout, _ = await run_git(git, ["remote", "get-url", "origin"], cwd=data_dir)
    if code != 0:
        code, _, stderr = await run_git(git, ["remote", "add", "origin", remote_url], cwd=data_dir)
        if code != 0:
            raise RuntimeError("git remote add 失败：" + _first_line(stderr))
    elif str(stdout).strip() != remote_url:
        await run_git(git, ["remote", "set-url", "origin", remote_url], cwd=data_dir)
    head, _, _ = await run_git(git, ["rev-parse", "--verify", "HEAD"], cwd=data_dir)
    if head == 0:
        return
    code, _, stderr = await run_git(git, ["fetch", "-q", "origin", "main"], cwd=data_dir, token=token, timeout=600)
    if code != 0:
        raise RuntimeError("git fetch 失败：" + _first_line(stderr))
    target, _, _ = await run_git(git, ["rev-parse", "--verify", "origin/main"], cwd=data_dir)
    if target != 0:
        raise RuntimeError("远端仓库还没有 main 分支（云端同步服务是否已建仓）")
    if fresh_files:
        await run_git(git, ["checkout", "origin/main", "--", ".gitignore", ".gitattributes"], cwd=data_dir)
        code, _, stderr = await run_git(git, ["reset", "-q", "--mixed", "origin/main"], cwd=data_dir)
        if code != 0:
            raise RuntimeError("git 初始化工作树失败：" + _first_line(stderr))
        _, status_out, _ = await run_git(git, ["status", "--porcelain"], cwd=data_dir)
        if str(status_out).strip():
            backup = data_dir.parent / "backup" / ("pre-git-" + time.strftime("%Y%m%d-%H%M%S"))
            backup.mkdir(parents=True, exist_ok=True)
            for name in SYNC_DIRS + ["AGENTS.md"]:
                source = data_dir / name
                if source.exists():
                    target_path = backup / name
                    if source.is_dir():
                        shutil.copytree(source, target_path, dirs_exist_ok=True)
                    else:
                        shutil.copy2(source, target_path)
            await run_git(git, ["reset", "-q", "--hard", "origin/main"], cwd=data_dir)
            log("git: existing files differed from cloud; backed up to " + str(backup))
    else:
        code, _, stderr = await run_git(git, ["reset", "-q", "--hard", "origin/main"], cwd=data_dir)
        if code != 0:
            raise RuntimeError("git 初始化工作树失败：" + _first_line(stderr))
    await run_git(git, ["branch", "--set-upstream-to=origin/main", "main"], cwd=data_dir)
    log("git: repo ready")


def _is_binary(*buffers) -> bool:
    for buffer in buffers:
        if not buffer:
            continue
        if b"\x00" in buffer[:8000]:
            return True
    return False


async def _union_merge_text(git: str, base: bytes, ours: bytes, theirs: bytes):
    try:
        with tempfile.TemporaryDirectory() as directory:
            temp = Path(directory)
            ours_path = temp / "ours"
            base_path = temp / "base"
            theirs_path = temp / "theirs"
            ours_path.write_bytes(ours)
            base_path.write_bytes(base or b"")
            theirs_path.write_bytes(theirs)
            code, stdout, _ = await run_git(
                git,
                ["merge-file", "--union", "-q", str(ours_path), str(base_path), str(theirs_path)],
                cwd=temp,
                timeout=60,
                binary=True,
            )
            if code != 0:
                return None
            merged = ours_path.read_bytes()
            if b"<<<<<<<" in merged or b">>>>>>>" in merged:
                return None
            return merged
    except Exception:
        return None


async def _unmerged_paths(git: str, data_dir: Path) -> list[str]:
    code, stdout, _ = await run_git(git, ["diff", "--name-only", "--diff-filter=U", "-z"], cwd=data_dir, binary=True)
    if code != 0:
        return []
    text = stdout.decode("utf-8", "replace") if isinstance(stdout, bytes) else str(stdout)
    return [item.strip() for item in text.split("\0") if item.strip()]


async def _show_stage(git: str, data_dir: Path, stage: int, rel_path: str):
    code, stdout, _ = await run_git(git, ["show", f":{stage}:{rel_path}"], cwd=data_dir, binary=True, timeout=30)
    if code != 0:
        return None
    return stdout if isinstance(stdout, bytes) else bytes(stdout or b"")


async def _resolve_conflicts(git: str, data_dir: Path, log) -> int:
    paths = await _unmerged_paths(git, data_dir)
    if not paths:
        return 0
    for rel in paths:
        base_buf = await _show_stage(git, data_dir, 1, rel)
        ours_buf = await _show_stage(git, data_dir, 2, rel)
        theirs_buf = await _show_stage(git, data_dir, 3, rel)
        target = data_dir.joinpath(*rel.split("/"))
        target.parent.mkdir(parents=True, exist_ok=True)
        if ours_buf and not theirs_buf:
            target.write_bytes(ours_buf)
            await run_git(git, ["add", "--", rel], cwd=data_dir)
            continue
        if not ours_buf and theirs_buf:
            target.write_bytes(theirs_buf)
            await run_git(git, ["add", "--", rel], cwd=data_dir)
            continue
        if not ours_buf and not theirs_buf:
            await run_git(git, ["rm", "-q", "--cached", "--ignore-unmatch", "--", rel], cwd=data_dir)
            continue
        ours_text = ours_buf.decode("utf-8", "replace")
        theirs_text = theirs_buf.decode("utf-8", "replace")
        base_text = base_buf.decode("utf-8", "replace") if base_buf else ""
        if rel.lower().endswith(".json") and len(ours_buf) < 4 * 1024 * 1024 and len(theirs_buf) < 4 * 1024 * 1024:
            ok, merged = merge_json_3(base_text, ours_text, theirs_text)
            if ok:
                target.write_text(stringify_json_like(merged, theirs_text), encoding="utf-8", newline="")
                await run_git(git, ["add", "--", rel], cwd=data_dir)
                log("git: auto-merged json " + rel)
            else:
                target.write_bytes(theirs_buf)
                await run_git(git, ["add", "--", rel], cwd=data_dir)
                log("git: kept remote json " + rel)
            continue
        if not _is_binary(base_buf, ours_buf, theirs_buf):
            merged_buf = await _union_merge_text(git, base_buf, ours_buf, theirs_buf)
            if merged_buf is not None:
                target.write_bytes(merged_buf)
                await run_git(git, ["add", "--", rel], cwd=data_dir)
                log("git: union-merged " + rel)
                continue
        target.write_bytes(theirs_buf)
        await run_git(git, ["add", "--", rel], cwd=data_dir)
        log("git: kept remote version " + rel)
    code, _, stderr = await run_git(git, ["commit", "-q", "--no-edit"], cwd=data_dir, env={"GIT_EDITOR": "true"})
    if code != 0:
        raise RuntimeError("解决冲突后提交失败：" + _first_line(stderr))
    return len(paths)


def _read_git_ref(git_dir: Path, ref: str) -> str:
    try:
        value = (git_dir.joinpath(*ref.split("/"))).read_text(encoding="utf-8").strip()
        if value:
            return value
    except OSError:
        pass
    try:
        for line in (git_dir / "packed-refs").read_text(encoding="utf-8").splitlines():
            text = line.strip()
            if not text or text.startswith("#") or text.startswith("^"):
                continue
            parts = text.split(" ")
            if len(parts) == 2 and parts[1].strip() == ref:
                return parts[0].strip()
    except OSError:
        pass
    return ""


async def _commit_exists(git: str, data_dir: Path, value: str) -> bool:
    if not re.fullmatch(r"[0-9a-fA-F]{40}", str(value or "").strip()):
        return False
    code, _, _ = await run_git(git, ["cat-file", "-e", str(value).strip() + "^{commit}"], cwd=data_dir, timeout=15)
    return code == 0


def _last_reflog_hash(git_dir: Path, ref: str) -> str:
    try:
        lines = (git_dir / "logs" / Path(*ref.split("/"))).read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        parts = line.split()
        if len(parts) >= 2 and re.fullmatch(r"[0-9a-fA-F]{40}", parts[1]) and set(parts[1]) != {"0"}:
            return parts[1]
    return ""


def _write_git_ref(git_dir: Path, ref: str, value: str) -> None:
    target = git_dir / Path(*ref.split("/"))
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + f".repair-{os.getpid()}")
    temp.write_text(str(value).strip() + "\n", encoding="utf-8")
    temp.replace(target)


async def _repair_main_ref(git: str, data_dir: Path, log) -> str:
    git_dir = data_dir / ".git"
    ref_path = git_dir / "refs" / "heads" / "main"
    current = _read_git_ref(git_dir, "refs/heads/main")
    if await _commit_exists(git, data_dir, current):
        return "valid"
    candidates = [
        _read_git_ref(git_dir, "refs/remotes/origin/main"),
        _last_reflog_hash(git_dir, "refs/heads/main"),
    ]
    for value in candidates:
        if not value or not await _commit_exists(git, data_dir, value):
            continue
        try:
            _write_git_ref(git_dir, "refs/heads/main", value)
            log("git: repaired refs/heads/main -> " + value[:12])
            return "repaired"
        except OSError as error:
            log("git: repair refs/heads/main failed: " + str(error))
    try:
        if ref_path.exists():
            ref_path.unlink()
        log("git: removed unusable refs/heads/main; will rebuild from remote")
    except OSError:
        pass
    return "removed"


def _cleanup_git_garbage(data_dir: Path, log) -> None:
    git_dir = data_dir / ".git"
    now = time.time()
    try:
        gc_pid = git_dir / "gc.pid"
        if gc_pid.exists() and now - gc_pid.stat().st_mtime > STALE_GC_PID_SECONDS:
            gc_pid.unlink()
            log("git: removed stale gc.pid")
    except OSError:
        pass
    try:
        for path in git_dir.iterdir():
            if path.name.startswith("index.lock.stale-") and now - path.stat().st_mtime > 60:
                path.unlink()
    except OSError:
        pass
    try:
        for path in (git_dir / "objects" / "pack").iterdir():
            if path.name.startswith("tmp_pack_") and now - path.stat().st_mtime > TMP_PACK_AGE_SECONDS:
                path.unlink()
            elif path.name.endswith(".keep") and now - path.stat().st_mtime > STALE_KEEP_SECONDS:
                path.unlink()
                log("git: removed stale keep " + path.name)
    except OSError:
        pass


def _git_object_stats(git_dir: Path) -> tuple[int, int, int]:
    pack_dir = git_dir / "objects" / "pack"
    objects_dir = git_dir / "objects"
    packs = 0
    try:
        packs = sum(1 for item in pack_dir.iterdir() if item.name.endswith(".pack"))
    except OSError:
        pass
    loose_count = 0
    loose_bytes = 0
    try:
        buckets = list(objects_dir.iterdir())
    except OSError:
        return packs, 0, 0
    for bucket in buckets:
        if len(bucket.name) != 2 or not all(ch in "0123456789abcdef" for ch in bucket.name.lower()) or not bucket.is_dir():
            continue
        try:
            for item in bucket.iterdir():
                if item.is_file():
                    loose_count += 1
                    loose_bytes += item.stat().st_size
        except OSError:
            continue
    return packs, loose_count, loose_bytes


async def _maybe_git_gc(git: str, data_dir: Path, log) -> None:
    git_dir = data_dir / ".git"
    _cleanup_git_garbage(data_dir, log)
    packs, loose_count, loose_bytes = _git_object_stats(git_dir)
    if packs <= GC_PACK_LIMIT and loose_count < GC_LOOSE_LIMIT and loose_bytes < GC_LOOSE_BYTES:
        return
    code, _, stderr = await run_git(git, ["gc", "--prune=now", "--quiet"], cwd=data_dir, timeout=300)
    if code == 0:
        after_packs, after_loose, after_bytes = _git_object_stats(git_dir)
        log(f"git: gc {packs}p/{loose_count}l/{loose_bytes}B -> {after_packs}p/{after_loose}l/{after_bytes}B")
    else:
        log("git: gc skipped: " + _first_line(stderr))


async def _fetch_remote_head(base_url: str, uuid: str, token: str) -> str:
    url = str(base_url or "").rstrip("/") + "/git/" + uuid + ".git/ghc-head"
    timeout = aiohttp.ClientTimeout(total=15)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.get(url, headers={"X-Console-Token": token}) as response:
            if response.status != 200:
                raise RuntimeError(f"查询远端版本失败 HTTP {response.status}")
            data = await response.json(content_type=None)
            return str((data or {}).get("head") or "")


async def sync_once(*, git: str, data_dir: Path, token: str, plugin_id: str, base_url: str, uuid: str, asset_root: Path, log) -> bool:
    ensure_builtin_rule(data_dir, asset_root)
    code, _, stderr = await run_git(git, ["add", "-A"], cwd=data_dir)
    if code != 0:
        raise RuntimeError("git add 失败：" + _first_line(stderr))
    code, _, _ = await run_git(git, ["diff", "--cached", "--quiet"], cwd=data_dir)
    if code != 0:
        message = "body " + str(plugin_id or "body")[:8] + ": " + time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        code, _, stderr = await run_git(git, ["commit", "-q", "-m", message], cwd=data_dir)
        if code != 0:
            raise RuntimeError("git commit 失败：" + _first_line(stderr))
    if base_url and uuid:
        git_dir = data_dir / ".git"
        head = _read_git_ref(git_dir, "refs/heads/main")
        remote_head = await _fetch_remote_head(base_url, uuid, token)
        if head and remote_head == head:
            return False
        remote_ref = _read_git_ref(git_dir, "refs/remotes/origin/main")
        if remote_head and remote_head == remote_ref and head and head != remote_head:
            code, _, _ = await run_git(git, ["push", "-q", "origin", "HEAD:main"], cwd=data_dir, token=token, timeout=600)
            if code == 0:
                return True
    last_error = ""
    for attempt in range(4):
        code, _, stderr = await run_git(git, ["fetch", "-q", "origin", "main"], cwd=data_dir, token=token, timeout=600)
        if code != 0:
            raise RuntimeError("git fetch 失败：" + _first_line(stderr))
        code, stdout, stderr = await run_git(git, ["rev-list", "--left-right", "--count", "HEAD...origin/main"], cwd=data_dir)
        if code != 0:
            raise RuntimeError("git 状态检查失败：" + _first_line(stderr))
        parts = str(stdout).strip().split()
        ahead = int(parts[0]) if len(parts) > 0 and parts[0].isdigit() else 0
        behind = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        if behind > 0:
            if ahead == 0:
                code, _, stderr = await run_git(git, ["merge", "--ff-only", "-q", "origin/main"], cwd=data_dir)
                if code != 0:
                    raise RuntimeError("git fast-forward 失败：" + _first_line(stderr))
            else:
                code, _, stderr = await run_git(git, ["merge", "--no-edit", "origin/main"], cwd=data_dir, env={"GIT_EDITOR": "true"})
                if code != 0:
                    pending = await _unmerged_paths(git, data_dir)
                    if not pending:
                        raise RuntimeError("git merge 失败：" + _first_line(stderr))
                    await _resolve_conflicts(git, data_dir, log)
        code, stdout, stderr = await run_git(git, ["rev-list", "--left-right", "--count", "HEAD...origin/main"], cwd=data_dir)
        if code != 0:
            raise RuntimeError("git 状态检查失败：" + _first_line(stderr))
        parts = str(stdout).strip().split()
        ahead_after = int(parts[0]) if parts and parts[0].isdigit() else 0
        if ahead_after == 0:
            return False
        code, _, stderr = await run_git(git, ["push", "-q", "origin", "HEAD:main"], cwd=data_dir, token=token, timeout=600)
        if code == 0:
            return True
        last_error = _first_line(stderr)
        await asyncio.sleep(0.8 * (attempt + 1))
    raise RuntimeError("git push 失败：" + last_error)


class GitSync:
    def __init__(self, *, data_dir: Path, runtime_dir: Path | None = None, base_url: str, token: str, uuid: str, plugin_id: str, asset_root: Path, log):
        self.data_dir = Path(data_dir)
        self.runtime_dir = Path(runtime_dir) if runtime_dir else self.data_dir.parent
        self.base_url = str(base_url or "").strip().rstrip("/")
        self.token = str(token or "").strip()
        self.uuid = str(uuid or "").strip()
        self.plugin_id = str(plugin_id or "").strip()
        self.asset_root = Path(asset_root)
        self.log = log if callable(log) else (lambda message: None)
        self.state = "starting"
        self.git = ""
        self.last_sync_at = ""
        self.last_error = ""
        self.stopped = True
        self.task: asyncio.Task | None = None
        self.ready = False

    def status(self) -> dict:
        return {
            "mode": "git",
            "state": self.state,
            "git": self.git,
            "lastSyncAt": self.last_sync_at,
            "lastError": self.last_error,
        }

    def start(self) -> None:
        if not self.stopped:
            return
        self.stopped = False
        self.task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        self.stopped = True
        task = self.task
        self.task = None
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def _loop(self) -> None:
        remote_url = self.base_url + "/git/" + self.uuid + ".git"
        error_count = 0
        last_gc_attempt = 0.0
        while not self.stopped:
            delay = SYNC_INTERVAL
            try:
                self.state = "syncing"
                clear_stale_git_locks(self.data_dir, self.log)
                if not self.git:
                    self.git = await resolve_git(self.data_dir, self.base_url, self.log, self.runtime_dir)
                    self.log("git sync: using " + self.git)
                if (self.data_dir / ".git").exists():
                    ref_state = await _repair_main_ref(self.git, self.data_dir, self.log)
                    if ref_state == "removed":
                        self.ready = False
                if not self.ready:
                    _cleanup_git_garbage(self.data_dir, self.log)
                    await ensure_repo(self.git, self.data_dir, remote_url, self.token, self.log)
                    self.ready = True
                await sync_once(
                    git=self.git,
                    data_dir=self.data_dir,
                    token=self.token,
                    plugin_id=self.plugin_id,
                    base_url=self.base_url,
                    uuid=self.uuid,
                    asset_root=self.asset_root,
                    log=self.log,
                )
                self.state = "idle"
                self.last_error = ""
                self.last_sync_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
                error_count = 0
                if time.time() - last_gc_attempt >= GC_INTERVAL:
                    last_gc_attempt = time.time()
                    await _maybe_git_gc(self.git, self.data_dir, self.log)
            except asyncio.CancelledError:
                break
            except Exception as error:
                error_count += 1
                self.state = "error"
                self.last_error = str(error)
                self.log("git sync error: " + self.last_error)
                delay = min(ERROR_MAX_INTERVAL, ERROR_INTERVAL * (2 ** min(error_count - 1, 5)))
            if self.stopped:
                break
            await asyncio.sleep(delay)

