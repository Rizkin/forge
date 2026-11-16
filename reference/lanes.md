# The scheduler (`bin/lanes`)

One long-running process per project. It decides what runs next from the vault, starts `bin/runner` for it, and answers commands. No model
chooses what runs. Design: `forge-v2-slice2-handoff.md` (D1 to D16); code: `bin/forgelib/lanes.py`.

```
bin/lanes start --project P      # lock per project; runs until drained; runners outlive a stopped scheduler and are taken over on the next start
bin/lanes stop|drain --project P # no new launches; the scheduler exits when the running Tasks finish
bin/lanes status --project P     # the status note, or "no scheduler is running"
bin/lanes check-gates --project P
```

## Config: `[lanes.<project>]` in `~/.config/forge/config.toml`
| key | meaning |
|---|---|
| `repo` | the project's repository (required) |
| `base` | branch Tasks start from (`main`) |
| `workspace` | `"worktree"` (default: `<repo>-<task>` beside the repo) or `"clones"` (one clone per lane: `<clones_root>/<repo>-lane<n>`; a missing folder refuses the Task with `lane clone missing`) |
| `check` | the project's test command when a Task note has no `check:` (then `[projects.<p>].test_cmd`) |
| `gate_check` | argv list (no shell) run for a Task with `data_gate`; prints `{"status": "PASS"\|"FAIL"\|"MISSING", "counts": {...}}`; env `FORGE_PROJECT FORGE_TASK FORGE_TASK_STATUS FORGE_DATA_GATE`; 20 s; cached 60 s; anything else counts as `MISSING` |
| `env_allow` | extra variable names a runner may keep (the allow-list is PATH HOME TERM LANG USER, `FORGE_*`, `XDG_*`, git identity; nothing ending `_KEY` `_TOKEN` `_SECRET`) |
| `checks_args` | extra arguments for the `bin/checks --project P --repo R` run at start and every 6 hours (for example `["--only", "config,vault-path"]` for a sandbox with no GitHub remote) |
| `task_timeout_s` | kill a runner after this long (7200) |

Lane count, the cap after a usage limit and tier caps come from the orchestration (`lanes`, `lanes_after_limit`, `tier_caps`).

## Commands (inbox)
`$FORGE_STATE_DIR/lanes/<project>/inbox/*.json`, from the UI or chat (`lanes.send`): `kill` and `gate` need `"confirmed": true`.
`kill` (the whole process tree), `pause` (at the next node), `resume`, `relaunch`, `tier` (`args.tier`), `gate` (`args.decision` approve or reject), `stop`, `drain`.
Each is answered within 5 s and moved to `inbox/done/` with its `outcome`.

## What a lane shows
`busy` with its Task, or `idle` with a reason: `slot` (a ready Task waits for a tier cap), `blocker`, `needs_user`, `paused`, `drained`, `stopped`,
`usage_limit`, `checks_failed` (`bin/checks` failed; no new launches), `idle`. Every change is a `lane.state` point.

## Gates
A runner that reaches a hard stop or a G3 hit writes `$FORGE_STATE_DIR/gates/<project>/<task>-<node>.json` and exits `AwaitingGate`. `approve` retries the
node that stopped with its counters reset, or goes on past G3; `reject` stops the Task.
