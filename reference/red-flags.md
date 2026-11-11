# Design red flags and vocabulary

Vocabulary: **module** (hides a decision), **interface** (what callers must know), **depth** (functionality behind the interface), **seam** (where behavior is observable), **adapter**, **leverage**, **locality** (a change touches one place).

Red flags, check each design and diff:
- **Shallow module:** interface about as complex as its body.
- **Information leakage:** same knowledge encoded in two modules.
- **Temporal decomposition:** split by when things happen instead of what they hide.
- **Pass-through method:** only forwards to another with the same signature.
- **Split ownership:** one concept managed in two places.
- **Two ways to do one task:** pick one, delete the other.
- **Importable internals:** callers reach past the interface.
- **Hand-synced list:** two lists that must be edited together; derive one from the other.

Deletion test: imagine deleting the module. Complexity vanishes → pass-through. Complexity reappears across callers → it earns its keep.

Lifecycle state (orders, jobs, sessions): model as one tagged state type; see the impossible-states skill.
