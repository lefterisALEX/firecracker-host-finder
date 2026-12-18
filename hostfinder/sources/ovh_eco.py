"""OVH Eco source (bare metal).

Covers the OVH Eco line, which now includes the former Kimsufi and SoYouStart
brands (both redirect to eco.ovhcloud.com). Data comes from OVH's public
catalog API, so no scraping/headless browser is needed.

Prices are per month at the *default* configuration plus the chosen RAM option;
the preferred RAM tier (default 64 GB) is applied so listings are comparable.
"""

import json
import re
import urllib.request

from .. import cpu as cpu_mod
from .base import Listing

CATALOG_URL = "https://api.ovh.com/1.0/order/catalog/public/eco?ovhSubsidiary={sub}"
ECOSITE = {"FR": "https://eco.ovhcloud.com/fr/",
           "IE": "https://eco.ovhcloud.com/en-ie/"}

_REGION_SUFFIX = (("-mum", "IN"), ("-sgp", "SG"), ("-syd", "AU"))


def fetch(subsidiary="FR", timeout=60):
    req = urllib.request.Request(
        CATALOG_URL.format(sub=subsidiary),
        headers={"User-Agent": "server-finder/1.0 (firecracker lab finder)"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


def _monthly(plan):
    fallback = None
    for pr in plan.get("pricings", []):
        caps = pr.get("capacities") or []
        if pr.get("interval") == 1 and pr.get("intervalUnit") == "month" and "renew" in caps:
            price = pr["price"] / 1e8
            if pr.get("mode") == "default":
                return price
            if fallback is None:
                fallback = price
    return fallback


def _setup(plan):
    for pr in plan.get("pricings", []):
        caps = pr.get("capacities") or []
        if pr.get("interval") == 0 and "installation" in caps and pr.get("mode") == "default":
            return pr["price"] / 1e8
    return 0.0


def _cpu_from_invoice(invoice):
    if "|" in invoice:
        return invoice.split("|")[-1].strip()
    return invoice.strip()


def _mem_gb(name):
    m = re.search(r"(\d+)\s*GB", name)
    return int(m.group(1)) if m else 0


def _region(plan_code):
    for suffix, region in _REGION_SUFFIX:
        if plan_code.endswith(suffix):
            return region
    return "FR"


def _storage(invoice):
    low = invoice.lower()
    m = re.search(r"(\d+)\s*x.*?(\d+)\s*gb", low)
    if not m:
        return "unknown", 0, []
    count, size = int(m.group(1)), int(m.group(2))
    if "nvme" in low:
        dtype = "nvme"
    elif "ssd" in low or "sata" in low:
        dtype = "sata"
    elif "hdd" in low or "sas" in low:
        dtype = "hdd"
    else:
        dtype = "unknown"
    label = {"nvme": "NVMe", "sata": "SSD", "hdd": "HDD"}.get(dtype, "disk")
    return dtype, count * size, [f"{count}\u00d7{size} GB {label}"]


def _bandwidth(invoice):
    m = re.search(r"(\d+(?:\.\d+)?)\s*Gbps", invoice, re.I)
    if m:
        return f"{m.group(1)} Gbit"
    m = re.search(r"(\d+(?:\.\d+)?)\s*Mbps", invoice, re.I)
    if m:
        return f"{m.group(1)} Mbps"
    return invoice.strip()


def normalize(plan, addons, config_ram_gb):
    fams = {f["name"]: f for f in plan.get("addonFamilies", [])}
    base = _monthly(plan)
    if base is None:
        return None

    mem_fam = fams.get("memory")
    if not mem_fam:
        return None

    options = sorted(
        (_mem_gb(addons[c]["invoiceName"]), c)
        for c in mem_fam.get("addons", []) if c in addons
    )
    options = [(g, c) for g, c in options if g > 0]

    chosen = next(((g, c) for g, c in options if g >= config_ram_gb), None)
    if chosen is None:
        chosen = options[-1] if options else (_mem_gb(addons.get(mem_fam.get("default"), {}).get("invoiceName", "")), mem_fam.get("default"))

    ram_gb, mem_code = chosen
    mem_addon = addons.get(mem_code, {})
    mem_price = _monthly(mem_addon) or 0.0
    ecc = "ecc" in mem_addon.get("invoiceName", "").lower()

    sto_fam = fams.get("storage") or {}
    sto_addon = addons.get(sto_fam.get("default"), {})
    disk_type, usable, disks = _storage(sto_addon.get("invoiceName", ""))

    bw_fam = fams.get("bandwidth") or {}
    bw_addon = addons.get(bw_fam.get("default"), {})
    bandwidth = _bandwidth(bw_addon.get("invoiceName", ""))

    cpu_name = _cpu_from_invoice(plan.get("invoiceName", ""))
    c = cpu_mod.classify(cpu_name)

    return Listing(
        source="ovh_eco",
        id=plan["planCode"],
        provider="OVH",
        cpu_name=cpu_name,
        url=ECOSITE.get("FR", ECOSITE["FR"]),
        cores=c["cores"],
        threads=c["threads"],
        perf=c["perf"],
        arch=c["arch"],
        zen2=c["zen2"],
        cpu_accepted=c["accepted"],
        cpu_reason=c["reason"],
        ram_gb=ram_gb,
        ecc=ecc,
        disk_type=disk_type,
        usable_disk_gb=usable,
        disks=disks,
        location=_region(plan["planCode"]),
        price_month=round(base + mem_price, 2),
        setup_fee=round(_setup(plan), 2),
        currency="EUR",
        bandwidth=bandwidth,
        ipv4=True,
        bare_metal=True,
    )


def listings(subsidiary="FR", config_ram_gb=64, timeout=60):
    cat = fetch(subsidiary, timeout=timeout)
    addons = {a["planCode"]: a for a in cat.get("addons", [])}
    out = []
    for plan in cat.get("plans", []):
        listing = normalize(plan, addons, config_ram_gb)
        if listing is not None:
            out.append(listing)
    return out
