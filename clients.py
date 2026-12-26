"""Read limits through the installed clients without managing logins."""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from contextlib import suppress
from pathlib import Path

from readings import Account, CLAUDE, CODEX, HOME, LOCAL, ROAMING, codex_account, read_json, stamp

NPM = ROAMING / "npm/node_modules"
AUTH = CODEX / "auth.json"


class Unavailable(Exception):
    pass


def on_path(executable: str) -> Path | None:
    # Avoid implicit current-directory executable lookup on Windows.
    for entry in os.get_exec_path():
        folder = Path(entry.strip('"'))
        if folder.is_absolute() and (folder / executable).is_file():
            return folder / executable
    return None


def codex_binary() -> Path:
    root = NPM / "@openai/codex/node_modules/@openai"
    candidates = [p for subdir in ("bin", "codex")
                  for p in root.glob(f"codex-win32-*/vendor/*/{subdir}/codex.exe")]
    if not candidates:
        candidates = list((LOCAL / "OpenAI/Codex/bin").glob("*/codex.exe"))
    if not candidates:
        binary = on_path("codex.exe")
        if binary:
            return binary
        raise Unavailable("Install the Codex CLI to check usage.")
    return max(candidates, key=stamp)


def poll_codex() -> Account:
    p = subprocess.Popen([str(codex_binary()), "app-server", "--listen", "stdio://"],
                         cwd=HOME, creationflags=subprocess.CREATE_NO_WINDOW,
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         encoding="utf-8")
    guard = threading.Timer(32, p.kill)
    guard.daemon = True
    guard.start()

    def request(method: str, seq: int | None, params: dict | None = None) -> dict:
        msg = {"method": method}
        if seq is not None:
            msg["id"] = seq
        if params is not None:
            msg["params"] = params
        p.stdin.write(json.dumps(msg) + "\n")
        p.stdin.flush()
        if seq is None:
            return {}
        for line in p.stdout:
            reply = json.loads(line)
            if reply.get("id") != seq:
                continue
            if "error" in reply:
                raise Unavailable("Codex could not refresh. Check your connection and sign-in.")
            return reply["result"]
        raise Unavailable("Codex timed out. Try refreshing again.")

    try:
        request("initialize", 0, {"clientInfo": {"name": "usage_widget",
                                               "title": "Usage Meter", "version": "0.1.0"}})
        request("initialized", None, {})
        identity = request("account/read", 1, {"refreshToken": False}).get("account") or {}
        if identity.get("type") != "chatgpt":
            raise Unavailable("Sign in to Codex with ChatGPT to see limits.")
        generation = stamp(AUTH)
        rates = request("account/rateLimits/read", 2)
        final = request("account/read", 3, {"refreshToken": False}).get("account")
        if final != identity or stamp(AUTH) != generation:
            raise Unavailable("Codex sign-in changed. Refresh again.")
        try:
            return codex_account(identity, rates, time.time())
        except ValueError as exc:
            raise Unavailable(str(exc)) from exc
    finally:
        guard.cancel()
        with suppress(OSError):
            p.stdin.close()
        try:
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        p.stdout.close()


def trusted_folder(workdir: Path, config: dict) -> bool:
    projects = config.get("projects")
    return (workdir.is_absolute() and workdir.is_dir() and isinstance(projects, dict)
            and any(Path(p) == workdir and isinstance(v, dict)
                    and v.get("hasTrustDialogAccepted") is True for p, v in projects.items()))


def refresh_claude(workdir: Path) -> None:
    import winpty

    exe = NPM / "@anthropic-ai/claude-code/bin/claude.exe"
    if not exe.is_file():
        exe = HOME / ".local/bin/claude.exe"
    config = read_json(CLAUDE)
    person = config.get("oauthAccount") or {}
    if not person.get("accountUuid"):
        raise Unavailable("Sign in to Claude Code or open Usage in Claude Desktop.")
    if not trusted_folder(workdir, config):
        raise Unavailable("Choose a trusted Claude Code folder in the menu or run /usage yourself.")
    if not exe.is_file():
        exe = on_path("claude.exe")
    if exe is None:
        raise Unavailable("Install Claude Code or open Usage in Claude Desktop.")
    last = (config.get("cachedUsageUtilization") or {}).get("fetchedAtMs", 0)
    env = dict(os.environ, DISABLE_AUTOUPDATER="1", CLAUDE_CODE_DISABLE_TERMINAL_TITLE="1",
               DISABLE_TELEMETRY="1")
    terminal = winpty.PtyProcess.spawn([str(exe), "--safe-mode", "--strict-mcp-config", "/usage"],
                                       cwd=str(workdir), env=env, dimensions=(55, 140))

    def drain() -> None:
        with suppress(EOFError, OSError, ValueError):
            while terminal.read(8192):
                pass

    threading.Thread(target=drain, daemon=True).start()
    try:
        deadline = time.monotonic() + 24
        while time.monotonic() < deadline and terminal.isalive():
            time.sleep(.45)
            latest = read_json(CLAUDE)
            cache = latest.get("cachedUsageUtilization") or {}
            member = latest.get("oauthAccount") or {}
            if (cache.get("accountUuid") == person["accountUuid"]
                    and member.get("organizationUuid") == person.get("organizationUuid")
                    and (cache.get("fetchedAtMs") or 0) > last):
                return
        raise Unavailable("Claude did not return a new reading. Check /usage in Claude Code.")
    finally:
        with suppress(EOFError, OSError, winpty.WinptyError):
            for key in ("\x1b", "\x03", "\x03"):
                if terminal.isalive():
                    terminal.write(key)
                    time.sleep(.25)
        with suppress(EOFError, OSError, winpty.WinptyError):
            terminal.close(force=True)
