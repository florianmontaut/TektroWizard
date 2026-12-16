import socket
import struct
import threading

from instrument import discovery
from model.devices import Device, DeviceList, parse_idn


def test_identite_lue():
    identity = parse_idn("TEKTRONIX,DPO7054C,C300772,CF:91.1CT FV:10.5.3 Build 1\n")
    assert (identity.maker, identity.model, identity.serial) == \
        ("TEKTRONIX", "DPO7054C", "C300772")
    assert identity.firmware == "CF:91.1CT FV:10.5.3 Build 1"
    assert identity.label == "DPO7054C C300772"
    assert parse_idn("").label == ""


def test_liste_d_appareils():
    devices = DeviceList([Device("DPO", "LAN (VXI-11)", host="192.168.1.16",
                                 model="DPO7054C", serial="C300772")])
    devices.put(Device("TDS n°2", "GPIB", address=1, serial="B010101"))
    assert devices.names() == ["DPO", "TDS n°2"]
    assert devices.find_serial("C300772").name == "DPO"
    assert devices.find_serial("") is None and devices.find_serial("SIMULATION") is None
    assert devices.unique_name("DPO") == "DPO (2)"
    devices.put(Device("DPO", "GPIB", address=22))           # même nom : remplacé
    assert len(devices) == 2 and devices.get("DPO").where == "GPIB 22"
    again = DeviceList.from_list(devices.to_list() + [{"nom": "abîmé"}])
    assert again.names() == ["DPO", "TDS n°2"]
    assert devices.remove("DPO") and devices.names() == ["TDS n°2"]


def test_trame_getport():
    request = discovery.getport_request(0x1234)
    assert len(request) == 56
    fields = struct.unpack(">14I", request)
    assert fields[:6] == (0x1234, 0, 2, 100000, 2, 3)
    assert fields[10:] == (0x0607AF, 1, 6, 0)
    assert discovery.parse_reply(discovery.getport_reply(0x1234, 1024), 0x1234) == 1024
    assert discovery.parse_reply(discovery.getport_reply(0x1234, 0), 0x1234) is None
    assert discovery.parse_reply(discovery.getport_reply(0x9999, 1024), 0x1234) is None
    assert discovery.parse_reply(b"court", 0x1234) is None
    assert discovery.subnet_broadcast("192.168.1.5") == "192.168.1.255"


def fake_portmapper(answer=True):
    """Portmapper local (UDP) qui annonce un serveur VXI-11 ; renvoie (port, arrêt)."""
    server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    server.bind(("127.0.0.1", 0))
    server.settimeout(0.05)
    stop = threading.Event()

    def serve():
        while not stop.is_set():
            try:
                data, sender = server.recvfrom(1024)
            except OSError:
                continue
            xid, = struct.unpack_from(">I", data)
            if answer:
                server.sendto(discovery.getport_reply(xid, 4321), sender)
        server.close()

    threading.Thread(target=serve, daemon=True).start()
    return server.getsockname()[1], stop


def test_recherche_par_adresse_connue():
    port, stop = fake_portmapper()
    try:
        found = discovery.discover(hosts=["127.0.0.1"], broadcast=False, port=port,
                                   timeout=0.5)
    finally:
        stop.set()
    assert found == ["127.0.0.1"]


def test_recherche_sans_reponse():
    port, stop = fake_portmapper(answer=False)
    try:
        assert discovery.discover(hosts=["127.0.0.1"], broadcast=False, port=port,
                                  timeout=0.2) == []
    finally:
        stop.set()


def test_recherche_diffusion_sans_erreur():
    # pas de réseau d'instruments ici : la diffusion doit seulement aboutir sans erreur
    assert isinstance(discovery.discover(timeout=0.1, port=9), list)
    assert all(not a.startswith("127.") for a in discovery.local_addresses())
