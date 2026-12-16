# controller/search.py
"""
Recherche des oscilloscopes dans un fil à part : serveurs VXI-11 du réseau (diffusion et
adresses connues), puis adresses GPIB listées par VISA ; chacun est identifié (*IDN?).
"""
from __future__ import annotations

import threading
from dataclasses import dataclass

from PyQt6 import QtCore

from instrument import discovery
from instrument.dpo7000 import LINK_GPIB, LINK_LAN, InstrumentError, open_instrument


@dataclass
class Found:
    link: str
    address: int = 0
    host: str = ""
    idn: str = ""
    error: str = ""             # répond au réseau mais pas à *IDN? (serveur sans appareil...)

    @property
    def where(self) -> str:
        return f"LAN {self.host}" if self.link == LINK_LAN else f"GPIB {self.address}"


class SearchWorker(QtCore.QThread):

    found = QtCore.pyqtSignal(list)         # list[Found]
    progress = QtCore.pyqtSignal(str)

    def __init__(self, hosts=(), parent=None, gpib: bool = True, timeout: float = 1.5,
                 discover=None, gpib_addresses=None, opener=None):
        super().__init__(parent)
        self.hosts = list(hosts)
        self.gpib = gpib
        self.timeout = timeout
        # tests : réseau, GPIB et ouverture remplacés
        self._discover = discover or discovery.discover
        self._gpib_addresses = gpib_addresses or discovery.gpib_addresses
        self._open = opener or open_instrument
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self):
        results = []
        try:
            self.progress.emit("Recherche sur le réseau...")
            hosts = self._discover(hosts=self.hosts, timeout=self.timeout,
                                   cancel=self._cancel.is_set)
            for host in hosts:
                if self._cancel.is_set():
                    break
                self.progress.emit(f"Identification de {host}...")
                results.append(self._identify(Found(LINK_LAN, host=host)))
            if self.gpib and not self._cancel.is_set():
                self.progress.emit("Recherche GPIB...")
                for address in self._gpib_addresses():
                    if self._cancel.is_set():
                        break
                    results.append(self._identify(Found(LINK_GPIB, address=address)))
        except Exception as error:          # recherche incomplète : ce qui est trouvé
            results.append(Found("", error=f"{type(error).__name__} : {error}"))
        finally:
            self.found.emit(results)

    def _identify(self, found: Found) -> Found:
        try:
            with self._open(found.link, found.address, found.host) as scope:
                found.idn = scope.identify()
        except InstrumentError as error:
            found.error = str(error)
        except Exception as error:
            found.error = f"{type(error).__name__} : {error}"
        return found
