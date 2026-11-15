# The local stack: Phoenix, Collector, UI

`bin/stack up|down|status` starts and stops three local services. Everything binds to 127.0.0.1; nothing leaves the machine.

| Service | What it is | Port | Health check |
|---|---|---|---|
| phoenix | Arize Phoenix 21.0.0, trace drill-down and search only | 6006 (HTTP), 4317 (gRPC) | `GET /healthz` |
| otelcol | OpenTelemetry Collector 0.165.0, turns Forge's OTLP JSON into protobuf for Phoenix | 4318 | `POST {}` to `/v1/traces` returns 2xx |
| ui | `bin/ui`, the read-only web UI (started once it exists) | 7070 | `GET /api/projects` |

The live view reads the event spool and runner state, never Phoenix. Phoenix is for drill-down.

## Installs (separate from Forge; `bin/` stays standard library only)

```bash
uv tool install arize-phoenix==21.0.0          # puts `phoenix` in ~/.local/bin
D=~/.local/share/forge/otelcol; mkdir -p $D && cd $D
curl -fsSLO https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v0.165.0/otelcol_0.165.0_linux_amd64.tar.gz
echo "78570dd4bd6570bc41eb327869ef913bbf91b87dd8170ebebbf43bec71f6370d  otelcol_0.165.0_linux_amd64.tar.gz" | sha256sum -c -
tar -xzf otelcol_0.165.0_linux_amd64.tar.gz otelcol && rm otelcol_0.165.0_linux_amd64.tar.gz
```

`bin/stack` writes `~/.local/share/forge/otelcol/config.yaml` itself (OTLP/HTTP in on 127.0.0.1:4318, `otlp_http/phoenix` out with
`encoding: proto`; the old name `otlphttp` is deprecated in 0.165). Phoenix runs with `PHOENIX_HOST=127.0.0.1`,
`PHOENIX_TELEMETRY_ENABLED=false`, `PHOENIX_ALLOW_EXTERNAL_RESOURCES=false`, `PHOENIX_DISABLE_MODEL_COST_AUTO_UPDATE=true` and its data in
`~/.local/share/forge/phoenix`. Each child gets a minimal environment (PATH, HOME, locale, `FORGE_STATE_DIR`, `FORGE_CONFIG`): no tokens.

## Config (defaults live in code; a missing section works)

```toml
[stack]
phoenix_bin = "phoenix"            # a name on PATH (or ~/.local/bin), or a path
otelcol_bin = "~/.local/share/forge/otelcol/otelcol"
otelcol_config = "~/.local/share/forge/otelcol/config.yaml"
phoenix_dir = "~/.local/share/forge/phoenix"
otlp_port = 4318
# wait_s = 120                     # how long `up` waits for a service to turn healthy (default 120 for Phoenix, 20 for the others)
[phoenix]
port = 6006
grpc_port = 4317
[ui]
port = 7070
[obs]
otlp_url = "http://127.0.0.1:4318/v1/traces"   # unset: nothing is shipped
ship_running = false               # true: also ship "(running)" copies of open spans (they pile up in Phoenix)
```

## Behaviour

- `up` is idempotent. A pid file whose process is gone, or whose pid now belongs to another program (command line no longer matches), is
  stale: it is removed and the service starts again. Another program holding the port is refused, never killed.
- If Phoenix fails, the Collector is not started (its spans would be dropped).
- `down` signals each service's whole process group, escalates to SIGKILL after 10 s, then counts what is left in that group. It exits 1
  if any process remains.
- Pid files and logs: `$FORGE_STATE_DIR/stack/<service>.pid|.log`. `FORGE_STATE_DIR` must be outside every git repo.
- Trace links: Phoenix's `GET /v1/projects` returns each project's `id` already in the form the page URLs use, so a trace is
  `http://127.0.0.1:6006/projects/<id>/spans/<trace_id>`.
