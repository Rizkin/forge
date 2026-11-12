"""Board and dashboard notes are queries only, so scripts may regenerate them from templates."""
import os, re
from . import common


def _version(text):
    m = re.search(r"^template_version:\s*(\d+)", text, re.M)
    return int(m.group(1)) if m else 1


def _type(text):
    m = re.search(r"^type:\s*(\w+)", text, re.M)
    return m.group(1) if m else None


def refresh(cfg, project=None):
    """Upgrade existing _board.md/_dashboard.md to the current template; create the project's board if missing."""
    done = []
    root = common.vault_forge(cfg)
    tpl = os.path.join(common.FORGE, "templates")
    board_t, dash_t = open(os.path.join(tpl, "board.md")).read(), open(os.path.join(tpl, "dashboard.md")).read()
    want_b, want_d = _version(board_t), _version(dash_t)
    dpath = os.path.join(root, "_dashboard.md")
    cur = open(dpath).read() if os.path.exists(dpath) else None
    if cur is None or (_type(cur) == "dashboard" and _version(cur) < want_d):
        common.vault_write(cfg, "_dashboard.md", dash_t)
        done.append("_dashboard.md")
    for name in sorted(os.listdir(root)):
        d = os.path.join(root, name)
        if not os.path.isdir(d) or name.startswith((".", "_")):
            continue
        b = os.path.join(d, "_board.md")
        cur = open(b).read() if os.path.exists(b) else None
        if (cur is None and name == project) or (cur and _type(cur) == "board" and _version(cur) < want_b):
            common.vault_write(cfg, f"{name}/_board.md", board_t.replace("PROJECT", name))
            done.append(f"{name}/_board.md")
    return done
