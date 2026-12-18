# instrument/remote_files.py
"""
Fichiers de l'oscilloscope, en lecture seule : liste d'un dossier (dossiers distingués des
fichiers) et lecture d'un fichier. Seules commandes envoyées : FILESystem:CWD, CWD?, DIR?,
READFile, *ESR?, *CLS ; jamais d'écriture, d'effacement ni de renommage.

DIR? ne donne que des noms (DPO7054C, DPO7054, TDS 7054 ; LDIR? inconnu) : chaque nom est
essayé comme dossier (CWD accepté) ou fichier (CWD refusé, *ESR? 16), puis le dossier listé
redevient le dossier courant. Le dossier courant d'origine est rétabli par close().
TDS 7054 (FV 2.1.0) : ni CWD ni CWD?, DIR? limité à la racine : pas de navigation, le
chemin d'un fichier se saisit (navigable faux, type des entrées inconnu).
"""
from __future__ import annotations

from dataclasses import dataclass

ROOT = "C:/"


@dataclass
class Entry:
    name: str
    is_dir: bool | None         # None : type inconnu (pas de navigation)


def normalize(path: str) -> str:
    """Barres obliques, sans guillemets ni barre finale (sauf pour la racine « C:/ »)."""
    path = path.strip().strip('"').replace("\\", "/")
    while path.endswith("/") and not path.endswith(":/"):
        path = path[:-1]
    if len(path) == 2 and path.endswith(":"):
        path += "/"
    return path or ROOT


def join(folder: str, name: str) -> str:
    folder = normalize(folder)
    return folder + name if folder.endswith("/") else f"{folder}/{name}"


def parent(path: str) -> str:
    path = normalize(path)
    if path.endswith(":/"):
        return path
    head = path.rsplit("/", 1)[0]
    return normalize(head + "/" if head.endswith(":") else head)


def name_of(path: str) -> str:
    return normalize(path).rsplit("/", 1)[-1]


class RemoteFiles:
    """Parcours des fichiers par une liaison ouverte (DPO7000 ou SimulatedScope : fs_*)."""

    def __init__(self, scope):
        self.scope = scope
        self.original: str | None = None
        self.navigable = False
        self.folder = ROOT

    def open(self) -> None:
        """Relève le dossier courant d'origine (rétabli par close)."""
        self.original = self.scope.fs_current()
        self.navigable = self.original is not None
        self.folder = normalize(self.original) if self.navigable else ROOT

    def list(self, folder: str | None = None) -> list[Entry]:
        """Dossiers puis fichiers, par nom ; folder devient le dossier courant."""
        from .dpo7000 import InstrumentError
        folder = normalize(folder or self.folder)
        if not self.navigable:
            names = self.scope.fs_list()
            return self._sorted([Entry(n, None) for n in names if n not in (".", "..")])
        if not self.scope.fs_change(folder):
            self.scope.fs_clear()
            raise InstrumentError(f"Dossier introuvable sur l'oscilloscope : {folder}")
        names = [n for n in self.scope.fs_list() if n not in (".", "..")]
        entries = []
        for name in names:
            is_dir = self.scope.fs_change(join(folder, name))
            if is_dir:
                self.scope.fs_change(folder)
            entries.append(Entry(name, is_dir))
        self.scope.fs_clear()
        self.folder = folder
        return self._sorted(entries)

    @staticmethod
    def _sorted(entries: list[Entry]) -> list[Entry]:
        return sorted(entries, key=lambda e: (e.is_dir is not True, e.name.casefold()))

    def read(self, path: str) -> bytes:
        return self.scope.fs_read(normalize(path))

    def read_to(self, path: str, write, progress=None, cancelled=None) -> int:
        """Fichier lu par morceaux passés à write (voir DPO7000.fs_read_to)."""
        return self.scope.fs_read_to(normalize(path), write, progress, cancelled)

    def close(self) -> None:
        """Dossier courant d'origine rétabli."""
        if self.navigable and self.original:
            try:
                self.scope.fs_change(self.original)
                self.scope.fs_clear()
            except Exception:
                pass            # dossier d'origine non rétabli : sans conséquence
