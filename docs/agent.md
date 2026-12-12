# Autonomous agent

```bash
uv run ghosthand key set                 # once: kept in the Keychain (or ANTHROPIC_API_KEY, or `ant auth login`)
uv run ghosthand run "Turn on dark mode in Settings"
uv run ghosthand traces                  # recent runs
```

Each step is **one independent request** to the model: the task, a text journal of previous steps and the current
screen (numbered elements + annotated screenshot). The model answers with **exactly one action**
(`tap_element`, `tap_point`, `tap_sequence`, `adjust`, `long_press_element`, `drag`, `pinch`, `swipe`, `swipe_points`,
`type_text`, `press_home`, `launch_app`, `open_url`, `wait_for_text`, `wait` or `finish`) and a one-sentence reason.
`tap_element` can double tap, `type_text` can tap a field first (`index`) and replace what it holds, and `swipe` can scroll the list or panel
around an element (`within`) rather than the screen's middle. `wait_for_text` returns as soon as a text shows or
leaves, in the element tree or drawn on screen, so the agent does not spend steps guessing how long to wait.

After each action the agent waits until two reads of the screen agree, at most 0.6 s, rather than a fixed pause:
XCUITest has usually waited out the animations already, so this takes about a quarter of a second. Filling a field
is one step (`type_text` with `index`), not a tap and then a type.

- Old screenshots are never resent: only the text journal grows, so the cost per step stays flat.
- An action with no visible effect is reported to the model ("the screen did not change"), and so are errors.
- Stops on `finish`, the step budget (`--max-steps`, default 30), a model refusal, or 3 answers without an action.
- Model: `claude-opus-5-5` at `low` effort by default (`--model`, `--effort`, or `GHOSTHAND_MODEL` /
  `GHOSTHAND_EFFORT`). Server-side refusal fallbacks (`fallbacks: "default"`) are enabled.

## Reliable mode

```bash
uv run ghosthand run "Turn on dark mode in Settings" --mode reliable
```

- **Plan**: before acting, one request produces 2 to 6 checkpoints, each with the evidence expected on screen.
- **Verification**: the agent claims a checkpoint with `checkpoint_done`; an independent reviewer, which took no
  action and sees only the screen and the journal, confirms or rejects it. `finish(success=true)` is reviewed the same
  way: after two rejections the task fails instead of reporting a false success.
- **Replanning**: `replan` when the situation no longer matches the plan.
- Slower and more expensive than `fast` (one extra request per checkpoint), but a reported success is a seen success.

There is no risk guard: the prompts tell the model not to complete purchases, deletions or
messages unless the task asks for them, and nothing else enforces it. Supervise runs on a real iPhone.

## Target check (before every tap)

The model decides from a screen captured seconds earlier; animations, loading or scrolling can move or replace
its target in the meantime. Right before tapping, the screen is read again:
- an element tapped by index is found again by type, label and identifier: tapped where it is now if it moved,
  not tapped at all (and reported to the model) if it is gone;
- a point tap aimed at a labeled element is cancelled if a different element is now under that point.

- an element under the keyboard or a Picture in Picture video is listed as `(covered by …)` and never tapped: the
  tap would type a key or hit the video. The video's real position comes from SpringBoard; the app playing it
  reports a wrong one.

The same check applies to `ios_tap` in the MCP server.

## Tap sequences

Video player controls and some menus disappear before the next turn. `tap_sequence` sends several taps in one
request; the runner performs them on the device, and a step given by label waits (up to 3 s) for that element to
appear after the previous tap, then for it to stop moving. When several elements carry the label, the one in front
(a sheet over its page) is tapped. A failing step stops the sequence and reports which steps were done. A step
given by index is found again on the screen just before the sequence starts, as a single tap is, in case it moved.
A sequence has at most 6 steps.

## Landscape

Apps that turn with the device work in landscape: the element list, screenshots and text read off the screen all
follow the app's orientation. The home screen stays in portrait on an iPhone.

## Apps that never stop animating

Some apps never tell XCUITest that their animations are over (Safari on an iPhone, with its welcome card, or in
landscape), and XCUITest waits for that before and after each action, up to minutes. The runner does not wait for
animations when it opens an app: it waits for the app to be in front and ready. When an action still takes over
10 s more than it asked for, the runner stops waiting for that app's animations until it restarts
(`/health` lists these apps).

## Wheels and sliders

A swipe sets a picker wheel or a slider only by luck. `adjust` sets them exactly with XCUITest: a wheel to one of
its rows, a slider to a position from 0 to 1. Rows are written in the device's language ("7 minutes", "7 min",
"07"), so a wheel also takes what is enough to find one, in any language: the row ignoring case and accents, its
number (`7`), or the start of it (`dec` for "décembre"). When that fits no row or several, the error names them.
On the command line: `ghosthand adjust -i 7 0.5`.

**Traces**: `~/.ghosthand/traces/<id>/` holds `run.json` (task, mode, plan, status, summary, duration, tokens),
`steps.jsonl` (one line per step, with checks) and `step-NNN.jpg` (the screen the model saw).

From an MCP client: `ios_run_task` starts the agent in the background, `ios_task_status` follows it and
`ios_task_cancel` stops it. The server uses the key in the Keychain (`ghosthand key set`), or one in its environment
(`claude mcp add … -e ANTHROPIC_API_KEY=…`).
