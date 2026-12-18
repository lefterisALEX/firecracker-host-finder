"""Sizing, ranking and enrichment for Firecracker lab hosts.

Sizing facts (from the brief):
  * each microVM node = 2 GiB RAM, 2 vCPUs; most labs 1 node, some up to 3
  * usable_nodes = floor((RAM_GB - 8) / 2)   (8 GB host/conductor reserve)
  * CPU is overcommitted; >4 nodes per hardware thread is CPU-limited

Comparison vs the reference host (dg-srv1-2 by default) is per-dimension:
  vs-cpu  = (cores * per-core perf) / reference          [est. CPU performance]
  vs-ram  = RAM / reference RAM
  vs-stor = usable disk / reference usable disk
  overall = weighted geometric mean of the three

Ranking (script): primary = monthly price per usable node (lower better), with a
Zen2 preference bonus. When an LLM scorer is enabled it overrides the ordering.
"""

import math

HOST_RESERVE_GB = 8
RAM_PER_NODE_GB = 2
NODES_PER_THREAD_LIMIT = 4
ZEN2_SCORE_FACTOR = 0.85
NON_PREFERRED_LOCATION_FACTOR = 1.10


def usable_nodes(ram_gb):
    return max(0, (ram_gb - HOST_RESERVE_GB) // RAM_PER_NODE_GB)


def _norm(s):
    return " ".join((s or "").lower().split())


def _ratio(value, base):
    if not base:
        return None
    return round(value / base, 2)


def primary_reference(cfg):
    if cfg.get("references"):
        return cfg["references"][0]
    return cfg.get("reference") or {}


def enrich(listing, cfg):
    f = cfg["filters"]
    alerts = cfg.get("alerts", {})
    ref = primary_reference(cfg)

    nodes = usable_nodes(listing.ram_gb)
    listing.usable_nodes = nodes
    listing.price_per_node = round(listing.price_month / nodes, 2) if nodes else None
    listing.tier = 1 if listing.ram_gb >= f.get("preferred_ram_gb", 64) else 2
    listing.cpu_limited = nodes > listing.threads * NODES_PER_THREAD_LIMIT

    # Per-dimension comparison against the reference host.
    listing.cpu_score = round(listing.cores * listing.perf, 1)
    ref_cpu_score = (ref.get("cores") or 0) * (ref.get("perf") or 0)
    listing.vs_cpu = _ratio(listing.cpu_score, ref_cpu_score)
    listing.vs_ram = _ratio(listing.ram_gb, ref.get("ram_gb") or 0)
    listing.vs_stor = _ratio(listing.usable_disk_gb, ref.get("usable_disk_gb") or 0)

    weights = cfg.get("weights", {})
    num = den = 0.0
    for val, wt in ((listing.vs_cpu, weights.get("cpu", 1.0)),
                    (listing.vs_ram, weights.get("ram", 1.0)),
                    (listing.vs_stor, weights.get("storage", 1.0))):
        if val and val > 0 and wt and wt > 0:
            num += wt * math.log(val)
            den += wt
    listing.overall = round(math.exp(num / den), 2) if den else None

    ref_cpu = _norm(ref.get("cpu"))
    name = _norm(listing.cpu_name)
    listing.ref_cpu_match = bool(ref_cpu) and (ref_cpu in name or name in ref_cpu)

    score = listing.price_per_node if listing.price_per_node is not None else 1e9
    if alerts.get("prefer_zen2", True) and listing.zen2:
        score *= ZEN2_SCORE_FACTOR
    locations = f.get("locations") or []
    if locations and listing.location not in locations:
        score *= NON_PREFERRED_LOCATION_FACTOR
    listing.rank_score = round(score, 3)

    return listing


def sort_key(listing):
    return (listing.rank_score, listing.price_per_node or 1e9)


def rank(listings, cfg):
    return sorted((enrich(l, cfg) for l in listings), key=sort_key)
