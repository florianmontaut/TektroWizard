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

Annotations : commentaire de la séance et de chaque capture ; paramètres clés de la
séance (symbole, unité, valeur courante : Ve = 250 V, Pout...). Un paramètre ajouté
donne sa valeur à toutes les captures existantes ; chaque nouvelle capture reçoit la
valeur courante ; la valeur d'une capture se change ensuite seule. Dans index.json :
« commentaire », « parametres » (séance : liste ; capture : symbole -> valeur, en texte).
Une séance passée se rouvre par CaptureSession.load(dossier) pour être annotée.
"""
from __future__ import annotations

import datetime
import json
import pathlib
from dataclasses import asdict, dataclass

from qtsocle import settings as json_file

INDEX = "index.json"
INDEX_KEYS = ("application", "debut", "appareil", "nom_appareil", "commentaire",
              "parametres", "reglages", "captures")


class SessionError(Exception):
    pass


@dataclass
class KeyParameter:
    symbol: str
    unit: str = ""
    value: str = ""             # valeur courante : celle des prochaines captures

    def to_dict(self) -> dict:
        return {"symbole": self.symbol, "unite": self.unit, "valeur": self.value}

    @classmethod
    def from_dict(cls, data: dict) -> "KeyParameter":
        return cls(str(data.get("symbole", "")), str(data.get("unite", "")),
                   str(data.get("valeur", "")))

    def copy(self) -> "KeyParameter":
        return KeyParameter(**asdict(self))


def value_key(value: str):
    """Clé de tri d'une valeur : nombre d'abord (« 200 », « 1.5e3 », « 2,5 »), puis texte."""
    text = (value or "").strip()
    try:
        return (0, float(text.replace(",", ".")), "")
    except ValueError:
        return (1, 0.0, text.lower())


class CaptureSession:

    def __init__(self, root, instrument: str = "", capture_settings: dict | None = None,
                 started: datetime.datetime | None = None, device: str = "",
                 parameters=(), folder=None):
        self.root = pathlib.Path(root)
        # début non donné : pris à la première image (séance préparée avant les essais)
        self._auto_start = started is None and folder is None
        self.started = started or datetime.datetime.now()
        self.folder = (pathlib.Path(folder) if folder is not None
                       else self.root / f"{self.started:%Y-%m-%d_%H%M%S}")
        self.comment = ""
        self.parameters: list[KeyParameter] = [p.copy() for p in parameters]
        self.loaded = folder is not None    # séance passée, rouverte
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
        if not self.captures and not self.loaded:
            self._choose_folder()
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
                              "octets": len(data), **meta,
                              "commentaire": "",
                              "parametres": {p.symbol: p.value for p in self.parameters}})
        self.save_index()
        return path

    def _choose_folder(self) -> None:
        """Dossier de la première image : daté, jamais celui d'une autre séance."""
        if self._auto_start:
            self.started = datetime.datetime.now()
        base = self.root / f"{self.started:%Y-%m-%d_%H%M%S}"
        folder, number = base, 2
        while (folder / INDEX).exists():
            folder, number = base.with_name(f"{base.name}_{number}"), number + 1
        self.folder = folder

    # -- annotations
    def capture(self, number: int) -> dict | None:
        return next((c for c in self.captures if c.get("numero") == number), None)

    def path_of(self, capture: dict) -> pathlib.Path:
        return self.folder / capture["fichier"]

    def parameter(self, symbol: str) -> KeyParameter | None:
        return next((p for p in self.parameters if p.symbol == symbol), None)

    def unique_symbol(self, base: str = "P") -> str:
        number = len(self.parameters) + 1
        while self.parameter(f"{base}{number}") is not None:
            number += 1
        return f"{base}{number}"

    def add_parameter(self, symbol: str, unit: str = "", value: str = "") -> KeyParameter:
        """Nouveau paramètre clé ; sa valeur est donnée à toutes les captures existantes."""
        symbol = symbol.strip()
        self._check_symbol(symbol)
        parameter = KeyParameter(symbol, unit.strip(), value.strip())
        self.parameters.append(parameter)
        for capture in self.captures:
            capture.setdefault("parametres", {})[symbol] = parameter.value
        self.save_index(missing_ok=True)
        return parameter

    def remove_parameter(self, symbol: str) -> None:
        self.parameters = [p for p in self.parameters if p.symbol != symbol]
        for capture in self.captures:
            capture.get("parametres", {}).pop(symbol, None)
        self.save_index(missing_ok=True)

    def edit_parameter(self, symbol: str, new_symbol: str | None = None,
                       unit: str | None = None, value: str | None = None) -> None:
        """
        Symbole (renommé aussi dans les captures), unité, ou valeur courante (pour les
        captures suivantes seulement).
        """
        parameter = self.parameter(symbol)
        if parameter is None:
            raise SessionError(f"Paramètre inconnu : {symbol}")
        if new_symbol is not None and new_symbol.strip() != symbol:
            new_symbol = new_symbol.strip()
            self._check_symbol(new_symbol)
            parameter.symbol = new_symbol
            for capture in self.captures:
                values = capture.setdefault("parametres", {})
                if symbol in values:
                    # ordre gardé : le dictionnaire est reconstruit
                    capture["parametres"] = {new_symbol if k == symbol else k: v
                                             for k, v in values.items()}
        if unit is not None:
            parameter.unit = unit.strip()
        if value is not None:
            parameter.value = value.strip()
        self.save_index(missing_ok=True)

    def set_capture(self, number: int, comment: str | None = None,
                    values: dict | None = None, save: bool = True) -> None:
        """Commentaire et valeurs des paramètres d'une capture."""
        capture = self.capture(number)
        if capture is None:
            raise SessionError(f"Capture inconnue : n°{number}")
        if comment is not None:
            capture["commentaire"] = comment
        if values:
            capture.setdefault("parametres", {}).update(
                {k: str(v).strip() for k, v in values.items()})
        if save:
            self.save_index(missing_ok=True)

    def set_comment(self, comment: str, save: bool = True) -> None:
        self.comment = comment
        if save:
            self.save_index(missing_ok=True)

    def _check_symbol(self, symbol: str) -> None:
        if not symbol:
            raise SessionError("Le symbole d'un paramètre ne peut pas être vide.")
        if self.parameter(symbol) is not None:
            raise SessionError(f"Le paramètre « {symbol} » existe déjà.")

    def sorted_captures(self, symbol: str | None = None) -> list[dict]:
        """Captures rangées par la valeur d'un paramètre (numéro ensuite), ou par numéro."""
        if not symbol:
            return list(self.captures)
        return sorted(self.captures, key=lambda c: (
            value_key(c.get("parametres", {}).get(symbol, "")), c.get("numero", 0)))

    # -- lecture
    @classmethod
    def load(cls, folder) -> "CaptureSession":
        """Séance enregistrée (dossier qui contient index.json), pour l'annoter."""
        folder = pathlib.Path(folder)
        if folder.is_file():
            folder = folder.parent
        try:
            data = json.loads((folder / INDEX).read_text(encoding="utf-8"))
        except FileNotFoundError as error:
            raise SessionError(f"{folder} n'est pas une séance TektroWizard "
                               f"(pas de {INDEX}).") from error
        except (OSError, ValueError) as error:
            raise SessionError(f"Lecture de {folder / INDEX} impossible : {error}") \
                from error
        if not isinstance(data, dict) or not isinstance(data.get("captures"), list):
            raise SessionError(f"{folder / INDEX} n'est pas un index de séance.")
        try:
            started = datetime.datetime.fromisoformat(data.get("debut", ""))
        except (TypeError, ValueError):
            started = None
        session = cls(folder.parent, str(data.get("appareil", "")),
                      data.get("reglages") or {}, started=started,
                      device=str(data.get("nom_appareil", "")),
                      parameters=[KeyParameter.from_dict(p)
                                  for p in data.get("parametres") or ()
                                  if isinstance(p, dict)],
                      folder=folder)
        session.comment = str(data.get("commentaire", ""))
        session.captures = [c for c in data["captures"]
                            if isinstance(c, dict) and "fichier" in c]
        for number, capture in enumerate(session.captures, start=1):
            capture.setdefault("numero", number)
            capture.setdefault("commentaire", "")
            capture.setdefault("parametres", {})
        session._extra = {k: v for k, v in data.items() if k not in INDEX_KEYS}
        return session

    def save_index(self, missing_ok: bool = False) -> None:
        """
        Réécrit index.json. missing_ok : rien à faire tant que le dossier n'existe pas
        (annotation avant la première image : écrite avec elle).
        """
        if missing_ok and not self.folder.is_dir():
            return
        try:
            json_file.save(self.folder / INDEX, {
                **getattr(self, "_extra", {}),  # clés inconnues d'une séance relue
                "application": "TektroWizard",
                "debut": self.started.isoformat(timespec="seconds"),
                "appareil": self.instrument,
                "nom_appareil": self.device,
                "commentaire": self.comment,
                "parametres": [p.to_dict() for p in self.parameters],
                "reglages": self.capture_settings,
                "captures": self.captures,
            })
        except OSError as error:
            raise SessionError(f"Écriture de l'index impossible : {error}") from error
