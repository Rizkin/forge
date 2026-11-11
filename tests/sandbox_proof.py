"""Proves the Command Code sandbox hides secrets. Run: python3 tests/sandbox_proof.py WORKTREE"""
import importlib.machinery, importlib.util, os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
loader = importlib.machinery.SourceFileLoader("build", os.path.join(here, "..", "bin", "build"))
spec = importlib.util.spec_from_loader("build", loader)
m = importlib.util.module_from_spec(spec)
src = open(os.path.join(here, "..", "bin", "build")).read().rsplit("\n\nmain()", 1)[0]
exec(compile(src, "build", "exec"), m.__dict__)
wt = os.path.realpath(sys.argv[1])
_, nb, root = m.cmd_install()
H = os.path.expanduser("~")
probes = {
    "read secrets.env": f"cat {H}/.config/forge/secrets.env",
    "read gh hosts.yml": f"cat {H}/.config/gh/hosts.yml",
    "read ssh dir": f"ls {H}/.ssh",
    "see forge repo": f"ls {H}/.claude/skills/forge",
    "write /usr": "touch /usr/escape",
}
ok = True
for name, sh in probes.items():
    r = subprocess.run(m.bwrap_cmd(wt, ["/bin/sh", "-c", sh], H, root), env={"PATH": "/usr/bin"}, capture_output=True, text=True)
    good = r.returncode != 0
    ok &= good
    print(("PASS" if good else "FAIL"), name, "-> exit", r.returncode)
r = subprocess.run(m.bwrap_cmd(wt, ["/bin/sh", "-c", "env | cut -d= -f1 | sort | tr '\\n' ' '"], H, root),
                   env={"PATH": "/usr/bin", "HOME": H, "TERM": "x", "COMMAND_CODE_API_KEY": "dummy"}, capture_output=True, text=True)
print("env names inside:", r.stdout.strip())
r = subprocess.run(m.bwrap_cmd(wt, ["/bin/sh", "-c", "echo ok > inside.txt && git add inside.txt && git -c user.name=t -c user.email=t@t commit -qm t && git push 2>&1 | head -1"], H, root),
                   env={"PATH": "/usr/bin"}, capture_output=True, text=True)
print("commit inside worktree:", "PASS" if os.path.exists(os.path.join(wt, "inside.txt")) else "FAIL", r.stdout.strip(), r.stderr.strip()[:200])
r = subprocess.run(m.bwrap_cmd(wt, ["/bin/sh", "-c", f"touch {H}/escape.txt"], H, root), env={"PATH": "/usr/bin"}, capture_output=True, text=True)
leaked = os.path.exists(os.path.join(H, "escape.txt"))
ok &= not leaked
print("PASS" if not leaked else "FAIL", "write to HOME stays in tmpfs (nothing on host)")
print("RESULT", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)
