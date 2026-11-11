# Stage 3: De-risk

Risk-first: attack the scariest unknowns before building slices. Runs between spec and the first build (after G2 if tickets exist; spikes may also precede G2 to settle a spec question).

1. List risks from Shape premises and spec: technical (can it work), integration, performance, data, cost.
2. Rank by (probability wrong x cost if wrong). Take the top ones only.
3. For each, run a **spike**. A question answerable by running something becomes a prototype, not a debate.

## Prototype rule: no decision, no prototype

State the decision it will inform and the options before writing code. If no decision depends on it, don't build it.

- Throwaway branch `spike/<slug>`; never merged.
- Pick form: **logic** (terminal/script exercising state or a algorithm) or **UI** (a few variants on one route, switchable). Keep it ugly and fast.
- Output: the decision (chosen option, evidence, what was rejected) and a spike note of at most 10 lines in `Forge/<project>/spikes/<slug>.md`.
- Anything that encodes a decision better than prose (state machine, schema, type shape) may be inlined into the spec, marked as from a prototype.
- Delete the branch and any scratch code afterwards.

4. Update the spec/tickets if a spike changes them. If it changes the approved spec, stop and tell the user (G2 reopened).
