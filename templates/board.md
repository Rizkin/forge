---
type: board
project: PROJECT
template_version: 2
---
# PROJECT board

Queries only. Edit a Task's `status` in its Properties panel and this updates.

## Summary
```dataviewjs
const P = "PROJECT";
const t = dv.pages(`"Forge/${P}"`).where(p => p.type === "task");
const n = s => t.where(p => p.status === s).length;
const stages = t.where(p => p.status !== "done").map(p => p.stage).values.filter(Boolean);
const cur = stages.length ? Math.min(...stages) : "-";
dv.paragraph(`**${n("done")}/${t.length} done** · doing ${n("doing")} · blocked ${n("blocked")} · current stage ${cur}`);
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
