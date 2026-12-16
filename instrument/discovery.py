# instrument/discovery.py
"""
Recherche des oscilloscopes sur le réseau (serveurs VXI-11), sans dépendance :

    - une demande GETPORT au portmapper (UDP 111, programme VXI-11 0x0607AF) est envoyée
      en diffusion sur le sous-réseau de chaque carte du PC, et directement aux adresses
      déjà connues (liste d'appareils) ; les appareils qui répondent ont un serveur VXI-11 ;
    - leur identité (*IDN?) est lue ensuite par la liaison VISA habituelle (appelant).

Même mécanisme que la détection de Keysight Connection Expert. Le pare-feu du PC peut
bloquer les réponses (UDP entrant) : la diffusion ne trouve alors rien, l'adresse saisie
reste possible. Sous-réseaux supposés en /24 (masque 255.255.255.0) pour la diffusion.

Recherche GPIB : adresses listées par VISA (list_resources), identifiées de même.
"""
from __future__ import annotations

import ipaddress
import random
import select
import socket
import struct
import time

PORTMAPPER_PORT = 111
PORTMAPPER_PROGRAM, PORTMAPPER_VERSION, GETPORT = 100000, 2, 3
VXI11_CORE_PROGRAM, VXI11_CORE_VERSION = 0x0607AF, 1
IPPROTO_TCP = 6
CALL, REPLY, MSG_ACCEPTED, SUCCESS = 0, 1, 0, 0


def getport_request(xid: int) -> bytes:
    """Appel RPC (XDR) GETPORT(VXI-11 core, version 1, TCP), sans authentification."""
    return struct.pack(">10I4I", xid, CALL, 2, PORTMAPPER_PROGRAM, PORTMAPPER_VERSION,
                       GETPORT, 0, 0, 0, 0,
                       VXI11_CORE_PROGRAM, VXI11_CORE_VERSION, IPPROTO_TCP, 0)


def getport_reply(xid: int, port: int) -> bytes:
    """Réponse du portmapper (pour les tests)."""
    return struct.pack(">7I", xid, REPLY, MSG_ACCEPTED, 0, 0, SUCCESS, port)


def parse_reply(data: bytes, xid: int) -> int | None:
    """Port TCP du serveur VXI-11 annoncé, ou None (autre réponse, refus, pas de serveur)."""
    try:
        r_xid, msg_type, reply_stat, _flavor, length = struct.unpack_from(">5I", data, 0)
        offset = 20 + (length + 3) // 4 * 4
        accept_stat, port = struct.unpack_from(">2I", data, offset)
    except struct.error:
        return None
    if (r_xid, msg_type, reply_stat, accept_stat) != (xid, REPLY, MSG_ACCEPTED, SUCCESS):
        return None
    return port or None


def local_addresses() -> list[str]:
    """Adresses IPv4 des cartes du PC (boucle locale exceptée)."""
    found = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            found.add(info[4][0])
    except OSError:
        pass
    try:                                    # carte de la route par défaut
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            found.add(probe.getsockname()[0])
    except OSError:
        pass
    return sorted((a for a in found if not a.startswith("127.")), key=_ip_key)


def subnet_broadcast(address: str, prefix: int = 24) -> str:
    return str(ipaddress.ip_network(f"{address}/{prefix}", strict=False).broadcast_address)


def _ip_key(address: str):
    try:
        return (0, int(ipaddress.ip_address(address)))
    except ValueError:
        return (1, address)


def discover(hosts=(), timeout: float = 1.0, broadcast: bool = True, cancel=None,
             port: int = PORTMAPPER_PORT, interfaces=None) -> list[str]:
    """
    Adresses IP des serveurs VXI-11 qui répondent : diffusion sur le sous-réseau de chaque
    carte (interfaces : adresses locales, par défaut toutes) et appel direct à hosts.
    timeout : attente des réponses (s) ; cancel() vrai : arrêt anticipé.
    """
    xid = random.getrandbits(32)
    request = getport_request(xid)
    sockets = []
    try:
        if broadcast:
            for local in (local_addresses() if interfaces is None else interfaces):
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    sock.bind((local, 0))       # diffusion par cette carte-là
                except OSError:
                    continue
                sockets.append(sock)
                for target in (subnet_broadcast(local), "255.255.255.255"):
                    try:
                        sock.sendto(request, (target, port))
                    except OSError:
                        pass
        direct = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sockets.append(direct)
        for host in hosts:
            try:
                direct.sendto(request, (host, port))
            except OSError:                 # adresse invalide, réseau absent
                pass
        found = set()
        end = time.monotonic() + timeout
        while sockets and time.monotonic() < end:
            if cancel is not None and cancel():
                break
            ready, _, _ = select.select(sockets, [], [], min(0.05, end - time.monotonic()))
            for sock in ready:
                try:
                    data, (sender, _port) = sock.recvfrom(1024)
                except OSError:
                    continue
                if parse_reply(data, xid):
                    found.add(sender)
        return sorted(found, key=_ip_key)
    finally:
        for sock in sockets:
            sock.close()


def gpib_addresses() -> list[int]:
    """Adresses GPIB des appareils présents (VISA), liste vide sans VISA."""
    try:
        import pyvisa
        rm = pyvisa.ResourceManager()
    except Exception:
        return []
    try:
        resources = rm.list_resources("GPIB?*::INSTR")
    except Exception:
        resources = ()
    finally:
        try:
            rm.close()
        except Exception:
            pass
    addresses = []
    for resource in resources:
        parts = resource.split("::")
        if len(parts) >= 2 and parts[1].isdigit():
            addresses.append(int(parts[1]))
    return sorted(set(addresses))
