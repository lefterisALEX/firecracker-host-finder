"""Pushover delivery and match formatting."""

import urllib.parse
import urllib.request

PUSHOVER_URL = "https://api.pushover.net/1/messages.json"


_DISK_LABEL = {"nvme": "NVMe", "sata": "SSD", "hdd": "HDD"}


def format_match(l, url=None, note=None):
    """Short, phone-friendly alert body: one field per line."""
    lines = [
        f"model: {l.cpu_name}",
        f"cores: {l.cores}",
        f"RAM: {l.ram_gb}GB" + (" ECC" if l.ecc else ""),
        f"Cost: \u20ac{l.price_month:g}/mo",
        f"DISK: {l.usable_disk_gb}GB {_DISK_LABEL.get(l.disk_type, (l.disk_type or '').upper())}".rstrip(),
    ]
    ai_score = getattr(l, "ai_score", None)
    if ai_score is not None:
        lines.append(f"AI Score: {ai_score:.0f}")
    if note:
        lines.append(note)
    if url:
        lines.append(url)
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
