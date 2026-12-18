"""Pushover delivery and match formatting."""

import urllib.parse
import urllib.request

PUSHOVER_URL = "https://api.pushover.net/1/messages.json"


def format_match(l):
    zen = " \u2705 Zen2" if l.zen2 else ""
    cpu = f"{l.cpu_name} ({l.cores}c/{l.threads}t){zen}"
    ram = f"{l.ram_gb} GB" + (" ECC" if l.ecc else "")
    disks = ", ".join(l.disks) if l.disks else "?"
    setup = f" + \u20ac{l.setup_fee:g} setup" if l.setup_fee else ""
    pn = f"\u20ac{l.price_per_node:.2f}/node" if l.price_per_node is not None else "n/a"

    flags = []
    if getattr(l, "tier", 1) == 2:
        flags.append("tier2 <64GB")
    if getattr(l, "cpu_limited", False):
        flags.append("CPU-limited")

    lines = [
        f"{l.provider} {l.id} \u2014 {l.location}",
        f"CPU: {cpu}",
        f"RAM: {ram} \u00b7 Disks: {disks}",
        f"\u20ac{l.price_month:.2f}/mo{setup} \u00b7 nodes: {l.usable_nodes} \u00b7 {pn}",
    ]
    vs = []
    if getattr(l, "vs_cpu", None) is not None:
        tag = "*" if getattr(l, "ref_cpu_match", False) else ""
        vs.append(f"CPU\u00d7 {l.vs_cpu:.2f}{tag}")
    if getattr(l, "vs_ram", None) is not None:
        vs.append(f"RAM\u00d7 {l.vs_ram:.2f}")
    if getattr(l, "vs_stor", None) is not None:
        vs.append(f"DISK\u00d7 {l.vs_stor:.2f}")
    if getattr(l, "overall", None) is not None:
        vs.append(f"ALL\u00d7 {l.overall:.2f}")
    if vs:
        lines.insert(1, "vs ref: " + " \u00b7 ".join(vs))

    if l.bandwidth:
        lines.append(f"Net: {l.bandwidth}")
    if flags:
        lines.append(" \u00b7 ".join(flags))
    ai_score = getattr(l, "ai_score", None)
    if ai_score is not None:
        ai_reason = getattr(l, "ai_reason", "")
        lines.append(f"AI {ai_score:.0f}/100" + (f": {ai_reason}" if ai_reason else ""))
    lines.append(l.url)
    return "\n".join(lines)


def pushover(cfg, title, message, dry_run=False, url=None):
    p = cfg["pushover"]
    if dry_run or not p.get("token") or not p.get("user"):
        extra = f"\n{url}" if url else ""
        print(f"[notify] {title}\n{message}{extra}\n")
        return
    fields = {
        "token": p["token"],
        "user": p["user"],
        "title": title,
        "message": message,
        "priority": p.get("priority", 0),
    }
    if url:
        fields["url"] = url
        fields["url_title"] = "Open in UI"
    if p.get("device"):
        fields["device"] = p["device"]
    if p.get("sound"):
        fields["sound"] = p["sound"]
    body = urllib.parse.urlencode(fields).encode()
    req = urllib.request.Request(PUSHOVER_URL, data=body)
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()
