# BS Task Manager — Hermes Plugin

Loopback-only Hermes tools for a running **BS Task Manager** (BrainSlayer OS ·
DNAi Task Manager Suite) dashboard. The plugin lets an agent query a local
instance and open its dashboard cleanly.

## Tools

| Tool | What it does | Endpoint(s) |
| --- | --- | --- |
| `bs_task_manager_status` | Instance identity, build, phase, PID, start time | `GET /api/health` |
| `bs_task_manager_metrics` | CPU/RAM pressure, GPU availability + key telemetry, local AI activity | `GET /api/status`, `GET /api/ai/activity` |
| `bs_task_manager_ancilla` | Ancilla AI health (`reachable`, `available`, `engine_name`, `engine_loaded`, `vram_mib`, `mode`, `stance`, `normal_mode`, `restore_pending`, `bench_paused`, `gpu_controller_state`, `frozen_count`, `windows_checked`, `reason`); never returns `request_token` or the raw payload | `GET /api/ancilla/status` |
| `bs_task_manager_launch` | Confirms reachability, then opens the dashboard in the default browser | `GET /api/health` + `webbrowser.open` |

## Configuration

`base_url` (string, default `http://127.0.0.1:8768`) — the dashboard URL.
Only loopback hosts are accepted (`127.0.0.1`, `localhost`, `::1`). Any other
host is rejected in code before a socket opens.

## Security & behaviour disclosure

- **Local HTTP reads only.** Every request goes to a loopback host that the
  code enforces; nothing leaves the machine.
- **Read-only.** The plugin never POSTs and never calls hardware-control,
  startup-editing or exit endpoints.
- **No shell commands, no subprocesses** except the default browser started by
  `bs_task_manager_launch` on explicit invocation.
- **No credentials, no environment reads, no telemetry, no analytics.**
- **Standard library only** (`urllib`, `json`, `webbrowser`) — no third-party
  dependencies, no compiled payloads, no self-update mechanism.
- Requests carry a fixed timeout (6 s) and a bounded read size (4 MiB).

## License compatibility

BS Task Manager is distributed under the MIT License (see the repository
`LICENSE`). This plugin is source-only Python under the same MIT terms; it
links against no BS Task Manager code — it speaks the dashboard's public local
HTTP API only.

## Installing

```bash
hermes plugins install bs-task-manager          # from the Hermes catalog, once listed
hermes plugins validate hermes-plugin           # local admission check
```

Point `base_url` at your instance (port 8768 is the portable default; the
installed app uses the same loopback contract).