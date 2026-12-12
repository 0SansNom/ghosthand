import json
import tomllib

import pytest

from ghosthand import mcp_clients
from ghosthand.mcp_clients import ClientError

COMMAND = ["/usr/bin/ghosthand", "mcp", "serve"]


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


def test_json_clients_keep_everything_else_and_back_up(home):
    cursor = mcp_clients.client("grok-build")
    path = home / ".cursor" / "mcp.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"mcpServers": {"other": {"command": "x"}}, "keep": 1}))
    assert mcp_clients.status(cursor, COMMAND) == "not set up"
    assert mcp_clients.add(cursor, COMMAND) == "added"
    data = json.loads(path.read_text())
    assert data["keep"] == 1 and data["mcpServers"]["other"] == {"command": "x"}
    assert data["mcpServers"]["ghosthand"] == {"command": COMMAND[0], "args": COMMAND[1:]}
    assert json.loads((home / ".cursor" / "mcp.json.bak").read_text())["keep"] == 1
    assert mcp_clients.add(cursor, COMMAND) == "already set up"
    assert mcp_clients.add(cursor, ["/new/ghosthand", "mcp", "serve"]) == "updated"
    assert mcp_clients.remove(cursor) and "ghosthand" not in json.loads(path.read_text())["mcpServers"]
    assert not mcp_clients.remove(cursor)


def test_vscode_uses_its_own_shape(home):
    vscode = mcp_clients.client("vscode")
    mcp_clients.add(vscode, COMMAND)
    data = json.loads(vscode.path().read_text())
    assert data == {"servers": {"ghosthand": {"type": "stdio", "command": COMMAND[0], "args": COMMAND[1:]}}}


def test_a_file_with_comments_is_never_rewritten(home):
    vscode = mcp_clients.client("vscode")
    vscode.path().parent.mkdir(parents=True)
    vscode.path().write_text('{\n  // mine\n  "servers": {}\n}\n')
    assert mcp_clients.status(vscode, COMMAND).startswith("unreadable")
    with pytest.raises(ClientError, match=r"(?s)Add this by hand:.*\"servers\""):
        mcp_clients.add(vscode, COMMAND)
    assert "// mine" in vscode.path().read_text()


def test_codex_table_is_added_updated_in_place_and_removed(home):
    codex = mcp_clients.client("codex")
    path = codex.path()
    path.parent.mkdir()
    path.write_text('model = "m"\n\n[mcp_servers.ghosthand]\ncommand = "/old"\nargs = []\n\n[profiles.fast]\nmodel = "mini"\n')
    assert mcp_clients.status(codex, COMMAND) == "outdated"
    assert mcp_clients.add(codex, COMMAND) == "updated"
    text = path.read_text()
    assert tomllib.loads(text)["mcp_servers"]["ghosthand"] == {"command": COMMAND[0], "args": COMMAND[1:]}
    assert '"mcp", "serve"]\n\n[profiles.fast]' in text
    assert mcp_clients.remove(codex)
    data = tomllib.loads(path.read_text())
    assert "mcp_servers" not in data and data["profiles"]["fast"]["model"] == "mini"


def test_unknown_client_names_the_known_ones():
    with pytest.raises(ClientError, match="grok-build, vscode"):
        mcp_clients.client("emacs")


def test_antigravity_state_is_read_from_its_file(home):
    agy = mcp_clients.client("antigravity")
    path = home / ".gemini" / "config" / "mcp_config.json"
    path.parent.mkdir(parents=True)
    entry = {"command": COMMAND[0], "args": COMMAND[1:], "disabled": False}
    path.write_text(json.dumps({"mcpServers": {"ghosthand": entry}}))
    assert mcp_clients.status(agy, COMMAND) == "set up"
    path.write_text(json.dumps({"mcpServers": {"ghosthand": {**entry, "disabled": True}}}))
    assert mcp_clients.status(agy, COMMAND) == "disabled"


def test_antigravity_app_alone_gets_the_file_agy_would_write(home, monkeypatch):
    monkeypatch.setattr(mcp_clients, "_agy", lambda: None)  # the app is installed, the CLI is not
    agy = mcp_clients.client("antigravity")
    assert mcp_clients.add(agy, COMMAND) == "added"
    entry = json.loads(agy.path().read_text())["mcpServers"]["ghosthand"]
    assert entry == {"command": COMMAND[0], "args": COMMAND[1:], "disabled": False}
    assert mcp_clients.status(agy, COMMAND) == "set up"
    assert '"mcpServers"' in mcp_clients.manual(agy, COMMAND)
    assert mcp_clients.remove(agy) and json.loads(agy.path().read_text()) == {"mcpServers": {}}
