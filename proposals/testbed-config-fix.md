# Testbed config fix (2026-11-30, unattended)

## Found
- The G1 live run's `bin/checks` showed 7 blocking items: the `[roles]` and `[reviewers]` tables and `[vault].forge_dir` are missing from the config the testbed uses (`checks.py` lines 278 and 436 read them).
- Forge reads its config from `$FORGE_CONFIG`, else `~/.config/forge/config.toml` (`bin/forgelib/common.py:4`). No repo doc or runbook log records a `FORGE_CONFIG` value for the testbed, so nothing in the repo says the testbed has a config of its own.
- I could not look inside `/home/rizwa/scratch/forge-testbed`: listing it, `find` and Read were all refused in this session. So I could not confirm the config lies inside the testbed. The only documented location is `~/.config/forge/config.toml`, which is your live config and outside the testbed.
- Per the instructions, an unconfirmed or outside location means I edit nothing. No config file was touched (not the live config, not the testbed).
- The repo has no full example config. The lines below come from the keys the code reads (`checks.py`, `common.py`), with placeholder values only. `*_var` entries are variable NAMES, not values.

## Lines to add
Add them to whichever file the testbed run actually reads. If you ran with `FORGE_CONFIG=<path>`, use that file. If you did not set it, the run read `~/.config/forge/config.toml`: do not paste these over the live config. Point the testbed at its own copy instead (for example `FORGE_CONFIG=/home/rizwa/scratch/forge-testbed/config.toml`).

Keep any `[vault].path` and `fence` already there. Skip any table that already exists, since TOML refuses a table defined twice.

```toml
[vault]
path = "/home/rizwa/scratch/forge-testbed/vault"
forge_dir = "Forge"
fence = "forge writes only inside <vault>/Forge"   # must contain "only inside" (vault-fence check)

[roles]
judgment = "opus"
status_and_notes = "haiku"

[roles.build.tier2]
config_dir = "~/.config/forge/zai-config"            # placeholder: the testbed needs a Z.ai claude config dir
base_url = "https://api.z.ai/api/anthropic"          # placeholder
served_model = "glm"

[roles.build.tier3]
opencode_bin = "opencode"                            # placeholder
opencode_model = "opencode-go/PLACEHOLDER"           # placeholder: use a real opencode-go model
opencode_key_var = "OPENCODE_API_TOKEN"              # name of the variable only
command_code_bin = "cmd"                             # placeholder
command_code_model = "deepseek/deepseek-v4.1-flash"
command_code_key_var = "CC_API_TOKEN"                # name of the variable only

[roles.build.tier4]
model = "glm-4.5-air"

[reviewers.openai]
available = true
model = "PLACEHOLDER-openai-model"                   # placeholder: detect, or your Codex model

[reviewers.kimi]
available = false
model = "PLACEHOLDER-kimi-model"

[reviewers.zai]
model_id = "glm-5.3-flash"
key_var = "ZAI_API_TOKEN"                            # name of the variable only
```

Notes on the lines:
- `vault.path` is taken from the testbed vault location in the Epic notes. Check it matches what the run used.
- Copy the real tier 2, tier 3 and reviewer values from your live config if you want those checks green instead of just present. The placeholders only make the tables exist.
- A missing `[budget]` section is fine: the defaults are UNCALIBRATED placeholders (see `proposals/ship-checklist.md`, step e).

## What changed
Nothing outside this file. No config, vault, secrets file or testbed file was edited, listed or read. Only this note was added.

## What you must still do
1. Say which file the live run read (`FORGE_CONFIG` value or the default). I could not tell.
2. Put the lines above into the testbed's own config file. Do not put them into `~/.config/forge/config.toml` unless that is where you want them.
3. The OAuth token is yours: log in or set `CLAUDE_CODE_OAUTH_TOKEN` yourself. I wrote no token, key or secret value here and did not read `secrets.env`.
4. Rerun `bin/checks` against the testbed with you present. The remaining reds, if any, will then be real (login, missing tools), not the three missing config items.
