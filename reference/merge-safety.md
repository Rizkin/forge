# Merge safety

Merge per ticket. All must hold:

1. An **independent verifier** (never the author or builder) posted **PASS** (or PASS+NOTES with notes addressed or recorded) on the current head.
2. **CI is green** on that head. Classify any failure (flake, infra, real) before retrying.
3. No unresolved review threads; conflicts resolved.
4. Nothing irreversible in the diff without G3 approval (migrations that drop data, prod writes).
5. Head unchanged since verification: re-check by head SHA (or patch-id if rebased).

Command: `gh pr merge <n> --squash --match-head-commit <sha> --delete-branch`. After: confirm the branch is gone, set the Task `status: done` with the PR link, and report.

Babysitting a PR (watch CI, threads) never authorizes merging by itself. Stacked PRs merge bottom-up. Rebase pushes use `--force-with-lease` only on your own branch, and force-push to shared branches is G3.
