# model/devices.py
"""
Liste des oscilloscopes connus (sans Qt) : un nom, une liaison et son adresse, et
l'identité lue à l'appareil (modèle, numéro de série) qui permet de le reconnaître quelle
que soit son adresse. Enregistrée dans les réglages de l'application (« devices »).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, fields


@dataclass
class Identity:
    maker: str = ""
    model: str = ""
    serial: str = ""
    firmware: str = ""

    @property
    def label(self) -> str:
        return " ".join(part for part in (self.model, self.serial) if part)


def parse_idn(idn: str) -> Identity:
    """Réponse à *IDN? : « TEKTRONIX,DPO7054C,C300772,CF:91.1CT FV:10.5.3 Build 1 »."""
    parts = [part.strip() for part in (idn or "").strip().split(",")]
    parts += [""] * (4 - len(parts))
    return Identity(parts[0], parts[1], parts[2], ",".join(parts[3:]).strip(","))


@dataclass
class Device:
    name: str
    link: str
    address: int = 22           # GPIB
    host: str = ""              # LAN : adresse IP (ou ressource VISA complète)
    model: str = ""
    serial: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Device":
        known = {f.name for f in fields(cls)}
        device = cls(**{k: v for k, v in data.items() if k in known})
        device.address = int(device.address)
        return device

    @property
    def where(self) -> str:
        """Adresse lisible : « LAN 192.168.1.16 », « GPIB 22 »."""
        if self.host and self.link.upper().startswith("LAN"):
            return f"LAN {self.host}"
        if self.link.upper().startswith("GPIB"):
            return f"GPIB {self.address}"
        return self.link


class DeviceList:
    """Appareils rangés par nom (unique), dans l'ordre d'ajout."""

    def __init__(self, devices=()):
        self.devices: list[Device] = []
        for device in devices:
            self.put(device)

    @classmethod
    def from_list(cls, data) -> "DeviceList":
        devices = []
        for item in data or ():
            try:
                devices.append(Device.from_dict(item))
            except (TypeError, ValueError):
                continue                    # entrée abîmée : ignorée
        return cls(devices)

    def to_list(self) -> list[dict]:
        return [device.to_dict() for device in self.devices]

    def __len__(self) -> int:
        return len(self.devices)

    def __iter__(self):
        return iter(self.devices)

    def names(self) -> list[str]:
        return [device.name for device in self.devices]

    def get(self, name: str) -> Device | None:
        return next((d for d in self.devices if d.name == name), None)

    def find_serial(self, serial: str) -> Device | None:
        """Appareil de ce numéro de série (simulation exceptée : tous les mêmes)."""
        if not serial or serial.upper() == "SIMULATION":
            return None
        return next((d for d in self.devices if d.serial == serial), None)

    def put(self, device: Device) -> None:
        """Ajoute, ou remplace l'appareil de même nom (à sa place)."""
        for index, existing in enumerate(self.devices):
            if existing.name == device.name:
                self.devices[index] = device
                return
        self.devices.append(device)

    def remove(self, name: str) -> bool:
        before = len(self.devices)
        self.devices = [d for d in self.devices if d.name != name]
        return len(self.devices) < before

    def unique_name(self, base: str) -> str:
        """base, ou « base (2) »... s'il est déjà pris."""
        base = base.strip() or "Oscilloscope"
        name, number = base, 2
        while self.get(name) is not None:
            name, number = f"{base} ({number})", number + 1
        return name
