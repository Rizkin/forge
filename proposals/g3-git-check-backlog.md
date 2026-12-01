# G3 git check: deferred findings

These are Opus's final-review findings on 6704dd3 (G3 phase 1: the git check is allowlist-based). All are deferred by product owner 2026-11-30.

Phase 2 is a different approach: Astra's broker and sandbox design, in [c12-dogfood-guard.md](c12-dogfood-guard.md#later-phase-astras-broker-and-sandbox-design). It replaces diff scanning as the boundary.

| # | Finding | Suggested fix | Status |
|---|---------|---------------|--------|
| 1 | Launcher commands hide git: `timeout 30 git push -f`, `find . -exec git push \;`, `flock`, `stdbuf`, `doas`, `watch`, `ssh host git ...` are not flagged, because git is checked only after WRAPPERS words or assignments. | Check every `git` token in a statement, whatever comes before it. Keep WRAPPERS only to decide whether the statement's command is a variable. | deferred by product owner 2026-11-30 |
| 2 | Environment assignments before allowlisted reads are not checked: `GIT_SSH_COMMAND=... git fetch`, `GIT_EXTERNAL_DIFF`, `GIT_PAGER`, `GIT_CONFIG_COUNT/KEY_n/VALUE_n` and `GIT_CONFIG_PARAMETERS` all classify clean, both bare and behind `env` or `sudo`. | Flag any `GIT_*` assignment, or any assignment at all, that comes before git in the same statement. Treat the args of `env` the same way. | deferred by product owner 2026-11-30 |
| 3 | The tokenization-failure fallback (GIT_UNREADABLE) is weaker than `_plain_git`. It checks the subcommand but not the arguments (`git fetch --prune 'x`, `git remote remove origin 'x`). It also misses options with separate values (`git -C /repo push -f 'x`) and quoted subcommands (`git "push" -f 'x`). | When a line containing `git` fails to tokenize, flag it as shell_unparsed and drop the regex. | deferred by product owner 2026-11-30 |
| 4 | Mutating fetch options pass as plain fetch: `--prune-tags`, `--update-head-ok`, `--set-upstream`, `--refetch`, `--unshallow`, `--recurse-submodules`. | Allowlist the fetch options too (for example `--dry-run`, `--tags`, `--quiet`, `--verbose`, `--depth`) and flag every other one. | deferred by product owner 2026-11-30 |
| 5 | The allowlist is duplicated: GIT_UNREADABLE hardcodes the subcommand list a second time instead of deriving it from SAFE_READS plus `remote`. | Build the regex from SAFE_READS, or remove it along with #3. | deferred by product owner 2026-11-30 |
| 6 | Test gaps: no test covers an allowlisted read behind an env assignment, git behind a launcher outside WRAPPERS, or an unparseable line with an allowlisted subcommand and unsafe arguments. `test_force_with_lease_in_a_git_command_is_now_clear` names history and duplicates the CLEAR case. | Add CLEAR cases for each bypass in #1 to #4. Rename or remove the duplicate test. | deferred by product owner 2026-11-30 |
