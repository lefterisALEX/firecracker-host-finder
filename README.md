# firecracker-host-finder

[![CI](https://github.com/lefterisALEX/firecracker-host-finder/actions/workflows/docker-publish.yml/badge.svg)](https://github.com/lefterisALEX/firecracker-host-finder/actions/workflows/docker-publish.yml)
[![Docker Pulls](https://img.shields.io/docker/pulls/lalx/firecracker-host-finder)](https://hub.docker.com/r/lalx/firecracker-host-finder)
[![Image Size](https://img.shields.io/docker/image-size/lalx/firecracker-host-finder)](https://hub.docker.com/r/lalx/firecracker-host-finder)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Find cheap **bare-metal** servers you can host Firecracker microVM labs on —
across the Hetzner Server Auction and OVH Eco (including Kimsufi / SoYouStart).

It polls the auctions, applies hard filters (x86_64, hardware virtualization,
RAM, NVMe), ranks hosts by **price per usable microVM node**, compares each
against your current reference host, and pushes alerts for genuinely new deals.

## Why

[Firecracker](https://firecracker-microvm.github.io/) needs KVM (`/dev/kvm`),
which bare metal always provides (VPS/cloud almost never do). This tool hunts
the refurbished/dedicated auctions for the best value per lab node.

## Features

- **Sources:** Hetzner Server Auction and OVH Eco — both via public JSON APIs, no
  scraping (no headless browser needed).
- **Hard filters:** dedicated bare metal, x86_64, virtualization-capable CPU
  (Skylake+ / Zen 2+), RAM floor, SSD/NVMe, usable-disk floor, own-OS.
- **Sizing:** `usable_nodes = floor((RAM_GB − 8) / 2)`, `€/node = price / nodes`.
- **Ranking:** price per node, with location preference and a Zen 2 bonus
  (Firecracker snapshots only resume on the same CPU model).
- **Reference comparison:** vs-CPU / vs-RAM / vs-disk / combined ratios, plus the
  reference host shown inline where it would rank.
- **Alerts:** Pushover, only for hosts that beat your reference, and only **once**
  per host or per new-low price (idempotent, restart-safe).
- **Web UI:** compact sortable table, filters, auto-refresh, on-demand per-server
  AI review (optional, via OpenRouter).
- **Multi-arch Docker image** (amd64 / arm64 / armv7) published via GitHub Actions.

## Quick start (Docker)

Pulls the published multi-arch image from Docker Hub:

```bash
cp config.example.json config.json     # add Pushover creds + your reference host
docker compose up -d                   # UI on :8080, polls every 5 min
docker compose logs -f
```

Pin a released version instead of `latest` (recommended):

```bash
IMAGE=lalx/firecracker-host-finder:0.1 docker compose up -d
```

Build from source instead of pulling:

```bash
docker build -t firecracker-host-finder:latest .
IMAGE=firecracker-host-finder:latest docker compose up -d
```

## Quick start (local)

```bash
python3 watcher.py --config config.json --list      # ranked table
python3 watcher.py --config config.json             # loop + web UI
python3 watcher.py --config config.json --once --dry-run
```

Stdlib only — no dependencies. (When running outside Docker, override the
container paths: `--state ./state.json --cache ./llm_cache.json --port 8080`.)

## CLI

| command | purpose |
|---|---|
| `--list` | print the ranked table and exit |
| `--once` | single check (for cron) |
| *(no flag)* | loop + serve the web UI |
| `--dry-run` | print alerts instead of pushing |
| `--test-notify` | send a test Pushover |
| `--state` / `--cache` / `--port` | override paths/port |

## Configuration

See `config.example.json`. Highlights:

```jsonc
{
  "poll_interval_seconds": 300,
  "references": [                       // your current host(s); price_month drives alerts
    { "name": "proxmox", "cpu": "AMD Ryzen 7 3800X", "ram_gb": 64,
      "usable_disk_gb": 1920, "bandwidth": "500 Mbps", "price_month": 66.20 }
  ],
  "filters":  { "min_ram_gb": 32, "preferred_ram_gb": 64, "min_usable_disk_gb": 250 },
  "alerts":   { "only_better_than_reference": true,   // alert only if cheaper per node
                "beat_reference_max_price_per_node_ratio": 1.0 },
  "llm":      { "enabled": true, "auto": false, "model": "openai/gpt-4o-mini",
                "api_key": "" },                       // OpenRouter key
  "ui":       { "enabled": true, "port": 8080, "base_url": "http://host:8080" }
}
```

- **`only_better_than_reference`** — deterministic (no AI): a host alerts only if
  its `€/node` beats the reference's `€/node` (optionally gated by capacity).
- **`llm.auto: false`** — the model is never called on a schedule; reviews are
  triggered per-server from the UI and cached in `ai_scores.json`.

## How alerts stay quiet

State (seen prices, first-seen timestamps, and the last price notified per host)
lives in `state.json` on the `/data` volume. A host alerts **once**, and only
re-alerts if its price drops below the last price you were told about. Restarts
don't re-notify.

## Layout

```
watcher.py                    thin entrypoint -> hostfinder.cli:main (also: python3 -m hostfinder)
hostfinder/
  cli.py                      poll -> filter -> size -> compare -> alert (loop | --once | --list)
  cpu.py + cpu_table.json     CPU classifier (family/gen/cores/threads/Zen2) + specs table
  filters.py                  hard filters (bare metal, arch, CPU class, RAM, disk)
  scoring.py                  usable_nodes, €/node, vs-reference ratios, ranking
  notify.py                   Pushover + message formatting
  llm.py                      optional on-demand AI review (OpenRouter)
  ui.py                       stdlib HTTP server + single-page UI
  state.py                    shared state between poller and UI
  sources/                    hetzner_auction.py, ovh_eco.py -> normalized Listing
```

## Notes

- Both Hetzner and OVH catalog prices are **excl. VAT**, so they compare directly.
- `cpu_table.json` maps CPU models → cores/threads/generation; unknown models are
  rejected. Add new models as auctions rotate.
- OVH exposes no per-plan order URL; Hetzner orders use a per-server POST to the
  Robot market endpoint (the UI replicates it). OVH links to the Eco page.

## License

MIT — see [LICENSE](LICENSE).
