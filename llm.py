"""LLM-based ranking/review of Firecracker hosts.

Uses an OpenAI-compatible chat completions endpoint (default: OpenRouter).

Two modes:
  * apply()      - batch-rank filtered candidates (only when llm.auto is true)
  * review_one() - on-demand review of a single server vs the reference(s),
                   triggered from the web UI.

Set the key in config (`llm.api_key`) or via the OPENROUTER_API_KEY env var.
"""

import json
import os
import urllib.error
import urllib.request

DEFAULT_URL = "https://openrouter.ai/api/v1/chat/completions"
DEFAULT_MODEL = "openai/gpt-4o-mini"

CONTEXT = """\
Deployground runs learner labs as Firecracker microVMs. Each lab is 1-3 k3s
microVM nodes; each node ~2 GiB RAM and 2 vCPUs. Firecracker needs KVM (bare
metal always works). Key factors:
- Cost efficiency: monthly price per usable node (lower is better) dominates.
- RAM sets capacity; CPU headroom matters for concurrent boots (each boot pegs
  its 2 vCPUs for 40-60s). Prefer 8+ cores / 16+ threads.
- Firecracker snapshots only resume on the SAME CPU model as the host that
  created them, so CPU model and generation matter.
- Location: Western Europe (France/Germany/Finland/Netherlands) preferred.
- Storage must be SSD/NVMe; network 1 Gbit+ unmetered preferred.
Calibration: a solid modern host (e.g. Ryzen 7 3800X, 64 GB RAM, 2x960 GB NVMe,
~EUR 50-70/mo) is roughly 60/100 overall.
"""

RANK_PROMPT = CONTEXT + """
You will receive a reference host and a list of candidate servers as JSON.
Return ONLY a JSON object:
{"scores": [{"id": "<id>", "score": <0-100>, "reason": "<one short sentence>"}]}
Higher score = better overall value. Include every id exactly once.
"""

REVIEW_PROMPT = CONTEXT + """
Score the single server you receive as JSON on an ABSOLUTE 0-100 scale (not
relative to any other server), for running Firecracker labs.
Return ONLY a JSON object:
{"score": <0-100>, "cpu": <0-100>, "ram": <0-100>, "disk": <0-100>,
 "reason": "<2-3 sentence review>"}
score = overall suitability and value for running Firecracker labs (weighing
cost per node). cpu = CPU capability for concurrent microVM boots (reflect the
ACTUAL CPU model and generation, not just thread count). ram = memory
suitability. disk = storage suitability (capacity + SSD/NVMe). Each is an
independent absolute rating on the same 0-100 scale.
"""


def _key(cfg):
    return (cfg.get("llm", {}).get("api_key")
            or os.environ.get("OPENROUTER_API_KEY")
            or os.environ.get("LLM_API_KEY")
            or "")


def _sig(l):
    return f"{l.source}:{l.id}:{l.price_month}"


def _load_cache(path):
    if path and os.path.exists(path):
        try:
            with open(path) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}
    return {}


def _save_cache(path, cache):
    if not path:
        return
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(cache, f)
    os.replace(tmp, path)


def _candidate(l):
    return {
        "id": _sig(l),
        "source": l.source,
        "cpu": l.cpu_name,
        "cores": l.cores,
        "threads": l.threads,
        "zen2": l.zen2,
        "ram_gb": l.ram_gb,
        "disk_type": l.disk_type,
        "usable_disk_gb": l.usable_disk_gb,
        "location": l.location,
        "bandwidth": l.bandwidth,
        "price_month": l.price_month,
        "setup_fee": l.setup_fee,
        "usable_nodes": getattr(l, "usable_nodes", None),
        "price_per_node": getattr(l, "price_per_node", None),
        "vs_cpu": getattr(l, "vs_cpu", None),
        "vs_ram": getattr(l, "vs_ram", None),
        "vs_stor": getattr(l, "vs_stor", None),
    }


def _chat(cfg, system, user):
    llm = cfg["llm"]
    body = json.dumps({
        "model": llm.get("model", DEFAULT_MODEL),
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": 0,
        "response_format": {"type": "json_object"},
    }).encode()
    req = urllib.request.Request(
        llm.get("base_url", DEFAULT_URL),
        data=body,
        headers={
            "Authorization": f"Bearer {_key(cfg)}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(req, timeout=llm.get("timeout", 60)) as resp:
        data = json.load(resp)
    return json.loads(data["choices"][0]["message"]["content"])


def references(cfg):
    if cfg.get("references"):
        return cfg["references"]
    if cfg.get("reference"):
        return [cfg["reference"]]
    return []


def _absolute_fields(l):
    return {
        "cpu": l.cpu_name,
        "cores": l.cores,
        "threads": l.threads,
        "zen2": l.zen2,
        "ram_gb": l.ram_gb,
        "disk_type": l.disk_type,
        "usable_disk_gb": l.usable_disk_gb,
        "location": l.location,
        "bandwidth": l.bandwidth,
        "price_month": l.price_month,
        "setup_fee": l.setup_fee,
        "usable_nodes": getattr(l, "usable_nodes", None),
        "price_per_node": getattr(l, "price_per_node", None),
    }


def review_one(listing, cfg):
    """On-demand ABSOLUTE review of a single server (candidate or reference)."""
    if not _key(cfg):
        return {"error": "no API key configured"}
    try:
        parsed = _chat(cfg, REVIEW_PROMPT, json.dumps(_absolute_fields(listing)))
    except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
        return {"error": f"{exc}"}
    return {
        "score": parsed.get("score"),
        "cpu": parsed.get("cpu"),
        "ram": parsed.get("ram"),
        "disk": parsed.get("disk"),
        "reason": str(parsed.get("reason", ""))[:1000],
    }


def apply(listings, cfg):
    """Batch-rank candidates. Only used when llm.auto is enabled."""
    llm = cfg.get("llm", {})
    if not llm.get("enabled") or not listings:
        return listings
    if not _key(cfg):
        print("[llm] no API key set; falling back to script ranking", flush=True)
        return listings

    cache = _load_cache(llm.get("cache_file"))
    subset = listings[:llm.get("max_listings", 40)]

    todo = [l for l in subset if _sig(l) not in cache]
    if todo:
        try:
            parsed = _chat(cfg, RANK_PROMPT,
                           json.dumps({"reference": (references(cfg) or [{}])[0],
                                       "candidates": [_candidate(l) for l in todo]}))
            fresh = {}
            for row in parsed.get("scores", []):
                try:
                    fresh[str(row["id"])] = {"score": float(row["score"]),
                                             "reason": str(row.get("reason", ""))[:200]}
                except (KeyError, TypeError, ValueError):
                    continue
        except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
            print(f"[llm] scoring failed ({exc}); using script ranking", flush=True)
        else:
            cache.update(fresh)
            try:
                _save_cache(llm.get("cache_file"), cache)
            except OSError as exc:
                print(f"[llm] could not write cache ({exc}); scores used but not cached",
                      flush=True)

    for l in listings:
        entry = cache.get(_sig(l))
        l.ai_score = entry["score"] if entry else None
        l.ai_reason = entry["reason"] if entry else ""

    scored = [l for l in listings if getattr(l, "ai_score", None) is not None]
    unscored = [l for l in listings if getattr(l, "ai_score", None) is None]
    scored.sort(key=lambda l: l.ai_score, reverse=True)
    return scored + unscored
