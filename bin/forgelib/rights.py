"""C11: decision rights at the builder hand-off. Builders change implementation only; anything past the C4 commitment boundary
goes back to the product owner as a change request, never into the code.

    with_rule(prompt) -> the prompt with RULE appended once (bin/build does this for every builder run)
    request(text) -> the builder's last `CHANGE REQUEST:` line, or None
A request stops the run with EXIT whatever the tests say: bin/build exits EXIT, bin/ralph stops iterating, and bin/runner
holds the Task at a hard stop for the user.
"""
import re

EXIT = 78
RULE = ("Decision rights: you change implementation only. If finishing this Task needs a change to user-visible behaviour, an "
        "acceptance example, a data schema or public API, the hosting tier or cost, or the appetite, do not make that change. Stop, "
        "and end your reply with one line that starts with the words CHANGE REQUEST and a colon, then what would change and why. "
        "The product owner decides. When nothing outside the implementation needs to change, leave that line out.")
MARK = re.compile(r"^[ \t>*_`-]*CHANGE REQUEST:[ \t*_`]*(\S.*)$", re.M)
STDERR = "HARD: change request from the builder: "
NULL = re.compile(r"(none|n/?a|nil|nothing|no|no changes?|none needed|not needed|no change needed|no changes needed|not applicable)"
                  r"( needed| required)?", re.I)


def with_rule(prompt):
    return prompt if RULE in prompt else prompt.rstrip("\n") + "\n\n" + RULE + "\n"


def request(text):
    """The last real request; a filled-in "none" or "n/a" slot is not one."""
    for found in reversed(MARK.findall(text or "")):
        req = found.strip()
        bare = req.strip(" \t*_`.;:!()[]-")
        if bare and not NULL.fullmatch(bare):
            return req[:300]
    return None


def from_stderr(err):
    """The request text bin/build printed, for bin/runner's hard stop."""
    for line in reversed((err or "").splitlines()):
        if line.startswith(STDERR):
            return line[len(STDERR):].strip()
    return None
