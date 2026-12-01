# TDD rules

Features use this (Matt's model). Bug regressions use `playbooks/bugfix.md`.

- **Red before green.** Failing test first, then only enough code to pass. No speculative features.
- **One slice at a time:** one seam, one test, one minimal implementation per cycle; each test is a tracer bullet informed by the last. Never write all tests first.
- **Seams:** test only at pre-agreed public boundaries; give each seam a note on what it catches and misses. No test at an unconfirmed seam. Seams are internal: they live in Implementation decisions, not the approved examples.
- **Examples are fixed:** the builder brief carries the Story example ids, and builders cannot alter the acceptance examples. A change to an example stops for the user, like any change to the approved spec.
- **Good test:** reads like a spec ("user can check out with valid cart"), uses public API only, survives refactors, one logical assertion.
- **Bad:** mocks internal collaborators, tests private methods, asserts call counts/order, verifies through a side channel (querying the DB instead of the interface), name describes how not what.
- **Tautological:** expected value recomputed the way the code computes it. Use an independent literal or worked example.
- **Mock at system boundaries only** (external APIs, time/randomness, sometimes DB/filesystem); never your own modules. Inject dependencies; prefer SDK-style per-operation functions over one generic fetcher.
- Refactoring is not part of the red-green loop; it happens at review.
- **Red main:** if main was already red at first use and the user accepted a baseline (`bin/checks --baseline accept`), those named tests are known failures: don't fix them in an unrelated Task, and never add to them. Everything else must be green.
