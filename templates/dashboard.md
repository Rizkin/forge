---
type: dashboard
---
# Forge dashboard

Queries only.

## Projects
```dataviewjs
const t = dv.pages('"Forge"').where(p => p.type === "task");
const projects = [...new Set(t.map(p => p.project).values)];
dv.table(["Project","Done","Doing","Blocked"], projects.map(pr => {
  const x = t.where(p => p.project === pr);
  const c = s => x.where(p => p.status === s).length;
  return [dv.fileLink(`Forge/${pr}/_board`, false, pr), `${c("done")}/${x.length}`, c("doing"), c("blocked")];
}));
```

## Active Epics
```dataviewjs
const all = dv.pages('"Forge"');
const epics = all.where(p => p.type === "epic" && p.status !== "done");
dv.table(["Epic","Done/Total"], epics.map(e => {
  const x = all.where(p => p.type === "task" && String(p.epic).includes(e.file.name));
  return [e.file.link, `${x.where(p => p.status === "done").length}/${x.length}`];
}));
```

## Doing or blocked
```dataview
TABLE project, status, tier, blocked_reason FROM "Forge" WHERE type = "task" AND (status = "doing" OR status = "blocked") SORT updated DESC
```

## Recently merged
```dataview
TABLE project, pr, updated FROM "Forge" WHERE type = "task" AND status = "done" AND pr SORT updated DESC LIMIT 15
```
