import os
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
PROJECT_ROOT = PACKAGE.parent
# A checkout has the runner's Xcode project next to the package; an installed copy (`uv tool install`)
# carries it inside the package (see pyproject.toml).
IN_CHECKOUT = (PROJECT_ROOT / "Runner").is_dir()
RUNNER_DIR = PROJECT_ROOT / "Runner" if IN_CHECKOUT else PACKAGE / "runner_project"
RUNNER_PROJECT = RUNNER_DIR / "GhosthandRunner.xcodeproj"

STATE_DIR = Path(os.environ.get("GHOSTHAND_HOME", Path.home() / ".ghosthand"))
DERIVED_DATA = STATE_DIR / "DerivedData"
RUNNERS_DIR = STATE_DIR / "runners"
TRACES_DIR = STATE_DIR / "traces"
