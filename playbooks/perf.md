# Perf issue

Measure before and after; no optimization without a number. Opus judges, tiers build.

Seven mantras, in order:
1. **Define the metric and target** (latency p50/p95, throughput, memory, cost) and the workload that produces it.
2. **Benchmark honestly**: answer the checklist below before trusting any number.
3. **Profile; find the bottleneck** - don't guess. One hot spot at a time.
4. **Remove work before making work faster** (delete, cache, batch, skip) - subtract before you add.
5. **Change one thing**, re-measure on the same workload.
6. **Keep a regression guard** (a benchmark or budget test in the repo) if the gain matters.
7. **Report before/after numbers** with variance, and what you did not measure.

## Benchmark checklist (7)
1. Does the workload match production shape and size?
2. Is it warmed up, and are caches in the same state before and after?
3. Enough runs to see variance? Report spread, not one number.
4. Is the machine quiet (no competing load, same hardware both runs)?
5. Are you measuring the thing you changed, not setup or I/O noise?
6. Does the result stay correct (outputs identical or intentionally different)?
7. Could another person rerun it from your command alone?

PR Verification section carries the before/after table. Merge danger: perf changes that alter behavior under load are usually two-way doors; say so only if true.
