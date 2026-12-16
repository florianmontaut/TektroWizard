# controller/watcher.py
"""
Surveillance de l'oscilloscope dans un fil d'exécution à part :
armer -> attendre le déclenchement -> capturer l'écran -> réarmer.

Les événements qui surviennent pendant la capture et le transfert de l'image (de l'ordre
d'une seconde) sont perdus : l'outil récupère des images, il ne compte pas d'événements.

Mode Single réglé sur l'oscilloscope au démarrage : l'utilitaire ne l'arme pas lui-même
(il respecterait mal « une acquisition puis arrêt ») ; il suit l'appareil : capture quand
l'acquisition s'arrête, puis attend que l'utilisateur réarme (bouton Single), interrogé
toutes les REARM_PERIOD s. Un réarmement suivi d'une acquisition complète plus courte que
cela passe inaperçu (capture immédiate, F5, pour le rattraper).

Capture immédiate (zoom, curseurs, écran modifié sans nouveau déclenchement) :
    - pendant la surveillance : request_snapshot(), faite entre deux interrogations, sans
      désarmer l'oscilloscope ;
    - hors surveillance : WatchWorker(..., snapshot_only=True), une image puis fin.

Aperçu en direct (set_preview(période)) : écran exporté toutes les « période » s (0 : aussi
vite que possible, ~0,3 s par image en GPIB), signal previewed, rien d'enregistré. Fait
par _wait, comme la capture immédiate : pendant la surveillance sans désarmer ; hors
surveillance, WatchWorker(..., preview_only=True) tourne jusqu'à l'annulation.
"""
from __future__ import annotations

import datetime
import threading
import time
from dataclasses import dataclass

from PyQt6 import QtCore

from instrument.dpo7000 import (DEFAULT_HOST, TRIGGER_NORMAL, CaptureSettings, Cancelled,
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
    host: str = DEFAULT_HOST    # adresse IP (liaison LAN)


PREVIEW_PERIOD = 0.05        # aperçu seul : contrôle de l'échéance et de F5 (s)
REARM_PERIOD = 0.02          # mode Single : interrogation pendant l'attente du réarmement (s)

ORIGIN_TRIGGER = "declenchement"
ORIGIN_MANUAL = "manuelle"


class WatchWorker(QtCore.QThread):

    connected = QtCore.pyqtSignal(str)              # identification de l'appareil
    armed = QtCore.pyqtSignal()
    waiting = QtCore.pyqtSignal()                   # mode Single : réarmement attendu
    # image, datetime (du déclenchement), réglages de l'oscilloscope (dict, ou None),
    # origine (ORIGIN_TRIGGER, ORIGIN_MANUAL)
    captured = QtCore.pyqtSignal(bytes, object, object, str)
    failed = QtCore.pyqtSignal(str)
    stopped = QtCore.pyqtSignal(int)                # nombre d'images capturées
    previewed = QtCore.pyqtSignal(bytes)            # image de l'aperçu (non enregistrée)

    def __init__(self, settings: WatchSettings, parent=None, instrument=None,
                 snapshot_only: bool = False, preview_only: bool = False,
                 preview: float | None = None):
        super().__init__(parent)
        self.settings = settings
        self.snapshot_only = snapshot_only
        self.preview_only = preview_only
        # période de l'aperçu (s), None : pas d'aperçu ; lue par le fil, écrite par
        # set_preview (affectation d'un float : atomique)
        self._preview = 0.0 if preview_only and preview is None else preview
        self._last_preview = 0.0
        self.previews = 0               # images d'aperçu envoyées
        self._instrument = instrument   # tests : instrument fourni (sinon selon la liaison)
        self._cancel = threading.Event()
        self._snapshot = threading.Event()
        self.count = 0                  # images envoyées (toutes origines)
        self.triggered = 0              # images de déclenchement (nombre maximal)

    def cancel(self) -> None:
        self._cancel.set()

    def request_snapshot(self) -> None:
        """Capture immédiate, faite par la boucle dès que possible."""
        self._snapshot.set()

    def set_preview(self, period: float | None) -> None:
        """Aperçu toutes les period s (0 : sans pause), None : arrêté."""
        self._preview = None if period is None else max(float(period), 0.0)

    def _preview_due(self) -> bool:
        period = self._preview
        return period is not None and time.monotonic() - self._last_preview >= period

    def _send_preview(self, instrument) -> None:
        self._last_preview = time.monotonic()
        data = instrument.screenshot(self.settings.capture)
        self._last_preview = time.monotonic()   # période comptée entre deux images
        self.previews += 1
        self.previewed.emit(data)

    def run(self):
        self.count = 0
        try:
            self.settings.capture.validate()
            instrument = self._instrument or open_instrument(
                self.settings.link, self.settings.address, self.settings.host)
            with instrument:
                self.connected.emit(instrument.identify())
                if self.snapshot_only:
                    self._capture(instrument, ORIGIN_MANUAL)
                    return
                if self.preview_only:
                    # aucune écriture : l'écran est montré tel quel jusqu'à l'annulation
                    self._wait(instrument, lambda: False, None, PREVIEW_PERIOD)
                    return
                if instrument.is_single():
                    # chaque acquisition est décidée par l'utilisateur : pas d'exigence
                    # sur le mode de déclenchement, état de l'appareil laissé tel quel
                    self._follow(instrument)
                    return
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

    def _capture(self, instrument, origin: str, when=None) -> None:
        when = when or datetime.datetime.now()
        data = instrument.screenshot(self.settings.capture)
        # après l'image : les réglages ne changent pas entre les deux, l'image n'attend pas
        state = instrument.scope_state() if self.settings.read_state else None
        self.count += 1
        self.captured.emit(data, when, state, origin)

    def _wait(self, instrument, condition, timeout: float | None,
              period: float = 0.15) -> bool:
        """
        Attend condition() (au plus timeout s ; None : sans limite). Les captures
        immédiates demandées et les images d'aperçu dues entre-temps sont faites au
        passage.
        """
        end = None if timeout is None else time.monotonic() + timeout
        while True:
            remaining = None if end is None else max(end - time.monotonic(), 0.0)
            met = []

            def ready() -> bool:
                if self._snapshot.is_set():
                    return True
                if condition():         # avant l'aperçu : période 0 ne masque rien
                    met.append(True)
                    return True
                # échéance de l'aperçu vue à la période d'interrogation
                return self._preview_due()

            done = wait_until(ready, remaining, self._cancel.is_set, period)
            if self._snapshot.is_set():
                self._snapshot.clear()
                self._capture(instrument, ORIGIN_MANUAL)
                if met:
                    return True
            elif met:
                return True
            elif done:
                self._send_preview(instrument)
            else:
                return False
            if end is not None and time.monotonic() >= end:
                return condition()      # aperçu sans pause : l'attente finit quand même

    def _loop(self, instrument) -> None:
        s = self.settings
        cancel = self._cancel.is_set
        while not cancel():
            instrument.arm()
            self.armed.emit()
            try:
                self._wait(instrument, instrument.is_triggered, None)
            except Cancelled:
                instrument.disarm()
                raise
            when = datetime.datetime.now()
            started = time.monotonic()
            sleep(s.settle, cancel)               # l'écran finit de se redessiner
            self._capture(instrument, ORIGIN_TRIGGER, when)
            if not self._after_capture(instrument, started):
                break

    def _after_capture(self, instrument, started: float) -> bool:
        """Compte une image de déclenchement ; faux si le nombre maximal est atteint."""
        self.triggered += 1
        s = self.settings
        if s.max_count and self.triggered >= s.max_count:
            return False
        self._wait(instrument, lambda: False,
                   max(s.min_interval - (time.monotonic() - started), 0.0))
        return True

    def _follow(self, instrument) -> None:
        """Mode Single de l'oscilloscope : suit les réarmements faits sur l'appareil."""
        s = self.settings
        cancel = self._cancel.is_set
        while not cancel():
            if not instrument.is_running():
                self.waiting.emit()
                self._wait(instrument, instrument.is_running, None, REARM_PERIOD)
            self.armed.emit()
            self._wait(instrument, lambda: not instrument.is_running(), None)
            when = datetime.datetime.now()
            started = time.monotonic()
            sleep(s.settle, cancel)
            self._capture(instrument, ORIGIN_TRIGGER, when)
            if not self._after_capture(instrument, started):
                break
