---
type: dashboard
template_version: 2
---
# Forge dashboard

Queries only. Prerequisites: [[_prerequisites]].

## Projects
```dataviewjs
const all = dv.pages('"Forge"');
const t = all.where(p => p.type === "task");
const checks = all.where(p => p.type === "checks");
const icon = s => ({green: "🟢", amber: "🟠", red: "🔴"})[s] ?? "—";
const when = v => v ? String(v).replace("T", " ").slice(0, 16) : "—";
const m = checks.where(p => p.project === "_machine").first();
if (m) dv.paragraph(`Machine checks: ${icon(m.status)} ${m.mode} · ${when(m.checked_at)} · [[_checks|details]]`);
const projects = [...new Set([...t.map(p => p.project).values, ...checks.map(p => p.project).values])].filter(p => p && p !== "_machine").sort();
dv.table(["Project", "Done", "Doing", "Blocked", "Checks", "Last checked", "Tokens", "$"], projects.map(pr => {
  const x = t.where(p => p.project === pr);
  const c = s => x.where(p => p.status === s).length;
  const k = checks.where(p => p.project === pr).first();
  const sum = f => x.values.reduce((a, p) => a + Number(p[f] ?? 0), 0);
  return [dv.fileLink(`Forge/${pr}/_board`, false, pr), `${c("done")}/${x.length}`, c("doing"), c("blocked"),
    k ? dv.fileLink(`Forge/${pr}/_checks`, false, `${icon(k.status)} ${k.mode}`) : "—", k ? when(k.checked_at) : "—",
    sum("tokens_total").toLocaleString(), "$" + sum("cost_usd").toFixed(2)];
}));
```

## Active Epics
```dataviewjs
const all = dv.pages('"Forge"');
const epics = all.where(p => p.type === "epic" && p.status !== "done");
dv.table(["Epic", "Done/Total", "$"], epics.map(e => {
  const x = all.where(p => p.type === "task" && String(p.epic).includes(e.file.name));
  return [e.file.link, `${x.where(p => p.status === "done").length}/${x.length}`, "$" + x.values.reduce((a, p) => a + Number(p.cost_usd ?? 0), 0).toFixed(2)];
}));
```

## 5 most expensive Tasks
```dataviewjs
const t = dv.pages('"Forge"').where(p => p.type === "task" && p.cost_usd);
dv.table(["Task", "Project", "Tokens", "$"], t.sort(p => Number(p.cost_usd), "desc").limit(5)
  .map(p => [p.file.link, p.project, Number(p.tokens_total ?? 0).toLocaleString(), (p.spend_warning ? "⚠ " : "") + "$" + Number(p.cost_usd).toFixed(2)]));
```

## Doing or blocked
```dataview
TABLE project, status, tier, blocked_reason FROM "Forge" WHERE type = "task" AND (status = "doing" OR status = "blocked") SORT updated DESC
```

## Recently merged
```dataview
TABLE project, pr, cost_usd, updated FROM "Forge" WHERE type = "task" AND status = "done" AND pr SORT updated DESC LIMIT 15
```
