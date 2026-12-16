# model/capture_session.py
"""
Enregistrement des captures d'une séance de surveillance (sans Qt).

    <dossier des captures>/2026-12-15_143012/
        0001_14h30m17.482s.png
        0002_14h31m02.118s.png
        index.json          appareil (identité, nom dans la liste), réglages, liste des
                            images (réécrit à chaque image)

Chaque image est écrite dès son arrivée : rien n'est perdu si l'application s'arrête.
Le dossier de la séance n'est créé qu'à la première image.
"""
from __future__ import annotations

import datetime
import pathlib

from qtsocle import settings as json_file

INDEX = "index.json"


class SessionError(Exception):
    pass


class CaptureSession:

    def __init__(self, root, instrument: str = "", capture_settings: dict | None = None,
                 started: datetime.datetime | None = None, device: str = ""):
        self.root = pathlib.Path(root)
        self.started = started or datetime.datetime.now()
        self.folder = self.root / f"{self.started:%Y-%m-%d_%H%M%S}"
        self.instrument = instrument
        self.device = device            # nom dans la liste d'appareils ("" : hors liste)
        self.capture_settings = dict(capture_settings or {})
        self.captures: list[dict] = []

    def __len__(self) -> int:
        return len(self.captures)

    def add(self, data: bytes, extension: str, when: datetime.datetime | None = None,
            **meta) -> pathlib.Path:
        """Enregistre une image et renvoie son chemin."""
        when = when or datetime.datetime.now()
        number = len(self.captures) + 1
        name = f"{number:04d}_{when:%Hh%Mm%S}.{when.microsecond // 1000:03d}s{extension}"
        path = self.folder / name
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        except OSError as error:
            raise SessionError(f"Écriture de {path} impossible : {error}") from error
        self.captures.append({"numero": number, "fichier": name,
                              "date": when.isoformat(timespec="milliseconds"),
                              "octets": len(data), **meta})
        self.save_index()
        return path

    def save_index(self) -> None:
        try:
            json_file.save(self.folder / INDEX, {
                "application": "TektroWizard",
                "debut": self.started.isoformat(timespec="seconds"),
                "appareil": self.instrument,
                "nom_appareil": self.device,
                "reglages": self.capture_settings,
                "captures": self.captures,
            })
        except OSError as error:
            raise SessionError(f"Écriture de l'index impossible : {error}") from error
