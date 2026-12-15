# controller/watcher.py
"""
Surveillance de l'oscilloscope dans un fil d'exécution à part :
armer -> attendre le déclenchement -> capturer l'écran -> réarmer.

Les événements qui surviennent pendant la capture et le transfert de l'image (de l'ordre
d'une seconde) sont perdus : l'outil récupère des images, il ne compte pas d'événements.
"""
from __future__ import annotations

import datetime
import threading
import time
from dataclasses import dataclass

from PyQt6 import QtCore

from instrument.dpo7000 import (TRIGGER_NORMAL, CaptureSettings, Cancelled,
                                InstrumentError, open_instrument, sleep, wait_until)


@dataclass
class WatchSettings:
    link: str
    address: int
    capture: CaptureSettings
    settle: float = 0.3         # délai après le déclenchement, avant la capture (s)
    min_interval: float = 0.0   # pause minimale entre deux captures (s)
    max_count: int = 0          # nombre d'images avant arrêt (0 : sans limite)
    force_normal: bool = False  # passe le déclenchement en NORMAL s'il est en AUTO
    read_state: bool = True     # réglages de l'oscilloscope lus à chaque capture


class WatchWorker(QtCore.QThread):

    connected = QtCore.pyqtSignal(str)              # identification de l'appareil
    armed = QtCore.pyqtSignal()
    # image, datetime du déclenchement, réglages de l'oscilloscope (dict, ou None)
    captured = QtCore.pyqtSignal(bytes, object, object)
    failed = QtCore.pyqtSignal(str)
    stopped = QtCore.pyqtSignal(int)                # nombre d'images capturées

    def __init__(self, settings: WatchSettings, parent=None, instrument=None):
        super().__init__(parent)
        self.settings = settings
        self._instrument = instrument   # tests : instrument fourni (sinon selon la liaison)
        self._cancel = threading.Event()
        self.count = 0

    def cancel(self) -> None:
        self._cancel.set()

    def run(self):
        self.count = 0
        try:
            self.settings.capture.validate()
            instrument = self._instrument or open_instrument(self.settings.link,
                                                             self.settings.address)
            with instrument:
                self.connected.emit(instrument.identify())
                self._check_trigger_mode(instrument)
                instrument.prepare()
                try:
                    self._loop(instrument)
                finally:
                    instrument.restore()
        except Cancelled:
            pass
        except InstrumentError as error:
            self.failed.emit(str(error))
        except Exception as error:      # erreur imprévue : affichée, pas avalée
            self.failed.emit(f"{type(error).__name__} : {error}")
        finally:
            self.stopped.emit(self.count)

    def _check_trigger_mode(self, instrument) -> None:
        mode = instrument.trigger_mode()
        if mode == TRIGGER_NORMAL:
            return
        if not self.settings.force_normal:
            raise InstrumentError(
                f"Le déclenchement de l'oscilloscope est en mode {mode}. Passez-le en mode "
                "NORMAL (sinon chaque balayage automatique donnerait une image), ou cochez "
                "« Forcer le mode NORMAL ».")
        instrument.set_trigger_normal()

    def _loop(self, instrument) -> None:
        s = self.settings
        cancel = self._cancel.is_set
        while not cancel():
            instrument.arm()
            self.armed.emit()
            try:
                wait_until(instrument.is_triggered, None, cancel)
            except Cancelled:
                instrument.disarm()
                raise
            when = datetime.datetime.now()
            started = time.monotonic()
            sleep(s.settle, cancel)               # l'écran finit de se redessiner
            data = instrument.screenshot(s.capture)
            # après l'image : les réglages ne changent pas entre les deux, l'image n'attend pas
            state = instrument.scope_state() if s.read_state else None
            self.count += 1
            self.captured.emit(data, when, state)
            if s.max_count and self.count >= s.max_count:
                break
            sleep(max(s.min_interval - (time.monotonic() - started), 0.0), cancel)
