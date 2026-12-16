# controller/main_controller.py
"""
Relie la fenêtre, les réglages, la surveillance de l'oscilloscope et l'enregistrement.

    - « Démarrer » lance un WatchWorker : à chaque déclenchement, l'image arrive ici, est
      enregistrée aussitôt dans le dossier de la séance, puis affichée ;
    - la liste de gauche montre les captures de la séance en cours (ou de la dernière) ;
    - « Aperçu en direct » montre l'écran de l'oscilloscope en continu, sans rien
      enregistrer : par le fil de surveillance s'il tourne, sinon par un fil à part.
"""
from __future__ import annotations

import pathlib
import time

from pyqtgraph.parametertree import Parameter
from PyQt6 import QtCore, QtGui, QtWidgets

from controller.watcher import ORIGIN_MANUAL, WatchSettings, WatchWorker
from instrument import dpo7000
from instrument.dpo7000 import CaptureSettings, InstrumentError, open_instrument
from model.capture_session import CaptureSession, SessionError
from qtsocle import options_panel, settings, theme
from ressources import app_settings

APP = "TektroWizard"
PATH_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1

# paramètres readonly : affichage seulement, jamais enregistrés
STATE_PARAMS = ("Appareil", "Déclenchement", "Images de la séance")


class MainController(QtCore.QObject):

    def __init__(self, view, data_dir):
        super().__init__()
        self.view = view
        self.data_dir = pathlib.Path(data_dir)
        self.settings_path = self.data_dir / "settings.json"
        self.schema = app_settings.schema(str(self.data_dir / "captures"))
        # réglages : valeurs par défaut du schéma, remplacées par celles enregistrées
        self.options = settings.load(self.settings_path,
                                     {"dark_mode": False, "parameters": {},
                                      **options_panel.schema_defaults(self.schema)})
        self.session: CaptureSession | None = None
        self._worker: WatchWorker | None = None      # surveillance
        self._snapshot: WatchWorker | None = None    # capture immédiate hors surveillance
        self._preview: WatchWorker | None = None     # aperçu en direct hors surveillance
        self._frames: list[float] = []               # instants des dernières images d'aperçu
        self._closed = False

        # modèle Qt parenté à sa vue : détruit avec elle, dans l'ordre
        self.capture_model = QtGui.QStandardItemModel(view.captureList)
        view.captureList.setModel(self.capture_model)

        self._init_parameters()

        # slots en méthodes liées (pas de lambda qui garderait le contrôleur en vie)
        view.actionTestLink.triggered.connect(self.test_link)
        view.actionWatch.triggered.connect(self.toggle_watch)
        view.actionSnapshot.triggered.connect(self.capture_now)
        view.actionPreview.toggled.connect(self.set_preview)
        view.actionOpenFolder.triggered.connect(self.open_folder)
        view.actionCopy.triggered.connect(self.copy_image)
        view.actionOptions.triggered.connect(self.edit_options)
        view.actionDark.toggled.connect(self.set_dark_mode)
        view.captureList.selectionModel().currentChanged.connect(self._on_current_changed)
        view.closing.connect(self._on_closing)

        view.actionDark.setChecked(bool(self.options["dark_mode"]))
        self.apply_theme()
        self._update_actions()

    # ------------------------------------------------------------ paramètres
    def _init_parameters(self):
        self.params = Parameter.create(name="Réglages", type="group", children=[
            dict(name="Liaison", type="group", children=[
                dict(name="Type", type="list", limits=list(dpo7000.LINKS),
                     value=dpo7000.LINK_SIMULATION),
                dict(name="Adresse GPIB", type="int", value=dpo7000.DEFAULT_ADDRESS,
                     limits=(0, 30)),
                dict(name="Adresse IP", type="str", value=dpo7000.DEFAULT_HOST,
                     tip="Liaison LAN : adresse de l'oscilloscope (Keysight Connection "
                         "Expert), ou ressource VISA complète TCPIP0::…::INSTR"),
                dict(name="Appareil", type="str", value="", readonly=True),
            ]),
            dict(name="Image", type="group", children=[
                dict(name="Contenu", type="list", limits=list(dpo7000.VIEWS),
                     value=dpo7000.VIEW_GRATICULE),
                dict(name="Rendu", type="list", limits=list(dpo7000.IMAGES),
                     value=next(iter(dpo7000.IMAGES))),
                dict(name="Format", type="list", limits=list(dpo7000.FORMATS),
                     value="PNG"),
            ]),
            dict(name="Surveillance", type="group", children=[
                dict(name="Forcer le mode NORMAL", type="bool", value=False,
                     tip="Passe le déclenchement de l'oscilloscope en NORMAL s'il est en AUTO"),
                dict(name="Délai avant capture", type="float", value=0.3, step=0.1,
                     limits=(0.0, 10.0), suffix="s",
                     tip="Laisse l'oscilloscope finir d'afficher l'acquisition"),
                dict(name="Intervalle minimal", type="float", value=0.0, step=0.5,
                     limits=(0.0, 3600.0), suffix="s",
                     tip="Durée minimale entre deux captures"),
                dict(name="Nombre maximal", type="int", value=0, limits=(0, 100000),
                     tip="Arrêt après ce nombre d'images (0 : sans limite)"),
                dict(name="Lire les réglages", type="bool", value=True,
                     tip="Échelles, positions et base de temps enregistrés avec chaque "
                         "image (index.json), pour la numérisation des courbes"),
                dict(name="Période de l'aperçu", type="float", value=0.5, step=0.1,
                     limits=(0.0, 60.0), suffix="s",
                     tip="Aperçu en direct : durée entre deux images (0 : aussi vite que "
                         "la liaison le permet). Chaque image est exportée par "
                         "l'oscilloscope : quelques images par seconde au mieux"),
                dict(name="Déclenchement", type="str", value="", readonly=True),
                dict(name="Images de la séance", type="int", value=0, readonly=True),
            ]),
        ])
        self._restore_parameters(self.options.get("parameters", {}))
        link = self.params.child("Liaison")
        link.child("Type").sigValueChanged.connect(self._link_changed)
        self.params.child("Surveillance", "Période de l'aperçu").sigValueChanged.connect(
            self._preview_period_changed)
        self._link_changed()
        self.view.parameters.setParameters(self.params, showTop=False)

    def _link_changed(self, *_):
        """Adresse GPIB ou adresse IP selon le type de liaison."""
        link = self.params.child("Liaison")
        kind = link["Type"]
        link.child("Adresse GPIB").setOpts(visible=kind == dpo7000.LINK_GPIB)
        link.child("Adresse IP").setOpts(visible=kind == dpo7000.LINK_LAN)

    def _restore_parameters(self, saved: dict):
        for group, values in saved.items():
            if group not in self.params.names or not isinstance(values, dict):
                continue
            for name, value in values.items():
                child = self.params.child(group)
                if name in child.names and name not in STATE_PARAMS:
                    param = child.child(name)
                    limits = param.opts.get("limits")
                    if param.type() == "list" and value not in list(limits or ()):
                        continue                # libellé d'une ancienne version
                    try:
                        param.setValue(value)
                    except Exception:
                        pass                    # valeur d'une ancienne version

    def _parameter_values(self) -> dict:
        return {group.name(): {p.name(): p.value() for p in group.children()
                               if p.name() not in STATE_PARAMS}
                for group in self.params.children()}

    def _set_state(self, name: str, value):
        group = "Liaison" if name == "Appareil" else "Surveillance"
        self.params.child(group, name).setValue(value)

    def capture_settings(self) -> CaptureSettings:
        image = self.params.child("Image")
        return CaptureSettings(image_format=image["Format"], view=image["Contenu"],
                               image=image["Rendu"],
                               remote_file=self.options["remote_file"])

    def watch_settings(self) -> WatchSettings:
        link, watch = self.params.child("Liaison"), self.params.child("Surveillance")
        return WatchSettings(link=link["Type"], address=link["Adresse GPIB"],
                             host=link["Adresse IP"],
                             capture=self.capture_settings(),
                             settle=watch["Délai avant capture"],
                             min_interval=watch["Intervalle minimal"],
                             max_count=watch["Nombre maximal"],
                             read_state=watch["Lire les réglages"],
                             force_normal=watch["Forcer le mode NORMAL"])

    # ------------------------------------------------------------ liaison
    def test_link(self):
        """Ouvre la liaison, lit l'identification et le mode de déclenchement, referme."""
        link = self.params.child("Liaison")
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            with open_instrument(link["Type"], link["Adresse GPIB"],
                                 link["Adresse IP"]) as scope:
                identity = scope.identify()
                mode = scope.trigger_mode()
        except InstrumentError as error:
            identity = mode = None
            message = str(error)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self._set_state("Appareil", identity or "ERREUR")
        self._set_state("Déclenchement", mode or "")
        if identity is None:
            self._error(message)
        elif mode != dpo7000.TRIGGER_NORMAL:
            self._status(f"Liaison OK : {identity}. Attention : déclenchement en mode {mode}.")
        else:
            self._status(f"Liaison OK : {identity}")

    # ------------------------------------------------------------ surveillance
    @property
    def watching(self) -> bool:
        return self._worker is not None

    @property
    def busy(self) -> bool:
        return any(w is not None for w in (self._worker, self._snapshot, self._preview))

    @property
    def previewing(self) -> bool:
        return self.view.actionPreview.isChecked()

    def preview_period(self) -> float:
        return float(self.params.child("Surveillance")["Période de l'aperçu"])

    def toggle_watch(self):
        if self.watching:
            self.stop_watch()
        else:
            self.start_watch()

    def start_watch(self):
        if self._worker is not None or self._snapshot is not None:
            return
        watch = self.watch_settings()
        try:
            watch.capture.validate()
        except InstrumentError as error:
            self._error(str(error))
            return
        self.session = CaptureSession(self.options["captures_dir"],
                                      capture_settings=watch.capture.to_dict())
        self.capture_model.clear()
        if not self.previewing:
            self.view.image.clear_image("En attente d'un déclenchement...")
        self._set_state("Images de la séance", 0)
        # une seule liaison : l'aperçu passe au fil de surveillance
        self._stop_preview_worker()
        self._worker = self._make_worker(
            watch, preview=self.preview_period() if self.previewing else None)
        self._worker.previewed.connect(self._on_previewed)
        self._worker.connected.connect(self._on_connected)
        self._worker.armed.connect(self._on_armed)
        self._worker.waiting.connect(self._on_waiting)
        self._worker.captured.connect(self._on_captured)
        self._worker.failed.connect(self._on_failed)
        self._worker.stopped.connect(self._on_stopped)
        self._worker.finished.connect(self._on_worker_finished)
        self._set_running_state("Connexion...")
        self._update_actions()
        self._worker.start()

    def _make_worker(self, watch: WatchSettings, **options) -> WatchWorker:
        """Point d'entrée des tests (instrument simulé plus rapide)."""
        return WatchWorker(watch, self, **options)

    def _ensure_session(self, watch: WatchSettings) -> None:
        if self.session is None:
            self.session = CaptureSession(self.options["captures_dir"],
                                          capture_settings=watch.capture.to_dict())
            self.capture_model.clear()

    def capture_now(self):
        """
        Capture immédiate de l'écran (zoom, curseurs, acquisition arrêtée...) : pendant la
        surveillance, faite par sa boucle ; sinon par une liaison ouverte pour l'occasion.
        L'image rejoint la séance en cours (une nouvelle séance s'il n'y en a pas).
        """
        if self._worker is not None:
            self._worker.request_snapshot()
            self._status("Capture immédiate demandée...")
            return
        if self._snapshot is not None:
            return
        watch = self.watch_settings()
        try:
            watch.capture.validate()
        except InstrumentError as error:
            self._error(str(error))
            return
        self._ensure_session(watch)
        if self._preview is not None:           # liaison déjà ouverte par l'aperçu
            self._preview.request_snapshot()
            self._status("Capture immédiate demandée...")
            return
        self._snapshot = self._make_worker(watch, snapshot_only=True)
        self._snapshot.connected.connect(self._on_connected)
        self._snapshot.captured.connect(self._on_captured)
        self._snapshot.failed.connect(self._on_failed)
        self._snapshot.finished.connect(self._on_snapshot_finished)
        self._set_running_state("Capture immédiate...")
        self._update_actions()
        self._snapshot.start()

    def _on_snapshot_finished(self):
        self._snapshot = None
        if not self._closed:
            self.view.stateLabel.setText("Arrêté")
            self._update_actions()

    def stop_watch(self):
        if self._worker is not None:
            self._worker.cancel()
            self._set_running_state("Arrêt...")

    def _on_connected(self, identity: str):
        self._set_state("Appareil", identity)
        if self.session is not None:
            self.session.instrument = identity

    def _on_armed(self):
        count = len(self.session) if self.session else 0
        self._set_running_state(f"Armé, en attente d'un déclenchement ({count} image(s))")

    def _on_waiting(self):
        count = len(self.session) if self.session else 0
        self._set_running_state("Mode Single : réarmez l'oscilloscope (Single) pour la "
                                f"capture suivante ({count} image(s))")

    def _on_captured(self, data: bytes, when, state=None, origin=""):
        if self._closed or self.session is None:
            return
        # extension d'après le contenu reçu (la simulation renvoie toujours du PNG)
        image_format = (dpo7000.image_format_of(data)
                        or self.session.capture_settings.get("image_format", "PNG"))
        extension = dpo7000.EXTENSIONS[image_format]
        try:
            meta = {"origine": origin} if origin else {}
            if state is not None:
                meta["oscilloscope"] = state
            path = self.session.add(data, extension, when, **meta)
        except SessionError as error:
            self.stop_watch()
            self._error(f"La capture n'a pas pu être enregistrée.\n{error}")
            return
        manual = origin == ORIGIN_MANUAL
        self._add_item(path, data, when, manual)
        self._set_state("Images de la séance", len(self.session))
        self._status(f"Capture{' immédiate' if manual else ''} n°{len(self.session)} à "
                     f"{when:%H:%M:%S} : {path.name}")

    def _on_failed(self, message: str):
        if not self._closed:
            self._error(message)

    def _on_stopped(self, count: int):
        if self._closed:
            return
        folder = self.session.folder if self.session and len(self.session) else None
        self._status(f"Surveillance arrêtée : {count} image(s)"
                     + (f" dans {folder}" if folder else "") + ".", 0)
        if self.capture_model.rowCount() == 0 and not self.previewing:
            self.view.image.clear_image()

    def _on_worker_finished(self):
        self._worker = None
        if not self._closed:
            self.view.stateLabel.setText("Arrêté")
            if self.previewing:                 # l'aperçu continue, par son propre fil
                self._start_preview_worker()
            self._update_actions()

    # ------------------------------------------------------------ aperçu en direct
    def set_preview(self, enabled: bool):
        """
        Aperçu en direct (F6) : l'écran de l'oscilloscope affiché en continu, rien
        d'enregistré. Pendant la surveillance, fait par son fil (sans désarmer).
        """
        self._frames.clear()
        if enabled:
            if self._worker is not None:
                self._worker.set_preview(self.preview_period())
            else:
                self._start_preview_worker()
            self._status("Aperçu en direct...")
        else:
            if self._worker is not None:
                self._worker.set_preview(None)
            self._stop_preview_worker()
            if self._worker is None and self._snapshot is None:
                self.view.stateLabel.setText("Arrêté")
            self._show_current()
            self._status("Aperçu arrêté.")
        self._update_actions()

    def _preview_period_changed(self, *_):
        if self.previewing:
            for worker in (self._worker, self._preview):
                if worker is not None:
                    worker.set_preview(self.preview_period())

    def _start_preview_worker(self):
        if self._preview is not None or self._snapshot is not None:
            return
        watch = self.watch_settings()
        try:
            watch.capture.validate()
        except InstrumentError as error:
            self._error(str(error))
            self._uncheck_preview()
            return
        self._preview = self._make_worker(watch, preview_only=True,
                                          preview=self.preview_period())
        self._preview.connected.connect(self._on_connected)
        self._preview.previewed.connect(self._on_previewed)
        self._preview.captured.connect(self._on_captured)
        self._preview.failed.connect(self._on_failed)
        self._preview.finished.connect(self._on_preview_finished)
        self._set_running_state("Aperçu en direct")
        self._update_actions()
        self._preview.start()

    def _stop_preview_worker(self):
        """Arrête le fil d'aperçu et attend sa fin (la liaison est libérée)."""
        worker, self._preview = self._preview, None
        if worker is not None:
            worker.cancel()
            worker.wait(dpo7000.DPO7000.TIMEOUT_MS + 5000)

    def _on_preview_finished(self):
        if self.sender() is not self._preview:  # fil déjà remplacé (surveillance)
            return
        self._preview = None
        if self._closed:
            return
        if self.previewing and self._worker is None:
            self._uncheck_preview()             # arrêt sur erreur : bouton relâché
        self.view.stateLabel.setText("Arrêté")
        self._update_actions()

    def _uncheck_preview(self):
        action = self.view.actionPreview
        action.blockSignals(True)
        action.setChecked(False)
        action.blockSignals(False)
        self._show_current()

    def _on_previewed(self, data: bytes):
        if self._closed or not self.previewing:
            return
        pixmap = QtGui.QPixmap()
        pixmap.loadFromData(data)
        if pixmap.isNull():
            return
        self.view.image.set_image(pixmap)
        now = time.monotonic()
        self._frames = [t for t in self._frames if now - t < 5.0] + [now]
        if len(self._frames) > 1:
            rate = (len(self._frames) - 1) / (self._frames[-1] - self._frames[0])
            self._status(f"Aperçu en direct : {rate:.1f} image(s)/s", 3000)

    def _set_running_state(self, text: str):
        self.view.stateLabel.setText(text)

    def _update_actions(self):
        v = self.view
        v.actionWatch.setText("Arrêter" if self.watching else "Démarrer")
        theme.set_action_icon(v.actionWatch, "stop" if self.watching else "play")
        v.actionWatch.setEnabled(self._snapshot is None)
        v.actionSnapshot.setEnabled(self._snapshot is None)
        v.actionPreview.setEnabled(self._snapshot is None)
        v.actionTestLink.setEnabled(not self.busy)
        self.params.child("Liaison").setOpts(enabled=not self.busy)
        self.params.child("Image").setOpts(enabled=not self.busy)

    # ------------------------------------------------------------ captures
    def _add_item(self, path: pathlib.Path, data: bytes, when, manual=False):
        pixmap = QtGui.QPixmap()
        pixmap.loadFromData(data)
        item = QtGui.QStandardItem(f"{path.stem.split('_', 1)[0]}  {when:%H:%M:%S}"
                                   + ("\nmanuelle" if manual else ""))
        item.setData(str(path), PATH_ROLE)
        item.setToolTip(str(path))
        if not pixmap.isNull():
            item.setIcon(QtGui.QIcon(pixmap.scaled(
                self.view.captureList.iconSize(), QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                QtCore.Qt.TransformationMode.SmoothTransformation)))
        self.capture_model.appendRow(item)
        # la dernière capture s'affiche (la sélection suit l'arrivée des images)
        self.view.captureList.setCurrentIndex(item.index())
        self.view.captureList.scrollTo(item.index())

    def _on_current_changed(self, current, _previous):
        if not current.isValid() or self.previewing:
            return                  # aperçu : l'image en direct reste affichée
        pixmap = QtGui.QPixmap(current.data(PATH_ROLE))
        if pixmap.isNull():
            self.view.image.clear_image("Image illisible")
        else:
            self.view.image.set_image(pixmap)

    def _show_current(self):
        """Image de la capture choisie (après l'aperçu), sinon écran vide."""
        index = self.view.captureList.currentIndex()
        if index.isValid():
            self._on_current_changed(index, None)
        else:
            self.view.image.clear_image()

    def copy_image(self):
        index = self.view.captureList.currentIndex()
        if index.isValid():
            pixmap = QtGui.QPixmap(index.data(PATH_ROLE))
            QtWidgets.QApplication.clipboard().setPixmap(pixmap)
            self._status("Image copiée dans le presse-papiers.")

    def open_folder(self):
        folder = (self.session.folder if self.session and self.session.folder.exists()
                  else pathlib.Path(self.options["captures_dir"]))
        folder.mkdir(parents=True, exist_ok=True)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(folder)))

    # ------------------------------------------------------------ thème
    def set_dark_mode(self, enabled: bool):
        self.options["dark_mode"] = bool(enabled)
        self.apply_theme()

    def apply_theme(self):
        theme.apply(QtWidgets.QApplication.instance(), self.options["dark_mode"],
                    extra_qss=theme.ITEM_VIEW_QSS)
        self.view.refresh_theme()

    # ------------------------------------------------------------ réglages
    def edit_options(self):
        options = {k: v for k, v in self.options.items() if k not in ("dark_mode", "parameters")}
        dialog = options_panel.OptionsPannel(self.schema, options, self.view)
        if dialog.exec():
            self.options.update(dialog.getOptions())
            self.save_settings()

    def save_settings(self):
        self.options["parameters"] = self._parameter_values()
        settings.save(self.settings_path, self.options)

    def _on_closing(self):
        self._closed = True
        for worker in (self._worker, self._snapshot, self._preview):
            if worker is not None:
                worker.cancel()
                # un transfert GPIB en cours n'est pas interrompu : au pire, délai VISA
                worker.wait(dpo7000.DPO7000.TIMEOUT_MS + 5000)
        self.save_settings()

    # ------------------------------------------------------------ messages
    def _status(self, text: str, timeout: int = 8000):
        self.view.statusBar().showMessage(text, timeout)

    def _error(self, text: str):
        QtWidgets.QMessageBox.warning(self.view, APP, text)
