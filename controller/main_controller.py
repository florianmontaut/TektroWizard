# controller/main_controller.py
"""
Relie la fenêtre, les réglages, la surveillance de l'oscilloscope et l'enregistrement.

    - « Démarrer » lance un WatchWorker : à chaque déclenchement, l'image arrive ici, est
      enregistrée aussitôt dans le dossier de la séance, puis affichée ;
    - la liste de gauche montre les captures de la séance en cours (ou de la dernière) ;
    - annotations sous la liste (controller/annotations.py) : commentaires, paramètres
      clés de la séance et valeurs par capture ; « Ouvrir une séance » pour annoter après
      coup (une séance rouverte ne reçoit pas de capture : la suivante en crée une) ;
    - liste d'appareils (« Oscilloscope ») : nom, liaison, adresse, reconnus par leur
      numéro de série ; « Rechercher » trouve ceux qui répondent (réseau, GPIB).
"""
from __future__ import annotations

import pathlib

from pyqtgraph.parametertree import Parameter
from PyQt6 import QtCore, QtGui, QtWidgets

from controller.annotations import Annotations
from controller.file_browser import FileBrowser
from controller.search import Found, SearchWorker
from controller.watcher import ORIGIN_MANUAL, WatchSettings, WatchWorker
from instrument import dpo7000
from instrument.dpo7000 import CaptureSettings, InstrumentError, open_instrument
from model.capture_session import CaptureSession, KeyParameter, SessionError
from model.devices import Device, DeviceList, parse_idn
from qtsocle import options_panel, settings, theme
from view.file_browser import FileBrowserDialog
from ressources import app_settings

APP = "TektroWizard"
PATH_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1
NUMBER_ROLE = QtCore.Qt.ItemDataRole.UserRole + 2

# paramètres readonly : affichage seulement, jamais enregistrés
STATE_PARAMS = ("Appareil", "Déclenchement", "Armement", "Images de la séance")
OTHER_DEVICE = "(autre)"        # liaison saisie, hors de la liste d'appareils
DEVICE_ACTIONS = ("Enregistrer dans la liste", "Retirer de la liste")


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
        self._icons: dict[int, QtGui.QIcon] = {}    # vignettes par numéro de capture
        self._worker: WatchWorker | None = None      # surveillance
        self._snapshot: WatchWorker | None = None    # capture immédiate hors surveillance
        self._search: SearchWorker | None = None     # recherche des oscilloscopes
        self._browser: FileBrowser | None = None     # explorateur des fichiers
        self._closing_browser: FileBrowser | None = None  # fermé, lecture pas finie
        self.devices = DeviceList.from_list(self.options.get("devices"))
        self._filling = False                        # champs remplis depuis la liste
        self.capture_method = ""                     # EXPort / HARDCopy, dernière liaison
        self._closed = False

        # modèle Qt parenté à sa vue : détruit avec elle, dans l'ordre
        self.capture_model = QtGui.QStandardItemModel(view.captureList)
        view.captureList.setModel(self.capture_model)

        self._init_parameters()
        self.annotations = Annotations(view.annotations, self)
        self.annotations.changed.connect(self._refresh_item_texts)
        self.annotations.sort_changed.connect(self._fill_list)
        self.annotations.refused.connect(self._on_refused)
        # séance vide (paramètres clés de la dernière fois) : annotable avant la 1re image
        self._set_session(self._new_session(parameters=[
            KeyParameter.from_dict(p) for p in self.options.get("key_parameters") or ()
            if isinstance(p, dict)]))

        # slots en méthodes liées (pas de lambda qui garderait le contrôleur en vie)
        view.actionTestLink.triggered.connect(self.test_link)
        view.actionSearch.triggered.connect(self.search_devices)
        view.actionWatch.triggered.connect(self.toggle_watch)
        view.actionSnapshot.triggered.connect(self.capture_now)
        view.actionOpenFolder.triggered.connect(self.open_folder)
        view.actionOpenSession.triggered.connect(self.open_session)
        view.actionFiles.triggered.connect(self.browse_files)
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
                dict(name="Oscilloscope", type="list", value=OTHER_DEVICE,
                     limits=self._device_choices(),
                     tip="Appareil de la liste : remplit la liaison et l'adresse. "
                         "« Rechercher » choisit l'appareil branché"),
                dict(name="Type", type="list", limits=list(dpo7000.LINKS),
                     value=dpo7000.LINK_SIMULATION),
                dict(name="Adresse GPIB", type="int", value=dpo7000.DEFAULT_ADDRESS,
                     limits=(0, 30)),
                dict(name="Adresse IP", type="str", value=dpo7000.DEFAULT_HOST,
                     tip="Liaison LAN : adresse de l'oscilloscope (Keysight Connection "
                         "Expert), ou ressource VISA complète TCPIP0::…::INSTR"),
                dict(name="Appareil", type="str", value="", readonly=True),
                dict(name=DEVICE_ACTIONS[0], type="action",
                     tip="Garde la liaison et l'adresse sous un nom (l'appareil est "
                         "reconnu ensuite par son numéro de série)"),
                dict(name=DEVICE_ACTIONS[1], type="action"),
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
                dict(name="Mode Single (ne jamais réarmer)", type="bool", value=False,
                     tip="TektroWizard suit l'oscilloscope sans rien lui écrire : une image "
                         "à chaque acquisition, réarmée par vous (Single). Sans cette case, "
                         "le mode Single est reconnu seulement s'il est réglé avant "
                         "« Démarrer »"),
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
                dict(name="Déclenchement", type="str", value="", readonly=True),
                dict(name="Armement", type="str", value="", readonly=True,
                     tip="Qui arme l'oscilloscope pendant la surveillance"),
                dict(name="Images de la séance", type="int", value=0, readonly=True),
            ]),
        ])
        self._restore_parameters(self.options.get("parameters", {}))
        link = self.params.child("Liaison")
        link.child("Type").sigValueChanged.connect(self._link_changed)
        link.child("Oscilloscope").sigValueChanged.connect(self._device_chosen)
        link.child(DEVICE_ACTIONS[0]).sigActivated.connect(self.save_device)
        link.child(DEVICE_ACTIONS[1]).sigActivated.connect(self.remove_device)
        self._link_changed()
        self._device_chosen()
        self.view.parameters.setParameters(self.params, showTop=False)

    def _link_changed(self, *_):
        """Adresse GPIB ou adresse IP selon le type de liaison."""
        link = self.params.child("Liaison")
        kind = link["Type"]
        link.child("Adresse GPIB").setOpts(visible=kind == dpo7000.LINK_GPIB)
        link.child("Adresse IP").setOpts(visible=kind == dpo7000.LINK_LAN)

    # ------------------------------------------------------------ liste d'appareils
    def _device_choices(self) -> list[str]:
        return self.devices.names() + [OTHER_DEVICE]

    @property
    def current_device(self) -> Device | None:
        return self.devices.get(self.params.child("Liaison")["Oscilloscope"])

    def _refresh_devices(self, select: str | None = None):
        param = self.params.child("Liaison", "Oscilloscope")
        name = select if select is not None else param.value()
        choices = self._device_choices()
        param.setLimits(choices)
        param.setValue(name if name in choices else OTHER_DEVICE)
        self.params.child("Liaison", DEVICE_ACTIONS[1]).setOpts(
            enabled=self.current_device is not None)
        self.options["devices"] = self.devices.to_list()

    def _device_chosen(self, *_):
        """Appareil choisi dans la liste : sa liaison et son adresse."""
        device = self.current_device
        link = self.params.child("Liaison")
        link.child(DEVICE_ACTIONS[1]).setOpts(enabled=device is not None)
        if device is None:
            return
        self._filling = True
        try:
            if device.link in dpo7000.LINKS:
                link["Type"] = device.link
            link["Adresse GPIB"] = device.address
            if device.host:
                link["Adresse IP"] = device.host
        finally:
            self._filling = False
        self._set_state("Appareil", " ".join(p for p in (device.model, device.serial) if p))

    def _link_fields(self) -> dict:
        link = self.params.child("Liaison")
        return dict(link=link["Type"], address=int(link["Adresse GPIB"]),
                    host=link["Adresse IP"].strip())

    def save_device(self, *_):
        """
        Enregistre la liaison affichée : met à jour l'appareil choisi, sinon en crée un
        (nom demandé, proposé d'après l'identité lue).
        """
        identity = parse_idn(self.params.child("Liaison")["Appareil"])
        if "," not in self.params.child("Liaison")["Appareil"]:
            identity = None                 # pas d'identité lue (« ERREUR », vide...)
        device = self.current_device
        if device is None:
            known = self.devices.find_serial(identity.serial) if identity else None
            if known is not None:
                device = known              # même oscilloscope : mis à jour
            else:
                default = self.devices.unique_name(identity.label if identity
                                                   else "Oscilloscope")
                name = self._ask_name(default)
                if not name:
                    return
                name = name.strip()
                if self.devices.get(name) is not None:
                    self._error(f"Le nom « {name} » est déjà dans la liste.")
                    return
                device = Device(name=name, link="")
        device.link, device.address, device.host = self._link_fields().values()
        if identity is not None:
            device.model, device.serial = identity.model, identity.serial
        self.devices.put(device)
        self._refresh_devices(select=device.name)
        self.save_settings()
        self._status(f"Appareil « {device.name} » enregistré ({device.where}).")

    def remove_device(self, *_):
        device = self.current_device
        if device is None:
            return
        self.devices.remove(device.name)
        self._refresh_devices(select=OTHER_DEVICE)
        self.save_settings()
        self._status(f"Appareil « {device.name} » retiré de la liste.")

    def _ask_name(self, default: str) -> str | None:
        """Nom d'un nouvel appareil (remplacé dans les tests)."""
        name, ok = QtWidgets.QInputDialog.getText(
            self.view, APP, "Nom de l'appareil :", text=default)
        return name if ok else None

    def _ask_choice(self, labels: list[str]) -> int | None:
        """Choix parmi plusieurs appareils trouvés (remplacé dans les tests)."""
        label, ok = QtWidgets.QInputDialog.getItem(
            self.view, APP, "Plusieurs oscilloscopes répondent :", labels, 0, False)
        return labels.index(label) if ok else None

    def _identified(self, idn: str, found: Found | None = None) -> str:
        """
        Identité lue (essai de liaison, surveillance, recherche) : reconnaît l'appareil de
        la liste par son numéro de série, le choisit et met à jour son adresse si elle a
        changé. Renvoie un message (vide si rien à dire).
        """
        identity = parse_idn(idn)
        known = self.devices.find_serial(identity.serial)
        current = self.current_device
        fields = self._link_fields()
        if found is not None:               # adresse trouvée par la recherche
            fields = dict(link=found.link,
                          address=found.address or fields["address"],
                          host=found.host or fields["host"])
        if known is None:
            if current is not None and not current.serial:
                current.model, current.serial = identity.model, identity.serial
                self.devices.put(current)   # première identification de l'appareil choisi
                self._refresh_devices()
                return ""
            if current is not None and identity.serial.upper() != "SIMULATION":
                return (f"Attention : l'oscilloscope joint ({identity.label}) n'est pas "
                        f"« {current.name} » ({current.model} {current.serial}).")
            if found is not None:
                self._fill_fields(fields, select=OTHER_DEVICE)
            return (f"{identity.label or idn} n'est pas dans la liste : « Enregistrer "
                    "dans la liste » pour le garder.") if identity.serial.upper() \
                != "SIMULATION" else ""
        changed = ((known.link, known.address if known.link == dpo7000.LINK_GPIB else 0,
                    known.host if known.link == dpo7000.LINK_LAN else "")
                   != (fields["link"],
                       fields["address"] if fields["link"] == dpo7000.LINK_GPIB else 0,
                       fields["host"] if fields["link"] == dpo7000.LINK_LAN else ""))
        old = known.where
        if changed:
            known.link, known.address, known.host = fields.values()
            self.devices.put(known)
        self._fill_fields(fields, select=known.name)
        if changed:
            self.save_settings()
            return f"« {known.name} » : adresse mise à jour ({old} -> {known.where})."
        return ""

    def _fill_fields(self, fields: dict, select: str):
        link = self.params.child("Liaison")
        self._refresh_devices(select=select)
        link["Type"] = fields["link"]
        link["Adresse GPIB"] = fields["address"]
        if fields["host"]:
            link["Adresse IP"] = fields["host"]

    # ------------------------------------------------------------ recherche
    def search_devices(self):
        """Cherche les oscilloscopes branchés (réseau VXI-11, GPIB), dans un fil à part."""
        if self.busy:
            return
        hosts = [d.host for d in self.devices if d.link == dpo7000.LINK_LAN and d.host]
        typed = self.params.child("Liaison")["Adresse IP"].strip()
        if typed and not typed.upper().startswith("TCPIP"):
            hosts.append(typed)
        self._search = self._make_search(sorted(set(hosts)))
        self._search.progress.connect(self._set_running_state)
        self._search.found.connect(self._on_search_found)
        self._search.finished.connect(self._on_search_finished)
        self._update_actions()
        self._search.start()

    def _make_search(self, hosts) -> SearchWorker:
        """Point d'entrée des tests (réseau simulé)."""
        return SearchWorker(hosts, self)

    def _on_search_found(self, results: list):
        if self._closed:
            return
        answered = [r for r in results if r.idn]
        if not answered:
            silent = [f"{r.where} : {r.error}" for r in results if r.link and r.error]
            self._error("Aucun oscilloscope n'a répondu.\n"
                        + ("\n".join(silent) + "\n" if silent else "")
                        + "Vérifiez le câble, l'adresse IP du PC (même sous-réseau que "
                          "l'oscilloscope), le serveur VXI-11 de l'oscilloscope et le "
                          "pare-feu du PC (réponses UDP du port 111). L'adresse peut aussi "
                          "être saisie à la main.")
            return
        index = 0
        if len(answered) > 1:
            labels = []
            for r in answered:
                identity = parse_idn(r.idn)
                known = self.devices.find_serial(identity.serial)
                labels.append(f"{known.name if known else identity.label} ({r.where})")
            index = self._ask_choice(labels)
            if index is None:
                return
        chosen = answered[index]
        self._set_state("Appareil", chosen.idn)
        message = self._identified(chosen.idn, chosen)
        self._status(message or f"Trouvé : {parse_idn(chosen.idn).label} ({chosen.where})",
                     0 if message else 8000)

    def _on_search_finished(self):
        self._search = None
        if not self._closed:
            self.view.stateLabel.setText("Arrêté")
            self._update_actions()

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
                             force_normal=watch["Forcer le mode NORMAL"],
                             follow_single=watch["Mode Single (ne jamais réarmer)"])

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
            return
        note = self._identified(identity)
        if mode != dpo7000.TRIGGER_NORMAL:
            note = f"Attention : déclenchement en mode {mode}. {note}"
        self._status(f"Liaison OK : {identity}. {note}".strip(), 0 if note else 8000)

    # ------------------------------------------------------------ surveillance
    @property
    def watching(self) -> bool:
        return self._worker is not None

    @property
    def busy(self) -> bool:
        """Une liaison est ouverte (une seule à la fois : voir DPO7000.close)."""
        return any(w is not None for w in (self._worker, self._snapshot, self._search,
                                           self._closing_browser))

    def toggle_watch(self):
        if self.watching:
            self.stop_watch()
        else:
            self.start_watch()

    def start_watch(self):
        if self.busy:
            return
        watch = self.watch_settings()
        try:
            watch.capture.validate()
        except InstrumentError as error:
            self._error(str(error))
            return
        self._set_session(self._new_session(watch.capture.to_dict()))
        self.view.image.clear_image("En attente d'un déclenchement...")
        self._worker = self._make_worker(watch)
        self._worker.connected.connect(self._on_connected)
        self._worker.armed.connect(self._on_armed)
        self._worker.waiting.connect(self._on_waiting)
        self._worker.mode_found.connect(self._on_mode_found)
        self._worker.method_found.connect(self._on_method_found)
        self._worker.captured.connect(self._on_captured)
        self._worker.failed.connect(self._on_failed)
        self._worker.stopped.connect(self._on_stopped)
        self._worker.finished.connect(self._on_worker_finished)
        self._set_state("Armement", "")
        self._set_running_state("Connexion...")
        self._update_actions()
        self._worker.start()

    def _make_worker(self, watch: WatchSettings, snapshot_only=False) -> WatchWorker:
        """Point d'entrée des tests (instrument simulé plus rapide)."""
        return WatchWorker(watch, self, snapshot_only=snapshot_only)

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
        if (self._snapshot is not None or self._search is not None
                or self._closing_browser is not None):
            return
        watch = self.watch_settings()
        try:
            watch.capture.validate()
        except InstrumentError as error:
            self._error(str(error))
            return
        if self.session is None or self.session.loaded:
            # séance rouverte pour l'annoter : la capture ouvre une nouvelle séance
            self._set_session(self._new_session(watch.capture.to_dict()))
        elif len(self.session) == 0:
            self.session.capture_settings = watch.capture.to_dict()
        self._snapshot = self._make_worker(watch, snapshot_only=True)
        self._snapshot.connected.connect(self._on_connected)
        self._snapshot.method_found.connect(self._on_method_found)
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
        note = self._identified(identity)
        if note:
            self._status(note, 0)
        if self.session is not None:
            self.session.instrument = identity
            device = self.current_device
            self.session.device = device.name if device else ""

    def _on_armed(self):
        count = len(self.session) if self.session else 0
        self._set_running_state(f"Armé, en attente d'un déclenchement ({count} image(s))")

    def _on_mode_found(self, follow: bool, forced: bool):
        """Mode reconnu au démarrage de la surveillance : qui arme l'oscilloscope."""
        if self._closed:
            return
        if follow and not forced:
            self._set_state("Armement", "Single de l'oscilloscope (pas de réarmement)")
            text = ("Mode Single de l'oscilloscope : TektroWizard ne réarme pas. Réarmez "
                    "avec Single après chaque capture.")
        elif follow:
            self._set_state("Armement", "Case « Mode Single » (pas de réarmement)")
            text = ("Case « Mode Single » : TektroWizard ne réarme pas. L'oscilloscope "
                    "n'est pas en Single : appuyez sur Single, sinon aucune acquisition "
                    "ne se termine et rien n'est capturé.")
        else:
            self._set_state("Armement", "TektroWizard (acquisition unique, réarmée)")
            text = ("TektroWizard arme l'oscilloscope à chaque capture. Pour garder la main "
                    "(Single) : cochez « Mode Single » ou appuyez sur Single avant "
                    "« Démarrer ».")
        self._status(text, 30000)

    def _on_waiting(self):
        count = len(self.session) if self.session else 0
        self._set_running_state("Mode Single : réarmez l'oscilloscope (Single) pour la "
                                f"capture suivante ({count} image(s))")

    def _on_method_found(self, method: str):
        """Méthode de capture de l'oscilloscope (avant sa première image)."""
        if self._closed:
            return
        self.capture_method = method
        if method == dpo7000.METHOD_HARDCOPY:
            self._status("Ancien firmware : capture par HARDCopy, écran entier en PNG "
                         "640 x 480 ; contenu, rendu et format de l'image sans effet.",
                         20000)

    def _on_captured(self, data: bytes, when, state=None, origin=""):
        if self._closed or self.session is None:
            return
        # extension d'après le contenu reçu (la simulation renvoie toujours du PNG)
        image_format = (dpo7000.image_format_of(data)
                        or self.session.capture_settings.get("image_format", "PNG"))
        extension = dpo7000.EXTENSIONS[image_format]
        try:
            meta = {"origine": origin} if origin else {}
            if self.capture_method:
                meta["methode_capture"] = self.capture_method
            if state is not None:
                meta["oscilloscope"] = state
            path = self.session.add(data, extension, when, **meta)
        except SessionError as error:
            self.stop_watch()
            self._error(f"La capture n'a pas pu être enregistrée.\n{error}")
            return
        manual = origin == ORIGIN_MANUAL
        capture = self.session.captures[-1]
        self._icons[capture["numero"]] = self._icon(data=data)
        if len(self.session) == 1:
            self.annotations.rebuild()          # titre : dossier de la séance créé
        self._fill_list(select=capture["numero"])
        self._set_state("Images de la séance", len(self.session))
        self._status(f"Capture{' immédiate' if manual else ''} n°{len(self.session)} à "
                     f"{when:%H:%M:%S} : {path.name}")

    def _on_refused(self, message: str):
        if not self._closed:
            self._error(message)

    def _on_failed(self, message: str):
        if not self._closed:
            self._error(message)

    def _on_stopped(self, count: int):
        if self._closed:
            return
        folder = self.session.folder if self.session and len(self.session) else None
        self._status(f"Surveillance arrêtée : {count} image(s)"
                     + (f" dans {folder}" if folder else "") + ".", 0)
        if self.capture_model.rowCount() == 0:
            self.view.image.clear_image()

    def _on_worker_finished(self):
        self._worker = None
        if not self._closed:
            self.view.stateLabel.setText("Arrêté")
            self._update_actions()

    def _set_running_state(self, text: str):
        self.view.stateLabel.setText(text)

    def _update_actions(self):
        v = self.view
        v.actionWatch.setText("Arrêter" if self.watching else "Démarrer")
        theme.set_action_icon(v.actionWatch, "stop" if self.watching else "play")
        idle = (self._snapshot is None and self._search is None
                and self._closing_browser is None)
        v.actionWatch.setEnabled(idle)
        v.actionSnapshot.setEnabled(idle)
        v.actionTestLink.setEnabled(not self.busy)
        v.actionSearch.setEnabled(not self.busy)
        v.actionOpenSession.setEnabled(not self.busy)
        v.actionFiles.setEnabled(not self.busy)
        self.params.child("Liaison").setOpts(enabled=not self.busy)
        self.params.child("Image").setOpts(enabled=not self.busy)

    # ------------------------------------------------------------ captures
    def _new_session(self, capture_settings: dict | None = None,
                     parameters=None) -> CaptureSession:
        """Nouvelle séance : paramètres clés (et valeurs courantes) de la séance affichée."""
        if parameters is None:
            parameters = self.session.parameters if self.session is not None else ()
        if capture_settings is None:
            capture_settings = self.capture_settings().to_dict()
        return CaptureSession(self.options["captures_dir"],
                              capture_settings=capture_settings, parameters=parameters)

    def _set_session(self, session: CaptureSession):
        self.annotations.flush()
        self.session = session
        self._icons.clear()
        self.annotations.set_session(session)
        self._fill_list()
        self._set_state("Images de la séance", len(session))
        if self.capture_model.rowCount() == 0:
            self.view.image.clear_image()

    def _icon(self, data: bytes | None = None, path=None) -> QtGui.QIcon:
        pixmap = QtGui.QPixmap()
        if data is not None:
            pixmap.loadFromData(data)
        elif path is not None:
            pixmap.load(str(path))
        if pixmap.isNull():
            return QtGui.QIcon()
        return QtGui.QIcon(pixmap.scaled(
            self.view.captureList.iconSize(), QtCore.Qt.AspectRatioMode.KeepAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation))

    def _item_text(self, capture: dict) -> str:
        """« 0003  14:12:05 », origine manuelle, paramètres renseignés."""
        when = str(capture.get("date", ""))
        time_text = when[11:19] if len(when) >= 19 else ""
        lines = [f"{capture.get('numero', 0):04d}  {time_text}"]
        if capture.get("origine") == ORIGIN_MANUAL:
            lines.append("manuelle")
        values = capture.get("parametres", {})
        shown = []
        for p in self.session.parameters:
            value = values.get(p.symbol, "")
            if value:
                shown.append(f"{p.symbol} = {value}" + (f" {p.unit}" if p.unit else ""))
        if shown:
            lines.append(" · ".join(shown))
        return "\n".join(lines)

    def _item_tip(self, capture: dict) -> str:
        path = str(self.session.path_of(capture))
        comment = capture.get("commentaire", "")
        return f"{comment}\n\n{path}" if comment else path

    def _fill_list(self, select: int | None = None):
        """
        Vignettes de la séance, dans l'ordre choisi (numéro ou paramètre clé) ; la capture
        select (sinon celle choisie, sinon la dernière) reste choisie.
        """
        view = self.view.captureList
        if select is None:
            current = view.currentIndex()
            select = current.data(NUMBER_ROLE) if current.isValid() else None
        self.capture_model.clear()
        if self.session is None:
            return
        target = None
        for capture in self.session.sorted_captures(self.annotations.sort_by):
            number = capture.get("numero", 0)
            if number not in self._icons:
                self._icons[number] = self._icon(path=self.session.path_of(capture))
            item = QtGui.QStandardItem(self._item_text(capture))
            item.setData(str(self.session.path_of(capture)), PATH_ROLE)
            item.setData(number, NUMBER_ROLE)
            item.setToolTip(self._item_tip(capture))
            item.setIcon(self._icons[number])
            self.capture_model.appendRow(item)
            if number == select:
                target = item
        if target is None and self.capture_model.rowCount():
            last = max(self.session.captures, key=lambda c: c.get("numero", 0))
            target = next(self.capture_model.item(row)
                          for row in range(self.capture_model.rowCount())
                          if self.capture_model.item(row).data(NUMBER_ROLE)
                          == last.get("numero"))
        if target is not None:
            view.setCurrentIndex(target.index())
            view.scrollTo(target.index())
        else:
            self.annotations.show_capture(None)

    def _refresh_item_texts(self):
        if self.session is None:
            return
        for row in range(self.capture_model.rowCount()):
            item = self.capture_model.item(row)
            capture = self.session.capture(item.data(NUMBER_ROLE))
            if capture is not None:
                item.setText(self._item_text(capture))
                item.setToolTip(self._item_tip(capture))

    def open_session(self, folder=None):
        """Rouvre une séance enregistrée (dossier, ou son index.json) pour l'annoter."""
        if self.busy:
            self._status("Arrêtez d'abord la surveillance.")
            return
        if folder is None:
            folder = self._ask_folder()
            if not folder:
                return
        try:
            session = CaptureSession.load(folder)
        except SessionError as error:
            self._error(str(error))
            return
        self._set_session(session)
        self._status(f"Séance {session.folder.name} : {len(session)} image(s).")

    # ------------------------------------------------------------ fichiers
    def browse_files(self):
        """
        Explorateur des fichiers de l'oscilloscope (lecture seule), hors surveillance :
        même liaison.
        """
        if self.busy or self._browser is not None:
            return
        dialog = FileBrowserDialog(self.view)
        start = self.options.get("remote_files_dir") or self.options["captures_dir"]
        self._browser = FileBrowser(dialog, self._file_opener(), start, self)
        self._browser.downloaded.connect(self._on_files_downloaded)
        dialog.finished.connect(self._on_browser_closed)
        self._prepare_browser(self._browser)
        self._browser.start()

    def _file_opener(self):
        """Ouvre une liaison neuve à chaque opération (remplacé dans les tests)."""
        link = self.params.child("Liaison")
        kind, address, host = link["Type"], link["Adresse GPIB"], link["Adresse IP"]
        return lambda: open_instrument(kind, address, host)

    def _prepare_browser(self, browser):
        """Point d'entrée des tests (dossier de rapatriement, messages)."""

    def _on_files_downloaded(self, paths: list):
        if self._browser is not None:
            self.options["remote_files_dir"] = self._browser.target_dir
        if paths:
            self._status(f"{len(paths)} fichier(s) rapatrié(s) dans "
                         f"{pathlib.Path(paths[0]).parent}")

    def _on_browser_closed(self, _result):
        browser, self._browser = self._browser, None
        if browser is None:
            return
        if browser.busy:
            # lecture pas finie (premier morceau d'un gros fichier : jusqu'à 2 min) :
            # pas d'autre liaison avant sa fin
            self._closing_browser = browser
            browser.disposed.connect(self._on_browser_disposed)
            self._status("Arrêt du rapatriement en cours...", 0)
            self._update_actions()
        browser.dispose()               # après la lecture en cours, s'il y en a une

    def _on_browser_disposed(self):
        self._closing_browser = None
        if not self._closed:
            self._status("Rapatriement arrêté.")
            self._update_actions()

    def _ask_folder(self) -> str:
        """Dossier de séance choisi (remplacé dans les tests)."""
        start = (str(self.session.folder.parent) if self.session is not None
                 else self.options["captures_dir"])
        return QtWidgets.QFileDialog.getExistingDirectory(
            self.view, "Ouvrir une séance", start)

    def _on_current_changed(self, current, _previous):
        if not current.isValid():
            self.annotations.show_capture(None)
            return
        self.annotations.show_capture(current.data(NUMBER_ROLE))
        pixmap = QtGui.QPixmap(current.data(PATH_ROLE))
        if pixmap.isNull():
            self.view.image.clear_image("Image illisible")
        else:
            self.view.image.set_image(pixmap)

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
        self.annotations.flush()
        if self.session is not None:            # paramètres clés de la prochaine fois
            self.options["key_parameters"] = [p.to_dict() for p in self.session.parameters]
        self.options["parameters"] = self._parameter_values()
        settings.save(self.settings_path, self.options)

    def _on_closing(self):
        self._closed = True
        if self._browser is not None:
            self._browser.dialog.reject()           # lecture en cours : arrêtée
        browser = self._closing_browser
        if browser is not None:
            # le fil ne doit pas être détruit en marche : attente de sa fin (au pire,
            # celle du premier morceau d'un gros fichier)
            browser.wait(dpo7000.DPO7000.FILE_FIRST_TIMEOUT_MS + 5000)
        for worker in (self._worker, self._snapshot, self._search):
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
