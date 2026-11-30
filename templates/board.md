---
type: board
project: PROJECT
template_version: 4
---
# PROJECT board

Queries only. Edit a Task's `status` in its Properties panel and this updates.

## Now
One line per Task that is doing or blocked: stage, budget used, active minutes, the last event in plain words. **BLOCKED: needs your decision** means the failure budget stopped it and only you can move it on (the Task note has the options). Blank parts are Tasks that have not written telemetry yet.
```dataviewjs
const P = "PROJECT";
const t = dv.pages(`"Forge/${P}"`).where(p => p.type === "task" && (p.status === "doing" || p.status === "blocked")).sort(p => p.file.name);
const line = p => {
  const parts = [p.file.link, p.stage != null ? "stage " + p.stage : "", p.budget_used ? String(p.budget_used) : "",
    p.elapsed_min != null ? p.elapsed_min + " min elapsed" : "", p.last_event ? "last: " + p.last_event : ""];
  if (p.status === "blocked") parts.push(p.needs_user ? "**BLOCKED: needs your decision**" : "blocked: " + (p.blocked_reason ?? ("waits on " + (p.blocked_by ?? []).join(", "))));
  return parts.filter(Boolean).join(" · ");
};
if (t.length) dv.list(t.map(line).values);
else dv.paragraph("Nothing is running or blocked.");
```

## Summary
```dataviewjs
const P = "PROJECT";
const t = dv.pages(`"Forge/${P}"`).where(p => p.type === "task");
const n = s => t.where(p => p.status === s).length;
const stages = t.where(p => p.status !== "done").map(p => p.stage).values.filter(Boolean);
const cur = stages.length ? Math.min(...stages) : "-";
dv.paragraph(`**${n("done")}/${t.length} done** · doing ${n("doing")} · blocked ${n("blocked")} · current stage ${cur}`);
```

## Outcome reviews
On or after an Epic's brief `Review date`, until the recorded review is one `bin/outcome check` accepts; a partial or misspelled record keeps the reminder up. `outcome_review: false` on an Epic opts it out.
```dataviewjs
const P = "PROJECT";
const today = dv.date("today");
const VERDICTS = ["achieved", "adjust", "stop"];
const DATE = /^\d{4}-\d{2}-\d{2}$/;
const CLASS = /^(defect|scope gap|design gap|wrong assumption)\s*:\s*(\S.*)$/i;
const PLACEHOLDER = /^<.*>$|^(tbd|todo|\?+|-+)$/i;
const recorded = p => {
  if (p.outcome_review === false) return true;
  const v = String(p.outcome ?? "").trim().toLowerCase();
  if (!VERDICTS.includes(v)) return false;
  const raw = p.reviewed_on;
  const on = String((raw && typeof raw.toISODate === "function" ? raw.toISODate() : raw) ?? "").trim();
  if (!DATE.test(on)) return false;
  const rd = dv.date(on);
  if (!rd || !(rd <= today)) return false;
  const f = p.outcome_findings;
  if (!Array.isArray(f)) return false;
  const read = x => { const m = String(x ?? "").trim().match(CLASS); return !!m && !PLACEHOLDER.test(m[2].trim()) && m[2].trim(); };
  if (v !== "achieved" && !f.some(read)) return false;
  return f.every(read);
};
const due = [];
const epics = dv.pages(`"Forge/${P}"`).where(p => p.type === "epic" && p.file.folder === `Forge/${P}` && p.file.name.startsWith("Epic-") && !recorded(p)).values;
for (const e of epics) {
  const text = String(await dv.io.load(e.file.path) ?? "");
  const brief = text.split(/^## /m).find(s => s.split("\n", 1)[0].trim().toLowerCase() === "brief") ?? "";
  const date = brief.split("\n").map(l => {
    const m = l.trim().match(/^- ([A-Za-z ]+?): *(.*)$/);
    return m && m[1].trim().toLowerCase() === "review date" ? m[2].trim() : null;
  }).find(x => x !== null);
  if (date && DATE.test(date) && dv.date(date) <= today) due.push(`**outcome review due**: ${e.file.link} (review date ${date})`);
}
if (due.length) dv.list(due);
else dv.paragraph("No outcome review due.");
```

## Hill chart
One row per Story (done tasks / all tasks).
```dataviewjs
const P = "PROJECT";
const t = dv.pages(`"Forge/${P}"`).where(p => p.type === "task");
const key = p => String(p.story ?? "(no story)");
const stories = [...new Set(t.map(key).values)].sort();
const row = (name, ts) => {
  const d = ts.where(p => p.status === "done").length, tot = ts.length || 1;
  const pos = Math.round((d / tot) * 20);
  const line = Array.from({length: 21}, (_, i) => i === pos ? "●" : (i === 10 ? "▲" : "─")).join("");
  return [name, "`" + line + "`", `${d}/${ts.length}`];
};
dv.table(["Story", "figuring it out ← ▲ → making it happen", "Done"],
  [row("**All**", t), ...stories.map(s => row(s, t.where(p => key(p) === s)))]);
```

## Board
```dataviewjs
const P = "PROJECT";
const t = dv.pages(`"Forge/${P}"`).where(p => p.type === "task").sort(p => p.file.name);
const cols = [["To do","todo"],["Doing","doing"],["Blocked","blocked"],["Done","done"]];
const card = p => {
  const id = p.file.link;
  const meta = [p.story ? "story " + p.story : "", "tier " + (p.tier ?? "?")];
  if (p.status === "done") meta.push(p.pr ? `[PR](${p.pr})` : "");
  else if (p.status === "blocked") meta.push("⏳ " + (p.blocked_reason ?? ("waits on " + (p.blocked_by ?? []).join(", "))));
  else meta.push("stage " + (p.stage ?? "?"));
  if (p.spend_warning) meta.push("⚠ $" + Number(p.cost_usd ?? 0).toFixed(2));
  return `${id}<br>${meta.filter(Boolean).join(" · ")}`;
};
const lists = cols.map(([_, s]) => t.where(p => p.status === s).map(card).values);
const rows = Math.max(1, ...lists.map(l => l.length));
dv.table(cols.map((c, i) => `${c[0]} (${lists[i].length})`), Array.from({length: rows}, (_, i) => lists.map(l => l[i] ?? "")));
```

## Spend
API-equivalent $ from each Task's telemetry frontmatter (`cost_usd`, `tokens_total`). Soft warning only; work never pauses.
```dataviewjs
const P = "PROJECT";
const t = dv.pages(`"Forge/${P}"`).where(p => p.type === "task");
const usd = v => "$" + Number(v ?? 0).toFixed(2);
const tok = v => Number(v ?? 0).toLocaleString();
const sum = (xs, f) => xs.values.reduce((a, p) => a + Number(p[f] ?? 0), 0);
dv.paragraph(`**Project total:** ${tok(sum(t, "tokens_total"))} tokens · ${usd(sum(t, "cost_usd"))} · ${t.where(p => p.spend_warning).length} Task(s) ⚠ over spend_warn_usd`);
const key = p => String(p.epic ?? "(no epic)");
const eps = [...new Set(t.map(key).values)].sort();
dv.table(["Epic", "Tasks", "Tokens", "$"], eps.map(e => { const x = t.where(p => key(p) === e); return [e, x.length, tok(sum(x, "tokens_total")), usd(sum(x, "cost_usd"))]; }));
dv.header(4, "5 most expensive Tasks");
dv.table(["Task", "Status", "Tokens", "$"], t.where(p => p.cost_usd).sort(p => Number(p.cost_usd), "desc").limit(5)
  .map(p => [p.file.link, p.status, tok(p.tokens_total), (p.spend_warning ? "⚠ " : "") + usd(p.cost_usd)]));
```
