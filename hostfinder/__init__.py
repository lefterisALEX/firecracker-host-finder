"""firecracker-host-finder: find cheap bare-metal hosts for Firecracker labs.

Polls the Hetzner Server Auction and OVH Eco, filters for Firecracker-capable
bare metal, ranks by price per usable microVM node, and alerts on new deals.
"""

__version__ = "0.1.0"
