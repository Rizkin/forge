# Wayfinder: huge, foggy efforts

Use when the destination is clear but the route isn't, and a single spec would be fiction. Ends by handing off to Stage 2 (to-spec) once the fog clears.

## Map note: `Forge/<project>/map.md`
Sections: **Destination**, **Notes**, **Decisions so far**, **Not yet specified** (fog of war), **Out of scope**.

## Decision tickets: vault notes with `type: decision`
`kind`: `research` (can run unattended), `prototype` (needs the user), `grilling` (needs the user), `task`. Blocking edges via `blocked_by`. Claim a ticket by setting `status: doing`. The frontier = tickets that are unblocked and unclaimed.

## Rules
- Resolve at most one ticket per session, except research tickets.
- Each resolution updates the map: move items from fog to decisions, add new tickets the answer reveals.
- Prototype tickets follow `stages/3-derisk.md`.
- When the Destination's fog is gone, run Stage 2 on the decisions, and the map becomes the Epic's background link.
