"""CPU classification for Firecracker host suitability.

Maps a free-text CPU name (from Hetzner auction or OVH catalog) to specs and a
verdict: accepted (has usable hardware virtualization, x86_64, modern enough)
or rejected (with a reason).
"""

import json
import os
import re

_TABLE = None


def _table():
    global _TABLE
    if _TABLE is None:
        path = os.path.join(os.path.dirname(__file__), "cpu_table.json")
        with open(path) as f:
            _TABLE = json.load(f)
    return _TABLE


def _perf(family, generation):
    t = _table()
    return t.get("perf", {}).get(f"{family}:{generation}", t.get("perf_default", 0.85))


def _result(name, accepted, reason, cores=0, threads=0, family="unknown",
            generation=None, zen2=False, arch="x86_64", perf=0.0):
    return {
        "name": name,
        "accepted": accepted,
        "reason": reason,
        "cores": cores,
        "threads": threads,
        "family": family,
        "generation": generation,
        "zen2": zen2,
        "arch": arch,
        "perf": perf,
    }


def _reject(name, reason, arch="x86_64"):
    return _result(name, False, reason, arch=arch)


def _accept(name, cores, threads, family, generation=None, zen2=False):
    return _result(name, True, "", cores=cores, threads=threads,
                   family=family, generation=generation, zen2=zen2,
                   perf=_perf(family, generation))


def _multiplier(name):
    m = re.match(r"\s*(\d+)\s*x\s+", name, re.I)
    if m:
        return int(m.group(1))
    if re.match(r"\s*dual\b", name, re.I):
        return 2
    if re.match(r"\s*quad\b", name, re.I):
        return 4
    return 1


def classify(name):
    mult = _multiplier(name)
    res = _classify_one(name)
    if res["accepted"] and mult > 1:
        res["cores"] *= mult
        res["threads"] *= mult
    return res


def _classify_one(name):
    t = _table()
    if not name or not name.strip():
        return _reject(name or "", "no CPU name")

    low = name.lower()

    for rule in t["reject"]:
        if rule["re"] in low:
            arch = "arm" if any(a in low for a in
                                ("ampere", "altra", "graviton", "aarch64", "arm ")) else "x86_64"
            return _reject(name, rule["reason"], arch=arch)

    for m in t["models"]:
        if re.search(m["re"], low):
            zen = m.get("zen", 0)
            gen = m.get("gen")
            if gen is None and zen:
                gen = f"zen{zen}"
            return _accept(name, m["cores"], m["threads"], m["family"],
                           generation=gen, zen2=(zen == 2))

    return _heuristic(name, low)


def _heuristic(name, low):
    defaults = _table()["family_defaults"]

    # AMD Ryzen <tier> <model>
    m = re.search(r"ryzen\s+(?:threadripper\s+)?\d\s+(\d{3,4})", low)
    if m:
        model = int(m.group(1))
        series = model // 1000
        if series < 3:
            return _reject(name, "AMD Ryzen Zen/Zen+ (pre-Zen2)")
        zen = {3: 2, 4: 2, 5: 3, 7: 4, 9: 5}.get(series, 4)
        d = defaults["ryzen"]
        return _accept(name, d["cores"], d["threads"], "ryzen",
                       generation=f"zen{zen}", zen2=(zen == 2))

    # AMD EPYC <model>
    m = re.search(r"epyc\s+(\d{3,4})", low)
    if m:
        model = int(m.group(1))
        if 7000 <= model < 8000:
            last2 = model % 100
            if last2 in (1, 51, 71):
                return _reject(name, "AMD EPYC Naples (Zen1)")
            zen = 2 if last2 in (2, 32, 42, 52, 62, 72, 82) else \
                3 if last2 in (3, 13, 33, 43, 53, 63, 73) else 4
        else:
            zen = 4
        d = defaults["epyc"]
        return _accept(name, d["cores"], d["threads"], "epyc",
                       generation=f"zen{zen}", zen2=(zen == 2))

    # Intel Xeon E5 / E7 -> not in the accepted list
    if re.search(r"xeon\s+e[57]-", low):
        return _reject(name, "Intel Xeon E5/E7 (older than accepted Xeon lines)")

    # Intel Xeon E3-12xx vN
    m = re.search(r"e3-12\d{2}\s*v(\d)", low)
    if m:
        if int(m.group(1)) < 5:
            return _reject(name, "Intel Xeon E3 v1-v4 (pre-Skylake)")
        d = defaults["xeon-e3"]
        return _accept(name, d["cores"], d["threads"], "xeon-e3", generation=5)

    # Intel Xeon E-2xxx (Coffee Lake / Rocket Lake)
    if re.search(r"xeon\s+e-\d{4}", low):
        d = defaults["xeon-e"]
        return _accept(name, d["cores"], d["threads"], "xeon-e")

    # Intel Xeon Scalable (Silver/Gold/Platinum/Bronze)
    if re.search(r"xeon\s+(silver|gold|platinum|bronze)", low):
        d = defaults["xeon-scalable"]
        return _accept(name, d["cores"], d["threads"], "xeon-scalable")

    # Intel Xeon W-2xxx / W-3xxx
    if re.search(r"xeon\s+w-[23]\d{3}", low):
        d = defaults["xeon-w"]
        return _accept(name, d["cores"], d["threads"], "xeon-w")

    # Intel Core i3/i5/i7/i9 -NNNN(N)
    m = re.search(r"i([3579])-(\d{4,5})", low)
    if m:
        tier = int(m.group(1))
        model = m.group(2)
        digits = re.sub(r"\D", "", model)
        if len(digits) < 4:
            return _reject(name, "unrecognized Intel Core model")
        gen = int(digits[:-3])
        if gen < 6:
            return _reject(name, f"Intel Core {gen}th gen (pre-Skylake)")
        cores = {3: 4, 5: 6, 7: 8, 9: 8}[tier]
        threads = cores * 2 if tier != 5 or gen >= 10 else cores
        return _accept(name, cores, threads, "intel-core", generation=gen)

    return _reject(name, "unrecognized CPU model")


if __name__ == "__main__":
    import sys
    for arg in sys.argv[1:]:
        print(arg, "->", classify(arg))
