"""Add Ghosthand's MCP server to the AI tools on this Mac, and say where it is set up.

Each client keeps its servers in its own file and format. Editing them follows three rules:
- only the `ghosthand` entry changes; every other key and server is kept as it was;
- a file that cannot be read safely (JSON with comments, a broken file) is never rewritten:
  the command says what to add by hand instead;
- the previous file is kept next to it as `<name>.bak` before any change.

Claude Code and Antigravity are set up through their own commands when they have one (`claude mcp add`,
`agy mcp add`), which know their files; their state is read from those files.
"""

import json
import os
import re
import shutil
import stat
import subprocess
import tomllib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .errors import GhosthandError

NAME = "ghosthand"


class ClientError(GhosthandError):
    pass


@dataclass(frozen=True)
class Client:
    key: str
    name: str
    path: Callable[[], Path | None]  # its config file; None for Claude Code (set up through its CLI)
    detect: Callable[[], bool]
    style: str  # "mcpServers" | "vscode" | "codex" | "claude-cli" | "antigravity"
    restart: str


def _home() -> Path:
    return Path(os.environ.get("HOME", str(Path.home())))


def _agy() -> str | None:
    """The Antigravity CLI: on the PATH once `agy install` ran, else where its installer puts it."""
    found = shutil.which("agy") or _home() / ".gemini" / "bin" / "agy"
    return str(found) if Path(found).is_file() else None


def _support(*parts: str) -> Path:
    return _home() / "Library" / "Application Support" / Path(*parts)


CLIENTS = [
    Client("claude-code", "Claude Code", lambda: None, lambda: shutil.which("claude") is not None,
           "claude-cli", "Start a new Claude Code session."),
    Client("claude-desktop", "Claude Desktop", lambda: _support("Claude", "claude_desktop_config.json"),
           lambda: _support("Claude").is_dir(), "mcpServers", "Quit and reopen Claude."),
    # Cursor's app is now named Grok Build; it still keeps its servers in ~/.cursor/mcp.json.
    Client("grok-build", "Grok Build", lambda: _home() / ".cursor" / "mcp.json",
           lambda: (_home() / ".cursor").is_dir() or _support("Cursor").is_dir(), "mcpServers",
           "Grok Build loads it for new agent sessions (Settings > MCP lists it)."),
    Client("vscode", "VS Code", lambda: _support("Code", "User", "mcp.json"),
           lambda: _support("Code", "User").is_dir(), "vscode", "Run “MCP: List Servers” and start ghosthand."),
    Client("windsurf", "Windsurf", lambda: _home() / ".codeium" / "windsurf" / "mcp_config.json",
           lambda: (_home() / ".codeium" / "windsurf").is_dir(), "mcpServers", "Refresh the MCP servers in Windsurf."),
    # The Antigravity app and its CLI (agy) share this global file, as the app's own documentation says.
    Client("antigravity", "Antigravity", lambda: _home() / ".gemini" / "config" / "mcp_config.json",
           lambda: _agy() is not None or Path("/Applications/Antigravity.app").is_dir(), "antigravity",
           "Antigravity loads it for new conversations, in the app and in agy."),
    Client("codex", "Codex", lambda: _home() / ".codex" / "config.toml",
           lambda: (_home() / ".codex").is_dir() or shutil.which("codex") is not None, "codex",
           "Start a new Codex session."),
]
BY_KEY = {client.key: client for client in CLIENTS}
ALIASES = {"cursor": "grok-build"}  # its former name


def client(key: str) -> Client:
    try:
        return BY_KEY[ALIASES.get(key, key)]
    except KeyError:
        raise ClientError(f"unknown client {key!r}; one of: {', '.join(BY_KEY)}") from None


def detected() -> list[Client]:
    return [c for c in CLIENTS if c.detect()]


# --- entries ---------------------------------------------------------------------------------------------

def _entry(style: str, command: list[str]) -> dict:
    entry = {"command": command[0], "args": command[1:]}
    return {"type": "stdio", **entry} if style == "vscode" else entry


def _servers_key(style: str) -> str:
    return "servers" if style == "vscode" else "mcpServers"


def _read_json(path: Path) -> dict:
    if not path.exists() or not path.read_text().strip():
        return {}
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError:
        raise ClientError(f"{path} is not plain JSON (comments, or a typo), so Ghosthand leaves it alone") from None
    if not isinstance(data, dict):
        raise ClientError(f"{path} does not hold a JSON object, so Ghosthand leaves it alone")
    return data


def _codex_block(command: list[str]) -> str:
    return (f"[mcp_servers.{NAME}]\ncommand = {json.dumps(command[0])}\n"
            f"args = {json.dumps(command[1:], ensure_ascii=False)}\n")


_TABLE_HEADER = re.compile(r"^\s*\[\[?([^\[\]]+)\]\]?\s*(?:#.*)?$")
ENTRY = f"mcp_servers.{NAME}"


def _codex_tables(text: str) -> list[tuple[str | None, list[str]]]:
    """The file cut into tables: (its key, its lines), the lines before the first table under None."""
    tables: list[tuple[str | None, list[str]]] = [(None, [])]
    for line in text.splitlines(keepends=True):
        header = _TABLE_HEADER.match(line)
        if header:
            tables.append((header.group(1).replace(" ", "").replace("\t", ""), [line]))
        else:
            tables[-1][1].append(line)
    return tables


def _blank_tail(lines: list[str]) -> str:
    """The blank lines that end a table, kept so the next table stays apart."""
    tail = []
    for line in reversed(lines):
        if line.strip():
            break
        tail.append(line)
    return "".join(tail)


def _codex_checked(path: Path, text: str, command: list[str]) -> str:
    try:
        tomllib.loads(text)  # never write a file the client could not read
    except tomllib.TOMLDecodeError:
        raise ClientError(f"{path} sets up ghosthand in a form Ghosthand does not edit (an inline table or dotted "
                          f"keys), so it is left alone. Change it by hand:\n{manual(BY_KEY["codex"], command)}") from None
    return text


def _read_toml(path: Path) -> tuple[str, dict]:
    text = path.read_text() if path.exists() else ""
    try:
        return text, tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        raise ClientError(f"{path} is not valid TOML, so Ghosthand leaves it alone") from None


def _write(path: Path, text: str) -> None:
    """Keep the previous file as .bak, then replace it in one step (no half-written config). The new file keeps
    the old one's permissions: a private settings file (Codex's is 0600) may hold other servers' secrets."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = None
    if path.exists():
        mode = stat.S_IMODE(path.stat().st_mode)
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    temporary = path.with_name(path.name + ".ghosthand-tmp")
    temporary.write_text(text)
    if mode is not None:
        os.chmod(temporary, mode)
    os.replace(temporary, path)


# --- status, add, remove ---------------------------------------------------------------------------------

def status(c: Client, command: list[str], scope: str = "user") -> str:
    """'set up', 'outdated' (another command), 'disabled', 'not set up', or 'unreadable: …'. `scope` is
    Claude Code's: user, project or local."""
    try:
        current = _current(c, scope)
    except ClientError as error:
        return f"unreadable: {error}"
    if current is None:
        return "not set up"
    if current.get("disabled"):
        return "disabled"
    same = current.get("command") == command[0] and list(current.get("args", [])) == command[1:]
    return "set up" if same else "outdated"


CLAUDE_SCOPES = ("user", "project", "local")


def _claude_servers(scope: str) -> dict:
    """Claude Code's servers of one scope. Read, not `claude mcp get`: its output joins the arguments with
    spaces, ambiguous for paths with spaces. user: ~/.claude.json; local: the same file, under this folder's
    project; project: .mcp.json in this folder."""
    if scope not in CLAUDE_SCOPES:
        raise ClientError(f"unknown scope {scope!r}; one of: {', '.join(CLAUDE_SCOPES)}")
    if scope == "project":
        return _read_json(Path.cwd() / ".mcp.json").get("mcpServers", {})
    config = _read_json(_home() / ".claude.json")
    if scope == "local":
        return config.get("projects", {}).get(str(Path.cwd()), {}).get("mcpServers", {})
    return config.get("mcpServers", {})


def _current(c: Client, scope: str = "user") -> dict | None:
    if c.style == "claude-cli":
        return _claude_servers(scope).get(NAME)
    path = c.path()
    if c.style == "codex":
        return _read_toml(path)[1].get("mcp_servers", {}).get(NAME)
    if c.style == "antigravity":
        return _read_json(path).get("mcpServers", {}).get(NAME)
    return _read_json(path).get(_servers_key(c.style), {}).get(NAME)


def add(c: Client, command: list[str], scope: str = "user") -> str:
    """Set the entry up, or update it. Returns what was done."""
    state = status(c, command, scope)
    if state.startswith("unreadable"):
        raise ClientError(f"{state[len('unreadable: '):]}. Add this by hand:\n{manual(c, command)}")
    if state == "set up":
        return "already set up"
    if c.style == "antigravity" and _agy():
        _run_agy(["mcp", "add", NAME, "--", *command])  # adds or updates
        _run_agy(["mcp", "enable", NAME])
    elif c.style == "antigravity":  # the app alone: the same file, written the way agy writes it
        path = c.path()
        data = _read_json(path)
        data.setdefault("mcpServers", {})[NAME] = {**_entry("mcpServers", command), "disabled": False}
        _write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    elif c.style == "claude-cli":
        if state == "outdated":
            subprocess.run(["claude", "mcp", "remove", NAME, "--scope", scope], capture_output=True)
        result = subprocess.run(["claude", "mcp", "add", "--scope", scope, NAME, "--", *command],
                                capture_output=True, text=True)
        if result.returncode != 0:
            raise ClientError((result.stderr or result.stdout).strip())
    elif c.style == "codex":
        path = c.path()
        text, data = _read_toml(path)
        block = _codex_block(command)
        tables = _codex_tables(text)
        if any(key == ENTRY for key, _ in tables):
            # Replace the entry's own table; its sub-tables (env, …) are the person's and stay.
            text = "".join(block + _blank_tail(lines) if key == ENTRY else "".join(lines) for key, lines in tables)
        elif NAME in data.get("mcp_servers", {}):
            raise ClientError(f"{path} sets up ghosthand in a form Ghosthand does not edit (an inline table or "
                              f"dotted keys), so it is left alone. Change it by hand:\n{manual(c, command)}")
        else:
            text = (text.rstrip("\n") + "\n\n" if text.strip() else "") + block
        _write(path, _codex_checked(path, text, command))
    else:
        path = c.path()
        data = _read_json(path)
        data.setdefault(_servers_key(c.style), {})[NAME] = _entry(c.style, command)
        _write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return {"outdated": "updated", "disabled": "turned back on"}.get(state, "added")


def remove(c: Client, scope: str = "user") -> bool:
    """Take the entry out. Returns False when there was none."""
    if c.style == "claude-cli":
        return subprocess.run(["claude", "mcp", "remove", NAME, "--scope", scope], capture_output=True).returncode == 0
    if c.style == "antigravity":
        if _current(c) is None:
            return False
        if _agy():
            _run_agy(["mcp", "remove", NAME])
            return True
    path = c.path()
    if c.style == "codex":
        text, data = _read_toml(path)
        if NAME not in data.get("mcp_servers", {}):
            return False
        kept = "".join("".join(lines) for key, lines in _codex_tables(text)
                       if key is None or (key != ENTRY and not key.startswith(ENTRY + ".")))
        kept = re.sub(r"\n{3,}", "\n\n", kept).strip("\n")
        kept = kept + "\n" if kept else ""
        try:
            left = tomllib.loads(kept).get("mcp_servers", {})
        except tomllib.TOMLDecodeError:
            left = {NAME: None}
        if NAME in left:  # an inline table or dotted keys: not something to cut out safely
            raise ClientError(f"{path} sets up ghosthand in a form Ghosthand does not edit (an inline table or "
                              f"dotted keys), so it is left alone. Remove it by hand.")
        _write(path, kept)
        return True
    data = _read_json(path)
    servers = data.get(_servers_key(c.style), {})
    if NAME not in servers:
        return False
    del servers[NAME]
    _write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return True


def _run_agy(args: list[str]) -> None:
    agy = _agy()
    if agy is None:
        raise ClientError("the Antigravity CLI (agy) is not installed")
    result = subprocess.run([agy, *args], capture_output=True, text=True)
    if result.returncode != 0:
        raise ClientError((result.stderr or result.stdout).strip() or f"agy {' '.join(args[:2])} failed")


def manual(c: Client, command: list[str]) -> str:
    """What to add by hand to this client's file."""
    if c.style == "claude-cli":
        return "claude mcp add --scope user ghosthand -- " + " ".join(command)
    if c.style == "antigravity" and _agy():
        return "agy mcp add ghosthand -- " + " ".join(command)
    if c.style == "codex":
        return f"In {c.path()}:\n{_codex_block(command)}"
    snippet = {_servers_key(c.style): {NAME: _entry(c.style, command)}}
    return f"In {c.path()}:\n{json.dumps(snippet, indent=2, ensure_ascii=False)}"
