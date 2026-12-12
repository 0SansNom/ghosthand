# Benchmark

```bash
uv run ghosthand bench list                      # the tasks
uv run ghosthand bench run --repeat 3            # every task, 3 attempts each (needs an API key)
uv run ghosthand bench run dark-mode new-contact --mode reliable
```

Each task puts a **simulator** in a known state, hands its prompt to the agent, then reads the device's real state
to score it: `simctl ui` (appearance, text size, contrast) and the apps' own databases (Contacts, Calendar,
Safari history). No model judges the result. Prompts carry a value unique to each run, so earlier runs never count.

The agent's own verdict is recorded next to the device's. A **false success**, where the agent reports success and
the device disagrees, is counted separately: it is the failure that matters most. Reports, with steps, time and
tokens per run, are written to `~/.ghosthand/bench/` after each run. A run that breaks (the agent, a check) is
recorded as an error and the benchmark goes on, so the runs already done are never lost.

On a fresh simulator, an app's first launch shows screens that later launches do not (Calendar's welcome page,
permission prompts). To compare runs, open each app once first, or compare runs made on the same simulator.

The benchmark refuses real iPhones, since it changes settings and data. To check a task by hand, without a model:
`bench prepare <task>`, do it yourself, then `bench check <task>`.
