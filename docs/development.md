# Development

## Layout

- **`Runner/`** (Swift): an XCUITest app that runs on the device and serves a small HTTP API: accessibility tree, screenshots, taps, swipes, typing, buttons, app launching.
- **`ghosthand/`** (Python): drives simulators (`simctl`) and iPhones (`devicectl`), starts and talks to the runner, exposes everything as an **MCP server**, and includes an **autonomous agent** (Claude via the Anthropic API) and a **web console**.
- **`packages/ghosthand-client/`**: zero-dependency Python SDK to drive the console from pytest or CI.

## Tests

```bash
uv run pytest        # no device or API key needed: fake model and fake runner
```

The runner's request reader has its own Swift tests, run on a simulator:

```bash
xcodebuild test -project Runner/GhosthandRunner.xcodeproj -scheme GhosthandRunner \
  -destination "platform=iOS Simulator,name=iPhone 17" \
  -only-testing:GhosthandRunnerUITests/HTTPRequestTests CODE_SIGNING_ALLOWED=NO
```

`runner start` runs only `RunnerTests/testRunServer`, so these never run on a device.

## Runner API

Every request must send `Authorization: Bearer <token>`, checked as soon as the headers arrive. `runner start` creates the token and stores it in `~/.ghosthand/runners/`. Bodies are capped at 1 MB and headers at 64 KB, and a connection that has not sent a whole request within 10 s is closed. A request may take up to 90 s: XCUITest itself waits about a minute for an app that keeps animating. On the simulator the listener also accepts only connections from this Mac; an iPhone is reached through the CoreDevice tunnel, with the same token.

| Route | Purpose |
|---|---|
| `GET /health` | status, current app, whether the iPhone is locked |
| `GET /screen` | size in points, scale, orientation |
| `GET /screenshot?format=jpeg` | full-resolution PNG, or a point-sized JPEG |
| `GET /text?level=fast` | text read off the screen (Vision, accurate unless `fast`), in points; status bar excluded |
| `GET /tree?bundleId=&maxDepth=` | raw accessibility tree of the foreground app (+ system alerts) |
| `POST /tap` `{x, y, duration?, taps?}` | tap, long press, or double tap (`taps: 2`), in points |
| `POST /sequence` `{steps: [{x, y} \| {label?, identifier?}], timeout?}` | taps in a row; a labeled step waits for its element |
| `POST /adjust` `{x, y, value}` | set the picker wheel (`value`: a row) or slider (`value`: 0 to 1) at a point |
| `POST /swipe` `{fromX, fromY, toX, toY, duration?, hold?, holdAtEnd?}` | swipe; with `hold`, a drag |
| `POST /pinch` `{x, y, scale}` | pinch the zoomable view under the point, at its center |
| `POST /type` `{text}` | type into the focused field |
| `POST /erase` `{count?}` | Delete key, `count` times or for the whole field; answers how many characters are `left` |
| `POST /press` `{button}` | `home` (`volumeUp`/`volumeDown` on an iPhone) |
| `POST /launch` `{bundleId, relaunch?}` | open an app |
| `POST /terminate` `{bundleId}` | quit an app |
| `POST /known-apps` `{bundleIds}` | installed apps, used to find the foreground one (sent at startup) |
| `POST /open-url` `{url}` | open a URL or deep link |
| `POST /shutdown` | stop the runner |

## Editing the Xcode project

`Runner/GhosthandRunner.xcodeproj` is generated from `Runner/project.yml` with [XcodeGen](https://github.com/yonaskolb/XcodeGen): `cd Runner && xcodegen generate`.
