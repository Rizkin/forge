# C12: live-path fixes and secrets isolation

C12 (forge upgrade, branch feat/v2-upgrade) is recorded, not built. It waits for the user's approval, one change per commit, message naming C12.

## Hardcoded live-path fixes (recorded 2026-11-29)

- commands/forge-setup/SKILL.md, commands/forge-review/SKILL.md, commands/forge-sync/SKILL.md: resolve bin/ from the skill's own folder instead of `~/.claude/skills/forge`.
- reference/prerequisites.toml: the run=/fix= display strings name the live forge path. The check code already uses common.FORGE, so only the text changes.
- bin/forgelib/transcript.py: ROOT is hardcoded to `~/.claude/projects`. Read it from an env var, default unchanged.

## Secrets isolation (added by the user, 2026-11-29)

- Add a `FORGE_SECRETS` env override for `common.SECRETS` (bin/forgelib/common.py:5). Default stays `~/.config/forge/secrets.env`.
- Add a preflight test mode, so scripted live tests never open the live secrets.env. Today `Ctx.__init__` (bin/forgelib/checks.py:26) calls `common.load_secrets()` on every `bin/checks` run, and `common.redact` loads it too.

## Later phase: Astra's broker and sandbox design

Recorded, not built (2026-11-29). The user accepted phase 1 only (commit 6704dd3: G3's git check is allowlist-based). Phase 2 is this design, to be proposed only when the user asks. Astra's 12 points:

1. Replace command blocklisting with a capability boundary enforced at execution; diff scanning stays advisory.
2. A trusted broker takes typed operations with validated arguments, repository identity and explicit targets, and builds argv directly without a shell.
3. Safe = an allowlisted read operation run with controlled config, environment, executable and filesystem/network permissions.
4. Every mutation, unknown operation, unsupported option, ambiguous request, alias, shell fragment or arbitrary executable needs approval.
5. The broker never resolves user git aliases. It disables inherited system/global/repo config, hooks, external helpers, pagers and executable overrides, and supplies only vetted config.
6. The broker resolves repo paths itself, confines access to authorized repos, and rejects caller-supplied -C, -c and alternate repo paths.
7. Unapproved arbitrary code runs in an OS-enforced sandbox: read-only authoritative repos, disposable writable storage, no credentials, no network, no access to the broker's control channels.
8. Authoritative refs and remote credentials stay outside the sandbox. Protected refs and non-fast-forward/deletion limits are enforced on the remote as an independent boundary.
9. An approval binds one typed operation to repo, exact ref updates, expected old object IDs, destination and expiry; changed inputs need fresh approval.
10. Tests: allowlist and fail-closed behaviour for every unknown operation, option, alias, malformed input and config source.
11. Integration attacks: quotes, continuations, -C, -c aliases, + refspecs, shell expansion, alternate binaries, direct file writes, hooks, helpers, raw network clients.
12. Assert denied attempts leave authoritative refs and files unchanged and cannot reach remotes; verify approved operations, stale-approval rejection, concurrent ref changes and remote enforcement.

Challenge (accepted by the user): G3 guards the code forge ships, not the agent's own commands, so the broker is a different layer. It would break or complicate:

- worktrees: the broker's repo confinement and read-only authoritative repos fight `git worktree add`.
- PR branches and per-mutation approval: every commit or push needs a fresh approval.
- squash merge with `--delete-branch`: point 4 gates the deletion.
- CI and network: the sandbox has no network, and raw clients are blocked.

Point 8's remote enforcement is not available today. Master branch protection returns 403 on the private repo `Rizkin/forge` without GitHub Pro or a public repo (checked read-only 2026-11-29, no settings changed).

Open design questions before building: how worktrees and squash merge are allowed through, and what approval granularity keeps the normal flow usable.

## Why

The isolated live run of feat/v2-upgrade against ~/scratch/forge-testbed was blocked because bin/checks always opens the live secrets.env, which the user forbade. The run is parked until the user picks a route: a scratch-HOME run, doing this fix first, or a stages-only run without bin/checks.

## How to apply

When C12 is proposed, include all of the above, one file per change.
