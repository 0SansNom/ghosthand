import pytest


@pytest.fixture(autouse=True)
def no_real_crash_reports(monkeypatch):
    """Runs record crash reports; tests must not read the ones on this Mac or a connected iPhone."""
    monkeypatch.setattr("ghosthand.diagnostics.crashes", lambda target, since, bundle_id=None, apps_only=False: [])


class MemoryKeyring:
    """Stands in for the macOS Keychain: tests must never read or write the real one."""

    priority = 1

    def __init__(self):
        self.passwords = {}

    def get_password(self, service, username):
        return self.passwords.get((service, username))

    def set_password(self, service, username, password):
        self.passwords[(service, username)] = password

    def delete_password(self, service, username):
        from keyring.errors import PasswordDeleteError
        if self.passwords.pop((service, username), None) is None:
            raise PasswordDeleteError("not found")


@pytest.fixture(autouse=True)
def memory_keychain(monkeypatch):
    memory = MemoryKeyring()
    for name in ("get_password", "set_password", "delete_password"):
        monkeypatch.setattr(f"keyring.{name}", getattr(memory, name))
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    return memory
