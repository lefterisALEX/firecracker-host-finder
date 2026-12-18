"""Hard filters from the Firecracker lab-host brief.

Reject a listing if any rule fails. Location is a *ranking* preference, not a
hard filter, so it is handled in scoring.py.
"""


def hard_filters(listing, f):
    if not listing.bare_metal:
        return False, "not bare metal"
    if listing.arch != "x86_64":
        return False, "not x86_64 (ARM)"
    if not listing.cpu_accepted:
        return False, listing.cpu_reason or "CPU not virtualization-capable"
    if listing.ram_gb < f["min_ram_gb"]:
        return False, f"RAM {listing.ram_gb} GB < {f['min_ram_gb']} GB"
    if f.get("reject_hdd_only", True) and listing.disk_type == "hdd":
        return False, "HDD-only storage"
    if listing.usable_disk_gb < f["min_usable_disk_gb"]:
        return False, (f"usable disk {listing.usable_disk_gb} GB "
                       f"< {f['min_usable_disk_gb']} GB")
    return True, ""


def apply(listings, f):
    kept = []
    for l in listings:
        ok, _ = hard_filters(l, f)
        if ok:
            kept.append(l)
    return kept
