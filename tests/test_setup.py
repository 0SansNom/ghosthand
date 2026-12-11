import pytest
from starlette.testclient import TestClient

from ghosthand import credentials, readiness, web
from ghosthand.physical import PhysicalDevice
from ghosthand.simctl import Simulator

KEY = "sk-ant-api03-test"


@pytest.fixture
def api_accepts(monkeypatch):
    """The API accepts any well-formed key; nothing goes over the network."""
    checked = []
    monkeypatch.setattr("anthropic.Anthropic", lambda **kwargs: checked.append(kwargs) or FakeAnthropic())
    return checked


class FakeAnthropic:
    class models:
        @staticmethod
        def list(limit):
            return []


def test_the_key_is_checked_kept_in_the_keychain_and_the_environment_wins(api_accepts, memory_keychain, monkeypatch):
    assert credentials.key_source() is None
    with pytest.raises(credentials.CredentialsError, match="start with sk-ant-"):
        credentials.store_key("hello")
    credentials.store_key(f"  {KEY}\n")
    assert api_accepts[0]["api_key"] == KEY
    assert memory_keychain.passwords[(credentials.SERVICE, credentials.ACCOUNT)] == KEY
    assert credentials.key_source() == "keychain" and credentials.keychain_key() == KEY
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-env")
    assert credentials.key_source() == "environment" and credentials.keychain_key() is None
    assert credentials.forget_key() and not credentials.forget_key()


def test_the_agent_uses_the_keychain_key(api_accepts, memory_keychain):
    from ghosthand.llm import Claude
    memory_keychain.set_password(credentials.SERVICE, credentials.ACCOUNT, KEY)
    Claude()
    assert api_accepts[-1] == {"api_key": KEY}


def sim(name, runtime="iOS 27.2", state="Shutdown"):
    return Simulator(f"UDID-{name}-{runtime}", name, state, runtime)


def test_with_nothing_running_the_plain_iphone_of_the_newest_ios_is_chosen(monkeypatch):
    monkeypatch.setattr(readiness, "resolve_target", lambda selector=None: (_ for _ in ()).throw(
        readiness.TargetError("no booted simulator or reachable iPhone")))
    monkeypatch.setattr(readiness.simctl, "list_simulators", lambda: [
        sim("iPhone 17 Pro Max"), sim("iPhone 17"), sim("iPhone 16", "iOS 26.4"), sim("iPad (A16)")])
    target, why = readiness.choose_target()
    assert target.name == "iPhone 17" and target.runtime == "iOS 27.2" and "no simulator is running" in why


@pytest.fixture
def xcode_ok(monkeypatch):
    class Done:
        returncode, stdout, stderr = 0, "Xcode 27.2\n", ""
    monkeypatch.setattr(readiness.subprocess, "run", lambda *args, **kwargs: Done())


def test_an_iphone_lists_what_the_person_does_in_order(xcode_ok, monkeypatch):
    monkeypatch.setattr(readiness.physical, "signing_team", lambda: None)
    phone = PhysicalDevice("PHONE", "iPhone de test", "iOS 27.3", "paired", "wired", "disabled")
    checks = readiness.check(phone)
    assert [(c.id, c.ok) for c in checks] == [("xcode", True), ("device", True), ("developer_mode", False),
                                              ("signing", False), ("key", False)]
    assert "Privacy & Security > Developer Mode" in checks[2].fix and "Accounts" in checks[3].fix
    assert not readiness.ready(checks)  # the runner waits until these are done


def test_a_stopped_simulator_and_runner_are_things_ghosthand_does_itself(xcode_ok, monkeypatch):
    monkeypatch.setattr(readiness.runner, "is_running", lambda udid: False)
    assert readiness.check(sim("iPhone 17"))[1].action == readiness.BOOT
    checks = readiness.check(sim("iPhone 17", state="Booted"))
    assert [(c.id, c.action) for c in checks if not c.ok] == [("runner", "start_runner"), ("key", "set_key")]
    monkeypatch.setattr(readiness.runner, "is_running", lambda udid: True)
    checks = readiness.check(sim("iPhone 17", state="Booted"))
    assert readiness.ready(checks) and not checks[-1].required  # the key is only needed by the agent


def test_the_console_takes_a_key_and_never_gives_it_back(api_accepts, monkeypatch):
    client = TestClient(web.create_app(web.Console()), base_url="http://localhost:8000")
    assert client.put("/api/key", json={"key": "nope"}).status_code == 400
    saved = client.put("/api/key", json={"key": KEY})
    assert saved.json() == {"ok": True, "source": "keychain"} and KEY not in saved.text
    assert client.put("/api/key", json={"key": KEY}, headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.get("/api/key").status_code == 405
    assert client.delete("/api/key").status_code == 403  # writes, deletes included, must be JSON (CSRF)
    assert client.request("DELETE", "/api/key", json={}).json() == {"ok": True}


def test_the_console_reports_the_setup(xcode_ok, monkeypatch):
    monkeypatch.setattr(readiness, "resolve_target", lambda selector=None: sim("iPhone 17", state="Booted"))
    monkeypatch.setattr(readiness.runner, "is_running", lambda udid: True)
    client = TestClient(web.create_app(web.Console()), base_url="http://localhost:8000")
    setup = client.get("/api/setup").json()
    assert setup["ready"] and setup["device"]["name"] == "iPhone 17"
    assert [c["id"] for c in setup["checks"]] == ["xcode", "device", "runner", "key"]


def test_a_face_id_refusal_says_what_to_do(tmp_path):
    from ghosthand import runner
    log = tmp_path / "runner.log"
    log.write_text('Failed to initialize for UI testing: Error Domain=com.apple.LocalAuthentication Code=-4 '
                   '"Authentification annulée."')
    assert any("Face ID" in hint for hint in runner._hints(log))


def test_mcp_clients_start_the_server_from_the_checkout_or_the_installed_command(monkeypatch, tmp_path):
    from ghosthand import cli
    monkeypatch.setattr(cli, "IN_CHECKOUT", True)
    assert cli._serve_command()[1:3] == ["--directory", str(cli.PROJECT_ROOT)]
    monkeypatch.setattr(cli, "IN_CHECKOUT", False)
    (tmp_path / "ghosthand").write_text("")
    monkeypatch.setattr(cli.sys, "executable", str(tmp_path / "python"))
    assert cli._serve_command() == [str(tmp_path / "ghosthand"), "mcp", "serve"]


def test_the_runner_project_ships_with_the_package():
    import tomllib
    from pathlib import Path
    project = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    assert project["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"] == {
        "Runner": "ghosthand/runner_project"}
