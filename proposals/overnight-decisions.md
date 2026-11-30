# Overnight decisions, 2026-11-30 (confirmed by PO 2026-11-30)

change | question | my choice | why
---|---|---|---
all | bin/review, claude and codex need approval this session, so neither the Astra design step nor bin/review can run | Skip the Astra design; give each change its final review from a fresh Claude Opus subagent with the bin/review prompt, labelled as such | The change still gets an Opus review; nothing is sent outside the machine. Confirmed by PO 2026-11-30.
C7 | is the epic_refusal fail-open (config/vault error or no Task note -> bin/build runs without G1) hard or small? | HARD | A safety gate that fails open lets a build start without G1, the exact thing C7 is meant to stop. Confirmed by PO 2026-11-30.
3 (live run) | the fresh `claude -p` session needs approval this session | Not run; left for the morning | It cannot start without approval, and a subagent would not have the same fence. Confirmed by PO 2026-11-30.
C8 | where the brief lives and how G1 enforces it | A `## Brief` section in the Epic, checked by bin/priorart check; prior_art_approved now hashes the brief as well | One G1 check and one approval hash, so bin/build and the G2 hash already refuse a brief changed after G1. Confirmed by PO 2026-11-30.
C8 | review date: frontmatter or brief line? | Brief line `- Review date: YYYY-MM-DD` | One place, shown at G1; C10 can read it from there. Confirmed by PO 2026-11-30.
C8 | "top 3 risks": exactly 3 or up to 3? | 1 to 3 risks | The brief check accepts 1-3: a small brief may name fewer real risks instead of filler; 4 or more still refuses. Confirmed by PO 2026-11-30.
C11 | how a builder asks for a change past G2 | A last-line `CHANGE REQUEST: ...` in its reply; bin/build exits 78 even on green tests; runner hard-stops and blocks the Task | Uses the existing hard-stop path; no new state. Confirmed by PO 2026-11-30.
C9 | where G4 is enforced | `bin/signoff check` run by Stage 6 before G3; no runner node (the runner's G3 is per-Task merge, which the spec keeps soft) | Release is a session step today, not a script. Confirmed by PO 2026-11-30, for now; the follow-up is in the backlog (G4 runs only where Stage 6 calls bin/signoff).
C9 | per-Epic or per-Story setting | Epic frontmatter `signoff: epic` (default) or `story` | The setting sits next to the record it governs. Confirmed by PO 2026-11-30.
C9 | who decides "user-visible" | The session, stated in the G3 summary; no frontmatter opt-out | A note field a model writes would let it skip the gate. Confirmed by PO 2026-11-30.
