# Principles

Non-negotiables first, then the working rules.

**Non-negotiables**
- Prove it works: run it. "Tests pass" is evidence only if the tests could have failed.
- Fix root causes, not symptoms. Trace every shipped line to evidence.
- Never block on the human when a default exists: pick it, flag it in the report. Stop only at HARD gates or if a call would change the approved spec.
- Guard the context window: delegate lookups to subagents, return conclusions not dumps, one ticket per session.
- Never print, log or write secrets. Never send `.env` or secrets files to any provider.

**Working rules**
- Test behavior, not implementation (`tdd-rules.md`).
- Model the domain; make invalid states unrepresentable (types over runtime checks).
- Subtract before you add; migrate callers, then delete the legacy API.
- Foundational thinking: fix the layer where the problem originates; redesign from first principles when patches stack up.
- Exhaust the design space (at least two shapes) before committing.
- Separate before serializing shared state; make operations idempotent.
- Sequence work in verifiable units; each unit demoable alone.
- Encode lessons in structure (types, tests, lint, scripts) before prose.
- Minimize reader load: short, concrete, one idea per paragraph; no filler, no hedging.
- Boundary discipline: validate at the edge, trust inside.
- Build the lever: if a task repeats, make a script or tool.
- Explain the number: every metric shown needs its unit, baseline and what moves it.

**Subagents:** give each a self-contained brief (goal, files, constraints, vault fence if it writes there, what to return). Independent workstreams run in parallel; shared mutable state does not.

**Writing the reply:** lead with the outcome, then evidence, then what needs the user. No recaps of what they just said.
