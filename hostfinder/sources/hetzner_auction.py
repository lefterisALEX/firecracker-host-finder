"""Hetzner Server Auction source (bare metal)."""

import json
import urllib.request

from .. import cpu as cpu_mod
from .base import Listing

DATA_URL = "https://www.hetzner.com/_resources/app/data/app/live_data_sb.json"
SB_URL = "https://www.hetzner.com/sb/"


def fetch(timeout=30):
    req = urllib.request.Request(
        DATA_URL, headers={"User-Agent": "server-finder/1.0 (firecracker lab finder)"}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp).get("server", [])


def _disk_type(storage):
    details = storage.get("Details", {}) or {}
    if details.get("nvme"):
        return "nvme"
    if details.get("sata"):
        return "sata"
    if details.get("hdd"):
        return "hdd"
    return "unknown"


def _bandwidth(details):
    bw = details.get("Bandwidth")
    return f"{bw/1000:g} Gbit" if bw else ""


def normalize(raw):
    hw = raw.get("Hardware", {})
    cpu_name = hw.get("CPU", {}).get("Name", "")
    c = cpu_mod.classify(cpu_name)

    storage = hw.get("Storage", {}) or {}
    ram = hw.get("RAM", {}) or {}
    details = raw.get("Details", {}) or {}
    dc = details.get("Datacenter", {}) or {}
    dc_name = dc.get("Name", "")
    location = dc_name.split("-")[0] if dc_name else ""

    prices = raw.get("Prices", {}) or {}
    price = (prices.get("monthly") or {}).get("EUR", 0.0)
    setup = (prices.get("setup") or {}).get("EUR", 0.0)

    return Listing(
        source="hetzner_auction",
        id=str(raw.get("Id")),
        provider="Hetzner",
        cpu_name=cpu_name,
        url=SB_URL,
        cores=c["cores"],
        threads=c["threads"],
        perf=c["perf"],
        arch=c["arch"],
        zen2=c["zen2"],
        cpu_accepted=c["accepted"],
        cpu_reason=c["reason"],
        ram_gb=int(ram.get("Size", 0) or 0),
        ecc=bool(ram.get("ecc", False)),
        disk_type=_disk_type(storage),
        usable_disk_gb=int(storage.get("RealSize", 0) or 0),
        disks=storage.get("Disks", []) or [],
        location=location,
        price_month=float(price or 0.0),
        setup_fee=float(setup or 0.0),
        currency="EUR",
        bandwidth=_bandwidth(details),
        ipv4=True,
        bare_metal=True,
    )


def listings(timeout=30):
    return [normalize(s) for s in fetch(timeout=timeout)]
