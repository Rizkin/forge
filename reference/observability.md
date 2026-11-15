# Observability: events, shipper, reaper

Every Forge script writes start and end events to a local spool, so a running step is visible while it runs, not only when it ends.
Nothing here replaces the usage ledger (`~/.local/state/forge/usage/`); the two run side by side.

## Spool

`~/.local/state/forge/events/<project>/<task>.jsonl` (`_lanes.jsonl` for lane-driver events), mode 600, one JSON record per line:
`{"v":1, "type":"start"|"end"|"point"|"heartbeat", "ts", "trace_id", "span_id", "parent_id", "name", "project", "task", "attrs"}`.
Written by `bin/forgelib/events.py`. It refuses to write inside a git worktree or the vault, fails open (errors go to `errors.log`),
and never waits on the network.

A Task run is one trace: `bin/telemetry start` stamps `started` in `current.json`, and every script derives the same trace id from
`project:task:started`. The `task` root span has a fixed id, so `telemetry start` and `telemetry end` close one span. Child
processes learn their parent from env `FORGE_PARENT_SPAN`.

| Script | Spans |
|---|---|
| `bin/telemetry` | `task` |
| `bin/build` | `step.build` or `step.fix` > `model.call` per segment (first run, each resume, each fallthrough) > `tool.<name>`; `step.check` |
| `bin/review` | `step.review` > `model.call` per reviewer |
| `bin/ralph` | `step.ralph` > `ralph.loop` > `ralph.iteration` (the `bin/build` spans nest here) and `ralph.judge` |
| `bin/runner` | `node.<Node>` per node |
| verifier (Stage 5) | `step.verify` through `bin/obs span-start` / `span-end` |

Points: `quota.limit_hit`, `call.failed` (an error class, never the text), `proc.reaped`.

## Privacy rule (enforced in `events.py`)

No prompt, completion, diff, file, test output, command argument, book or web text, or secret is ever written. Attribute keys come from
an allowlist; a value is a number, a word from a fixed vocabulary (outcome, reason, error class, limit, verdict), or an identifier
matching `^[A-Za-z0-9._:/@-]{1,80}$` that is not secret-shaped. Anything else is dropped and counted in `errors.log` (the key, never
the value). Free text becomes a class first: `events.error_class(text)`, `events.first_word(cmd)`. Tool spans carry the tool name,
ok, and for shell tools the program name only. Tests scan every spool and every OTLP payload for a marker string.

## Shipper: `bin/obs`

`bin/obs ship` sends unsent records as OTLP/HTTP JSON to config `[obs] otlp_url = "http://host:port/v1/traces"`. There is no default
endpoint: with the key unset it does nothing and moves no offset. Receiver down: exits 0, keeps the offset, sends next time. Offsets
live in `events/.shipped.json`. Each script starts a detached ship at its end when a receiver is configured.

Config `[obs] ship_running` (default `false`): with it false, no `(running)` copy is sent; the UI and `bin/obs status` read running
state from the spool, and only finished spans and points ship. Status is ERROR (OTLP code 2) for the points `call.failed` and
`quota.limit_hit`, any span with `error_class`, and any `outcome` in `fail, error, infra, timeout, killed`; everything else is OK.
With `ship_running = true`, a span still open goes out as `<name> (running)` under a distinct span id (at most every 30 s), each copy carrying
`forge.supersedes=<previous running id>`. The finished span goes out under its real id with `forge.supersedes` naming the last running
copy, so receivers that replace by id and receivers that do not both end up with one finished span.
A heartbeating span (`forge.hb`: the builder calls) with no heartbeat for 10 minutes is `forge.stale=true`. Builders write a heartbeat
when a new output line arrives, at most once a minute.

`bin/obs status [--json | --md]`: receiver configured or not, spool size, unshipped records, running spans with elapsed minutes and
`STALE`, live orphan processes. `--md` is the "Running now" block for `lanes/_status.md`.
`bin/obs span-start NAME` prints a span id; `span-end ID`, `point NAME`, `heartbeat ID` complete the CLI. All fail open.

## Reaper: stuck and orphan processes

`bin/build`, `bin/review`, `bin/ralph` and `bin/runner` put `FORGE_RUN_ID` (fresh per call), `FORGE_OWNER_PID` and
`FORGE_RUN_PARENTS` (the chain of enclosing runs) in the env of everything they start. The env is inherited through `setsid`, so the
marker follows grandchildren that a process-group kill never reaches (Claude Code's Bash tool starts each command as a session leader).

- When a script ends, by any path, every process carrying its run id is killed (`proc.reaped`, reason `run_end`).
- `bin/build` kills a builder that prints nothing for `[build] idle_limit` seconds (default 1200, above Claude Code's 10-minute Bash cap)
  and returns `124, "no output for 20 min (idle)"`. The same "last line arrived" clock drives the heartbeat.
- `bin/build` also sweeps orphans (marked processes whose owner script is dead) in the background when it starts.
- `bin/reap` lists orphans; `bin/reap --kill [--task ID]` kills them (SIGTERM, 5 s, SIGKILL; `--json` for machines). Only processes with
  a marker, only this user's.
