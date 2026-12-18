#!/usr/bin/env python3
"""Firecracker lab-host finder.

Finds bare-metal servers (Hetzner Server Auction, OVH Eco incl. Kimsufi /
SoYouStart) that can run Deployground's Firecracker conductor, applies the hard
filters from the brief, ranks by monthly price per usable microVM node, and
sends Pushover alerts for new matches and price drops.

Usage:
    python3 watcher.py --config config.json              # loop forever
    python3 watcher.py --config config.json --once       # single check (cron)
    python3 watcher.py --config config.json --list       # ranked table, no alerts
    python3 watcher.py --config config.json --dry-run    # print, do not push
    python3 watcher.py --config config.json --test-notify
"""

import argparse
import json
import os
import sys
import time

import filters
import scoring
import llm
import ui
import app_state
import cpu as cpu_mod
from datetime import datetime, timezone
from notify import format_match, pushover
from sources import hetzner_auction, ovh_eco
from sources.base import Listing

DEFAULT_CONFIG = {
    "pushover": {"token": "", "user": "", "device": "", "sound": "pushover", "priority": 0},
    "poll_interval_seconds": 300,
    "state_file": "state.json",
    "notify_existing_on_first_run": False,
    "new_within_hours": 24,
    "fresh_within_minutes": 15,
    "references": [
        {
            "name": "proxmox",
            "cpu": "AMD Ryzen 7 3800X",
            "cores": 8,
            "threads": 16,
            "ram_gb": 64,
            "ecc": True,
            "disk_type": "nvme",
            "usable_disk_gb": 1920,
            "bandwidth": "500 Mbps",
            "price_month": 0.0,
            "setup_fee": 0.0,
        },
    ],
    "sources": {
        "hetzner_auction": {"enabled": True},
        "ovh_eco": {"enabled": True, "subsidiary": "FR", "config_ram_gb": 64},
    },
    "filters": {
        "min_ram_gb": 32,
        "preferred_ram_gb": 64,
        "min_usable_disk_gb": 250,
        "reject_hdd_only": True,
        "locations": [],
    },
    "alerts": {
        "notify_on": ["new", "price_drop"],
        "prefer_zen2": True,
        "max_price_per_node_eur": None,
        "min_usable_nodes": 1,
        "only_better_than_reference": False,
        "beat_reference_max_price_per_node_ratio": 1.0,
        "beat_reference_min_overall": 0.0,
    },
    "weights": {"cpu": 1.0, "ram": 1.0, "storage": 1.0},
    "llm": {
        "enabled": False,
        "auto": False,
        "model": "openai/gpt-4o-mini",
        "api_key": "",
        "base_url": "https://openrouter.ai/api/v1/chat/completions",
        "max_listings": 40,
        "timeout": 60,
        "cache_file": "llm_cache.json",
    },
    "ui": {
        "enabled": True,
        "host": "0.0.0.0",
        "port": 8080,
        "base_url": "",
        "ai_file": "ai_scores.json",
    },
}


def _deep_merge(base, over):
    out = dict(base)
    for key, val in over.items():
        if isinstance(val, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], val)
        else:
            out[key] = val
    return out


def load_config(path):
    if not path:
        return _deep_merge(DEFAULT_CONFIG, {})
    with open(path) as f:
        return _deep_merge(DEFAULT_CONFIG, json.load(f))


def resolve_references(cfg):
    for ref in cfg.get("references", []):
        c = cpu_mod.classify(ref.get("cpu", ""))
        for key in ("cores", "threads", "perf", "zen2"):
            ref.setdefault(key, c[key])


def build_reference_listings(cfg):
    out = []
    for ref in cfg.get("references", []):
        out.append(scoring.enrich(Listing(
            source="reference",
            id=ref.get("name", "reference"),
            provider=ref.get("name", "reference"),
            cpu_name=ref.get("cpu", ""),
            url="",
            cores=ref.get("cores", 0),
            threads=ref.get("threads", 0),
            perf=ref.get("perf", 0.0),
            zen2=ref.get("zen2", False),
            ram_gb=ref.get("ram_gb", 0),
            ecc=ref.get("ecc", False),
            disk_type=ref.get("disk_type", "unknown"),
            usable_disk_gb=ref.get("usable_disk_gb", 0),
            disks=[],
            location=ref.get("location", ""),
            price_month=ref.get("price_month", 0.0),
            setup_fee=ref.get("setup_fee", 0.0),
            bandwidth=ref.get("bandwidth", ""),
            is_reference=True,
        ), cfg))
    return out


def build_rows(cfg, candidates):
    """Merge reference rows into the candidate list at their price/node."""
    rows = list(candidates)
    for ref in build_reference_listings(cfg):
        pn = ref.price_per_node if ref.price_per_node is not None else 1e9
        idx = 0
        while idx < len(rows):
            cp = rows[idx].price_per_node
            if cp is not None and cp > pn:
                break
            idx += 1
        rows.insert(idx, ref)
    return rows


def ui_url(cfg, listing=None):
    u = cfg.get("ui", {})
    if not u.get("enabled"):
        return ""
    base = (u.get("base_url")
            or f"http://{u.get('host', 'localhost')}:{u.get('port', 8080)}").rstrip("/")
    if listing is not None:
        return f"{base}/?id={listing.source}:{listing.id}"
    return base + "/"


def fetch_all(cfg):
    listings = []
    src = cfg["sources"]
    if src.get("hetzner_auction", {}).get("enabled"):
        listings += hetzner_auction.listings()
    if src.get("ovh_eco", {}).get("enabled"):
        o = src["ovh_eco"]
        listings += ovh_eco.listings(
            subsidiary=o.get("subsidiary", "FR"),
            config_ram_gb=o.get("config_ram_gb", 64),
        )
    return listings


def evaluate(cfg):
    ranked = scoring.rank(filters.apply(fetch_all(cfg), cfg["filters"]), cfg)
    if cfg.get("llm", {}).get("enabled") and cfg.get("llm", {}).get("auto"):
        ranked = llm.apply(ranked, cfg)
    return ranked


def _ref_price_per_node(cfg):
    ref = scoring.primary_reference(cfg)
    nodes = scoring.usable_nodes(ref.get("ram_gb", 0) or 0)
    if not nodes:
        return None
    price = ref.get("price_month", 0) or 0
    return price / nodes if price > 0 else None


def alert_worthy(l, cfg):
    a = cfg["alerts"]
    if a.get("min_usable_nodes") and l.usable_nodes < a["min_usable_nodes"]:
        return False
    cap = a.get("max_price_per_node_eur")
    if cap is not None and (l.price_per_node is None or l.price_per_node > cap):
        return False

    if a.get("only_better_than_reference"):
        ref_ppn = _ref_price_per_node(cfg)
        if ref_ppn is None:
            # No reference price set (reference price_month <= 0): cannot judge,
            # so don't silently drop every alert.
            print("[warn] only_better_than_reference is on but the reference "
                  "has no price_month; skipping the gate", file=sys.stderr)
        else:
            ratio = a.get("beat_reference_max_price_per_node_ratio", 1.0)
            if l.price_per_node is None or l.price_per_node > ref_ppn * ratio:
                return False
            min_overall = a.get("beat_reference_min_overall", 0.0)
            if min_overall and (getattr(l, "overall", None) is None
                                or l.overall < min_overall):
                return False
    return True


def _state_candidates(path):
    cands = [path]
    local = os.path.join(os.getcwd(), os.path.basename(path))
    if os.path.abspath(local) != os.path.abspath(path):
        cands.append(local)
    return cands


def load_state(path):
    for cand in _state_candidates(path):
        if cand and os.path.exists(cand):
            try:
                with open(cand) as f:
                    return json.load(f)
            except (OSError, ValueError):
                continue
    return None


def save_state(path, seen, first_seen, alerted):
    data = {"seen": seen, "first_seen": first_seen, "alerted": alerted}
    for cand in _state_candidates(path):
        try:
            parent = os.path.dirname(cand)
            if parent:
                os.makedirs(parent, exist_ok=True)
            tmp = cand + ".tmp"
            with open(tmp, "w") as f:
                json.dump(data, f, indent=2)
            os.replace(tmp, cand)
            if cand != path:
                print(f"[warn] {path} not writable; saved state to {cand}", file=sys.stderr)
            return
        except OSError:
            continue
    print(f"[warn] could not persist state to {path}", file=sys.stderr)


def _age_seconds(ts, now):
    try:
        t = datetime.fromisoformat(ts)
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
        return (now - t).total_seconds()
    except (ValueError, TypeError):
        return None


def _within(ts, now, seconds):
    age = _age_seconds(ts, now)
    return age is not None and age < seconds


def publish(cfg, rows):
    app_state.STATE["rows"] = rows
    app_state.STATE["primary"] = scoring.primary_reference(cfg)
    app_state.STATE["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    app_state.STATE["cfg"] = cfg


def annotate_new(cfg, ranked, state):
    now = datetime.now(timezone.utc)
    window = cfg.get("new_within_hours", 24) * 3600
    fresh = cfg.get("fresh_within_minutes", 15) * 60
    prev_first = (state or {}).get("first_seen", {}) or {}
    first_seen = {}
    for l in ranked:
        key = f"{l.source}:{l.id}"
        ts = prev_first.get(key) or now.isoformat()
        first_seen[key] = ts
        l.first_seen = ts
        l.is_new = _within(ts, now, window)
        l.is_fresh = _within(ts, now, fresh)
    return first_seen


def check_once(cfg, state, dry_run=False):
    ranked = evaluate(cfg)
    first_seen = annotate_new(cfg, ranked, state)

    publish(cfg, build_rows(cfg, ranked))
    notify_on = set(cfg["alerts"].get("notify_on", ["new", "price_drop"]))

    # `alerted` records the last price we notified about per host, so the same
    # alert is never sent twice (across runs or restarts). A host only re-alerts
    # when it beats that recorded price (a genuine new low / price drop).
    if state is None:
        alerted = {}
        for l in ranked:
            key = f"{l.source}:{l.id}"
            if cfg.get("notify_existing_on_first_run") and alert_worthy(l, cfg):
                if "new" in notify_on:
                    pushover(cfg, f"New Firecracker host: {l.provider}",
                             format_match(l), dry_run, url=ui_url(cfg, l))
            alerted[key] = l.price_month
        save_state(cfg["state_file"],
                   {f"{l.source}:{l.id}": l.price_month for l in ranked},
                   first_seen, alerted)
        print(f"[init] primed state with {len(ranked)} matching hosts")
        return

    seen = state.get("seen", {}) or {}
    alerted = state.get("alerted")
    if alerted is None:
        # Migrate a pre-`alerted` state: treat everything already seen as
        # already notified so we don't spam on upgrade.
        alerted = dict(seen)

    new = drop = 0
    for l in ranked:
        key = f"{l.source}:{l.id}"
        if not alert_worthy(l, cfg):
            continue
        last = alerted.get(key)
        if last is None:
            if "new" in notify_on:
                pushover(cfg, f"New Firecracker host: {l.provider}",
                         format_match(l), dry_run, url=ui_url(cfg, l))
                new += 1
            alerted[key] = l.price_month
        elif l.price_month < last:
            if "price_drop" in notify_on:
                msg = (f"{format_match(l)}\n\nPrice drop: "
                       f"\u20ac{last:.2f} \u2192 \u20ac{l.price_month:.2f}")
                pushover(cfg, f"Price drop: {l.provider}", msg, dry_run,
                         url=ui_url(cfg, l))
                drop += 1
            alerted[key] = l.price_month

    save_state(cfg["state_file"],
               {f"{l.source}:{l.id}": l.price_month for l in ranked},
               first_seen, alerted)
    print(f"[check] {len(ranked)} matching hosts, {new} new, {drop} price drops")


def print_table(ranked, cfg=None, limit=None):
    rows = ranked[:limit] if limit else ranked
    cfg = cfg or {}
    ref = scoring.primary_reference(cfg)
    if ref:
        rct = f"{ref.get('cores', '?')}c/{ref.get('threads', '?')}t"
        extra = []
        if ref.get("ram_gb"):
            extra.append(f"{ref['ram_gb']} GB RAM")
        if ref.get("usable_disk_gb"):
            extra.append(f"{ref['usable_disk_gb']} GB disk")
        ex = ("  |  " + ", ".join(extra)) if extra else ""
        print(f"Reference: {ref.get('name', 'ref')} \u2014 {ref.get('cpu', '?')} ({rct}){ex}")
        print("Comparison vs reference  (1.00\u00d7 = identical to reference):")
        print("  CPU\u00d7  estimated CPU performance = cores \u00d7 per-core factor, "
              "\u00f7 reference CPU")
        print("  RAM\u00d7  RAM \u00f7 reference RAM")
        print("  DISK\u00d7 usable disk \u00f7 reference usable disk")
        print("  ALL\u00d7  weighted mean of CPU\u00d7, RAM\u00d7, DISK\u00d7")
        print("  gr    CPU grade from thread count only (no cost)")
        print("  *     same CPU model as reference (Firecracker snapshot-compatible)\n")

    ai = cfg.get("llm", {}).get("enabled")

    def fmt(v):
        return f"{v:.2f}" if v is not None else "-"

    def xr(v):
        return f"\u00d7{v:.2f}" if v is not None else "-"

    header = (f"{'#':>3}  {'prov':<16}{'id':<20}{'cpu':<24}{'cores':>5}{'thr':>4} "
              f"{'RAM':>4} {'disk':>5} {'cap':>7} {'net':<12} {'loc':<5}{'z2':>3} "
              f"{'CPU':>6}{'RAM':>6}{'DISK':>6}{'ALL':>6} "
              f"{'\u20ac/mo':>7}{'nodes':>6}{'\u20ac/nod':>7}")
    if ai:
        header += f"{'ai':>4}"
    print(header)
    print("-" * len(header))
    for i, l in enumerate(rows, 1):
        rel = xr(getattr(l, "vs_cpu", None))
        pn = f"{l.price_per_node:.2f}" if l.price_per_node is not None else "-"
        idx = "REF" if getattr(l, "is_reference", False) else str(i)
        mark = "^just-in" if getattr(l, "is_fresh", False) else (
            "^new" if getattr(l, "is_new", False) else "")
        prov = l.provider[:7] + mark
        cap = ("-" if not l.usable_disk_gb else
               (f"{l.usable_disk_gb/1000:.1f}T" if l.usable_disk_gb >= 1000
                else f"{l.usable_disk_gb}G"))
        net = (l.bandwidth or "")[:12]
        line = (f"{idx:>3}  {prov:<16}{l.id[:19]:<20}"
                f"{l.cpu_name[:23]:<24}{l.cores:>5}{l.threads:>4} "
                f"{l.ram_gb:>4} {l.disk_type[:5]:>5} {cap:>7} {net:<12} {l.location:<5}"
                f"{('\u2713' if l.zen2 else ''):>3} "
                f"{rel:>6}{xr(getattr(l, 'vs_ram', None)):>6}"
                f"{xr(getattr(l, 'vs_stor', None)):>6}"
                f"{xr(getattr(l, 'overall', None)):>6} "
                f"{l.price_month:>7.2f}{l.usable_nodes:>6}{pn:>7}")
        if ai:
            s = getattr(l, "ai_score", None)
            line += f"{(f'{s:.0f}' if s is not None else '-'):>4}"
        print(line)
    print(f"\n{len(rows)} hosts passing hard filters.")


def main():
    ap = argparse.ArgumentParser(description="Firecracker lab-host finder")
    ap.add_argument("--config", help="path to config JSON")
    ap.add_argument("--once", action="store_true", help="run a single check and exit")
    ap.add_argument("--list", action="store_true", help="print ranked table and exit")
    ap.add_argument("--limit", type=int, default=30, help="rows for --list")
    ap.add_argument("--dry-run", action="store_true", help="print alerts, do not push")
    ap.add_argument("--test-notify", action="store_true", help="send a test Pushover")
    ap.add_argument("--state", help="override the state file path (e.g. ./state.json)")
    ap.add_argument("--cache", help="override the LLM cache file path (e.g. ./llm_cache.json)")
    ap.add_argument("--port", type=int, help="override the UI port")
    args = ap.parse_args()

    cfg = load_config(args.config)
    if args.state:
        cfg["state_file"] = args.state
    if args.cache:
        cfg["llm"]["cache_file"] = args.cache
    if args.port:
        cfg["ui"]["port"] = args.port
    resolve_references(cfg)

    if args.test_notify:
        pushover(cfg, "server-finder test",
                 "Firecracker lab-host finder is wired up.", args.dry_run)
        return

    if args.list:
        ranked = evaluate(cfg)
        annotate_new(cfg, ranked, load_state(cfg["state_file"]))
        print_table(build_rows(cfg, ranked), cfg, args.limit)
        return

    if args.once:
        check_once(cfg, load_state(cfg["state_file"]), args.dry_run)
        return

    server = ui.start(cfg)
    if server:
        print(f"UI on {ui_url(cfg)}  (state: {cfg['state_file']})")
    print(f"Watching Firecracker hosts every {cfg['poll_interval_seconds']}s. "
          "Ctrl-C to stop.")
    while True:
        try:
            check_once(cfg, load_state(cfg["state_file"]), args.dry_run)
        except Exception as exc:  # noqa: BLE001 - keep the loop alive
            print(f"[error] {exc}", file=sys.stderr)
        time.sleep(cfg["poll_interval_seconds"])


if __name__ == "__main__":
    main()
