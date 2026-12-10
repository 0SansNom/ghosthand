import pytest


@pytest.fixture(autouse=True)
def no_real_crash_reports(monkeypatch):
    """Runs record crash reports; tests must not read the ones on this Mac or a connected iPhone."""
    monkeypatch.setattr("ghosthand.diagnostics.crashes", lambda target, since, bundle_id=None, apps_only=False: [])
