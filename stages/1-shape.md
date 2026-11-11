# Stage 1: Shape

Goal: decide whether and what to build. Ends at **G1 (HARD)**: go / no-go / reshape.

Judgment work runs on Opus. Fully interactive.

## Pick gstack-derived lenses (state which and why)

- **Interrogate demand (office-hours):** ask one at a time, push for specifics, reject hand-waving.
  1. Demand reality: who has this pain now, what proof (money, time, workaround)?
  2. Status quo: what do they do today, what does it cost?
  3. Desperate specificity: name one real person/company who needs it this week.
  4. Narrowest wedge: the smallest thing someone would pay for or use daily.
  5. Observation: what surprised you watching real use?
  6. Future-fit: does the wedge grow into the vision, or dead-end?
- **Premise challenge:** list the premises the idea rests on; mark each verified / assumed. Assumed + load-bearing → becomes a De-risk spike.
- **Alternatives:** at least two other shapes (including "don't build / buy / reuse"), one line each with tradeoff.
- **Scope mode (plan-ceo-review):** recommend one. >15 files or sprawling → Reduction; greenfield → Expansion; added capability to existing → Selective Expansion; a fix → Hold.
  - Expansion/Selective: 10x check, platonic ideal, delight scan (up to 5 adjacent ~30-minute improvements, user picks Add / Defer / Skip each).
  - Hold: complexity check, flag if >8 files or >2 new services.
  - Reduction: cut to the minimum that proves the bet.
  - Temporal check: what must be true at hour 1, hours 2-3, hours 4-5, hours 6+.
- Deferrals go into the Epic's Deferred / Not-in-scope lines.

Run domain grilling (`reference/grilling.md`) on whatever remains fuzzy. Glossary terms land in the repo's `GLOSSARY.md` as they resolve.

## Output

A shape brief (<=40 lines) in the vault: `Forge/<project>/Epic-<slug>.md` draft, with problem, wedge, premises, chosen scope mode, deferred list, top risks. Then **G1**: summarize in 8 lines, recommend go/no-go, wait.
