"""The addresses other devices reach this computer at: its VPN's, and its home network's.

The system is asked which of its addresses it would use towards a place: connecting a UDP socket looks that up in the
routing table and sends nothing, on every OS, without listing network adapters (virtual machines, docks and containers
bring their own, which no phone can reach)."""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable
from dataclasses import dataclass

VPN_NETWORK = ipaddress.ip_network("100.64.0.0/10")  # the addresses the VPN gives its devices (shared space, RFC 6598)
VPN_PROBE = "100.100.100.100"  # the VPN's own name server: routed to the VPN whenever it is connected
INTERNET_PROBE = "192.0.2.1"  # a documentation address (RFC 5737): routed like the rest of the internet


@dataclass(frozen=True)
class Address:
    kind: str  # "vpn": from anywhere, for devices on the same VPN; "network": on the same Wi-Fi or cable
    ip: str


def local_address_towards(probe: str) -> str | None:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect((probe, 9))
            return s.getsockname()[0]
        except OSError:  # no network
            return None


def addresses(towards: Callable[[str], str | None] = local_address_towards) -> list[Address]:
    network, vpn = towards(INTERNET_PROBE), towards(VPN_PROBE)
    out = []
    if vpn and vpn != network and ipaddress.ip_address(vpn) in VPN_NETWORK:
        out.append(Address("vpn", vpn))
    if network and not ipaddress.ip_address(network).is_loopback:
        out.append(Address("network", network))
    return out
