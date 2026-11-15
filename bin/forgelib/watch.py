"""What a builder's output stream tells us, without its content: heartbeats and one `tool.<name>` span per tool call.

bin/build's run_watched hands every raw output line to Watch.line(). Claude Code stream-json carries no timestamps, so each line is
stamped with its arrival time; a tool_use is paired with its tool_result by id. opencode (--format json) carries its own start and end
times on each finished tool part. Only the tool name, whether it succeeded, and for shell tools the program name (never an argument)
are recorded. Stdlib only; fails open.
"""
import json, time
from . import common, events

SHELL_TOOLS = {"bash", "shell", "sh"}


def _tool_name(name):
    return name if isinstance(name, str) and events.IDENT.match(name) and common.redact(name) == name else "other"


class Watch:
    def __init__(self, span, route, project=None, task=None):
        self.span, self.route, self.project, self.task = span, route or "", project, task
        self.open = {}

    def _start(self, name, inp, ts):
        attrs = {"tool": name, "openinference.span.kind": "TOOL"}
        if name.lower() in SHELL_TOOLS and isinstance(inp, dict) and inp.get("command"):
            attrs["cmd"] = events.first_word(inp["command"])
        return events.start(f"tool.{name}", self.project, self.task, attrs, parent=self.span, ts=ts)

    def line(self, raw, now=None):
        try:
            now = time.time() if now is None else now
            self.span.heartbeat()
            if not raw.lstrip().startswith("{"):
                return
            o = json.loads(raw)
            if not isinstance(o, dict):
                return
            if self.route.startswith("cli:claude"):
                self._claude(o, now)
            elif self.route == "cli:opencode":
                self._opencode(o, now)
        except Exception as ex:
            common.log_error("watch.line", ex)

    def _claude(self, o, now):
        msg = o.get("message")
        blocks = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(blocks, list):
            return
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if o.get("type") == "assistant" and b.get("type") == "tool_use" and b.get("id"):
                self.open[b["id"]] = self._start(_tool_name(b.get("name")), b.get("input"), now)
            elif o.get("type") == "user" and b.get("type") == "tool_result":
                s = self.open.pop(b.get("tool_use_id"), None)
                if s:
                    s.end(ts=now, ok=not b.get("is_error"))

    def _opencode(self, o, now):
        part = o.get("part")
        if o.get("type") != "tool_use" or not isinstance(part, dict):
            return
        state = part.get("state") or {}
        status = state.get("status")
        if status not in ("completed", "error"):
            return
        t = state.get("time") or {}
        t0 = t.get("start") / 1000 if isinstance(t.get("start"), (int, float)) else now
        t1 = t.get("end") / 1000 if isinstance(t.get("end"), (int, float)) else now
        self._start(_tool_name(part.get("tool")), state.get("input"), t0).end(ts=t1, ok=status == "completed")

    def close(self, now=None):
        """A tool still open when the run ends was cut off with it."""
        for s in list(self.open.values()):
            s.end(ts=now, ok=False, outcome="error")
        self.open.clear()
