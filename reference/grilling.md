# Grilling

Interview relentlessly until shared understanding. Model it as a **design tree**: each decision branches into the decisions that hang off it.

Work in **rounds**. The **frontier** = every open decision whose prerequisites are settled. Ask the whole frontier in one round, numbered, each with your recommended answer, worded so "yes" accepts it:

```
❓ **Q1** - **<title>**: <body, with choices if any>

➡️ <recommended answer>
```

Wait for answers, recompute the frontier, repeat. A question depending on another open question belongs to a later round.

Facts are your job: dispatch a fresh-context subagent for anything findable; only questions downstream of it wait. Decisions are the user's.

Done when the frontier is empty and nothing is silently assumed. Do not act until the user confirms.

**Domain modeling while grilling:** challenge terms that conflict with `GLOSSARY.md`; sharpen fuzzy words into one canonical term (list `_Avoid_` words); invent concrete edge-case scenarios; cross-check claims against the code and surface contradictions. Update `GLOSSARY.md` the moment a term resolves (project-specific terms only, one or two sentences, no implementation detail; multi-context repos use `GLOSSARY-MAP.md`).

**ADRs** (`docs/adr/NNNN-slug.md`, a title plus 1-3 sentences): only when hard to reverse, surprising without context, and a real tradeoff.
