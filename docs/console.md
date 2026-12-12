# Web console

```bash
uv run ghosthand ui            # http://localhost:8000, opens the browser
```

- **Live screen** of the simulator or iPhone: click to tap, hold for a long press, drag to swipe; Home, typing,
  opening an app or a URL; starting and stopping the runner.
- **Agent**: run a task (fast or reliable mode, step budget) and follow the plan and steps live.
- **Traces**: replay any run step by step (screen the agent saw, reason, outcome, checks, plan);
  ← → keys to navigate.
- **Elements**: the numbered list exactly as the model sees it.

The console listens on `127.0.0.1` only and refuses requests from other hosts or other sites (DNS rebinding, CSRF),
since it controls your phone.

API (used by the page and the SDK): `GET /api/devices`, `POST /api/devices/{udid}/runner`,
`GET /api/devices/{udid}/screen.jpg`, `GET /api/devices/{udid}/elements`, `POST /api/devices/{udid}/action`,
`GET|POST /api/tasks`, `GET /api/tasks/{id}`, `POST /api/tasks/{id}/cancel`,
`GET /api/traces`, `GET /api/traces/{id}`, `GET /api/traces/{id}/step-NNN.jpg`.

## Client SDK (tests, CI)

```python
from ghosthand_client import GhosthandClient

def test_dark_mode():
    result = GhosthandClient().run("Turn on dark mode in Settings", mode="reliable")
    assert result.succeeded, result.summary
```

See `packages/ghosthand-client/README.md`.
