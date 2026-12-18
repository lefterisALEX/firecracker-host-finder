"""Normalized listing model shared by all sources."""

from dataclasses import dataclass, field, asdict


@dataclass
class Listing:
    source: str
    id: str
    provider: str
    cpu_name: str
    url: str
    cores: int = 0
    threads: int = 0
    perf: float = 0.0
    arch: str = "x86_64"
    zen2: bool = False
    cpu_accepted: bool = True
    cpu_reason: str = ""
    ram_gb: int = 0
    ecc: bool = False
    disk_type: str = "unknown"        # nvme | sata | hdd | none | unknown
    usable_disk_gb: int = 0
    disks: list = field(default_factory=list)
    location: str = ""
    price_month: float = 0.0
    setup_fee: float = 0.0
    currency: str = "EUR"
    bandwidth: str = ""
    ipv4: bool = True
    bare_metal: bool = True
    is_reference: bool = False

    def to_dict(self):
        return asdict(self)
