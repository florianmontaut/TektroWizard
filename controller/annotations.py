# controller/annotations.py
"""
Annotations de la séance affichée (arbre sous les vignettes) :

    Séance        commentaire, tri des vignettes, paramètres clés (symbole, unité,
                  valeur courante ; « Ajouter un paramètre », menu « Remove » du groupe)
    Capture n°x   commentaire et valeur de chaque paramètre pour la capture choisie

Les modifications vont aussitôt dans la séance (CaptureSession) ; index.json est réécrit
peu après la dernière frappe (SAVE_DELAY_MS), et à tout changement de séance ou à la
fermeture (flush). Ajouts et retraits reconstruisent l'arbre au tour suivant de la boucle
d'événements (jamais pendant son propre signal).
"""
from __future__ import annotations

from pyqtgraph.parametertree import Parameter
from PyQt6 import QtCore

from model.capture_session import CaptureSession, SessionError

SORT_NUMBER = "Numéro"
SAVE_DELAY_MS = 500
PARAMS_GROUP = "Paramètres clés"


def parameter_title(symbol: str, unit: str, value: str = "") -> str:
    head = f"{symbol} ({unit})" if unit else symbol
    return f"{head} = {value}" if value else head


class Annotations(QtCore.QObject):

    changed = QtCore.pyqtSignal()       # libellés des vignettes à refaire
    sort_changed = QtCore.pyqtSignal()  # ordre des vignettes à refaire
    refused = QtCore.pyqtSignal(str)    # modification refusée (symbole vide, en double...)

    def __init__(self, tree, parent=None):
        super().__init__(parent)
        self.tree = tree
        self.session: CaptureSession | None = None
        self.number: int | None = None          # capture choisie
        self.sort_by = SORT_NUMBER
        self._loading = False
        self._save_timer = QtCore.QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(SAVE_DELAY_MS)
        self._save_timer.timeout.connect(self.flush)
        self.params = Parameter.create(name="Annotations", type="group", children=[])
        self.params.sigTreeStateChanged.connect(self._tree_changed)
        tree.setParameters(self.params, showTop=False)
        self.rebuild()

    # ------------------------------------------------------------ séance
    def set_session(self, session: CaptureSession | None):
        self.flush()
        self.session = session
        self.number = None
        if session is None or self.sort_by not in self.sort_choices():
            self.sort_by = SORT_NUMBER
        self.rebuild()

    def show_capture(self, number: int | None):
        """Capture choisie dans la liste (None : aucune)."""
        if number == self.number:
            return
        self.number = number
        self._fill_capture()

    def sort_choices(self) -> list[str]:
        return [SORT_NUMBER] + ([p.symbol for p in self.session.parameters]
                                if self.session else [])

    def flush(self):
        """Écrit index.json maintenant s'il reste des modifications."""
        self._save_timer.stop()
        if self.session is not None and getattr(self, "_dirty", False):
            self._dirty = False
            try:
                self.session.save_index(missing_ok=True)
            except SessionError as error:
                self._refuse(str(error))

    def _touch(self):
        self._dirty = True
        self._save_timer.start()
        self.changed.emit()

    # ------------------------------------------------------------ arbre
    def rebuild(self, expand: str | None = None):
        """Arbre refait ; expand : symbole du paramètre à montrer ouvert (nouveau)."""
        self._loading = True
        try:
            self.params.clearChildren()
            session = self.session
            folder = session.folder.name if session else ""
            saved = session is not None and session.folder.is_dir()
            title = f"Séance {folder}" if saved else "Séance (pas encore enregistrée)"
            parameters = session.parameters if session else []
            self.params.addChild(dict(name="Séance", title=title, type="group", children=[
                dict(name="Commentaire", type="text",
                     value=session.comment if session else "",
                     tip="Objet de la séance (série d'essais, montage...)"),
                dict(name="Trier par", type="list", limits=self.sort_choices(),
                     value=self.sort_by,
                     tip="Ordre des vignettes : numéro, ou valeur d'un paramètre clé"),
                dict(name=PARAMS_GROUP, type="group", addText="Ajouter un paramètre",
                     tip="Grandeurs qui identifient les captures (Ve, Pout...). Valeur "
                         "courante : donnée aux captures suivantes", children=[
                         self._parameter_group(i, p, p.symbol == expand)
                         for i, p in enumerate(parameters)]),
            ]))
            self.params.addChild(dict(name="Capture", type="group", visible=False,
                                      children=[]))
            self.params.child("Séance").setOpts(enabled=session is not None)
            # groupe recréé à chaque fois : bouton rebranché
            self.params.child("Séance", PARAMS_GROUP).sigAddNew.connect(self.add_parameter)
        finally:
            self._loading = False
        self._fill_capture()

    @staticmethod
    def _parameter_group(index: int, p, expanded: bool = False) -> dict:
        return dict(name=f"k{index}", title=parameter_title(p.symbol, p.unit, p.value),
                    type="group", removable=True, expanded=expanded, children=[
                        dict(name="Symbole", type="str", value=p.symbol),
                        dict(name="Unité", type="str", value=p.unit),
                        dict(name="Valeur courante", type="str", value=p.value,
                             tip="Valeur donnée aux captures suivantes"),
                    ])

    def _rebuild_expanded(self):
        self.rebuild(expand=getattr(self, "_expand", None))
        self._expand = None

    def _retitle(self):
        """Titres et choix de tri après un renommage ou une valeur (arbre gardé ouvert)."""
        if self.session is None:
            return
        self._loading = True
        try:
            keys = self.params.child("Séance", PARAMS_GROUP)
            capture = self.params.child("Capture")
            for index, p in enumerate(self.session.parameters):
                if f"k{index}" in keys.names:
                    keys.child(f"k{index}").setOpts(
                        title=parameter_title(p.symbol, p.unit, p.value))
                if f"v{index}" in capture.names:
                    capture.child(f"v{index}").setOpts(title=parameter_title(p.symbol, p.unit))
            sort = self.params.child("Séance", "Trier par")
            sort.setLimits(self.sort_choices())
            sort.setValue(self.sort_by)
        finally:
            self._loading = False

    def _fill_capture(self):
        group = self.params.child("Capture")
        session = self.session
        capture = session.capture(self.number) if session and self.number else None
        self._loading = True
        try:
            group.clearChildren()
            group.setOpts(visible=capture is not None)
            if capture is None:
                return
            group.setOpts(title=f"Capture n°{capture['numero']}")
            group.addChild(dict(name="Commentaire", type="text",
                                value=capture.get("commentaire", "")))
            values = capture.get("parametres", {})
            for index, p in enumerate(session.parameters):
                group.addChild(dict(name=f"v{index}",
                                    title=parameter_title(p.symbol, p.unit),
                                    type="str", value=values.get(p.symbol, "")))
        finally:
            self._loading = False

    # ------------------------------------------------------------ modifications
    def add_parameter(self, *_, symbol: str = "", unit: str = "", value: str = ""):
        """« Ajouter un paramètre » (symbole proposé P1, P2... ; donnés pour les tests)."""
        if self.session is None:
            return
        try:
            added = self.session.add_parameter(symbol or self.session.unique_symbol(),
                                               unit, value)
        except SessionError as error:
            self._refuse(str(error))
            return
        self._expand = added.symbol
        self._later(self._rebuild_expanded)
        self.changed.emit()

    def remove_parameter(self, symbol: str):
        if self.session is None:
            return
        self.session.remove_parameter(symbol)
        if self.sort_by == symbol:
            self.sort_by = SORT_NUMBER
            self.sort_changed.emit()
        self._structure_changed()

    def edit_parameter(self, symbol: str, **changes):
        """Symbole, unité ou valeur courante (new_symbol=, unit=, value=)."""
        try:
            self.session.edit_parameter(symbol, **changes)
        except SessionError as error:
            self._refuse(str(error))
            self._later(self.rebuild)               # valeur refusée : arbre rétabli
            return
        if self.sort_by == symbol and changes.get("new_symbol"):
            self.sort_by = changes["new_symbol"].strip()
        self._later(self._retitle)
        self.changed.emit()

    def set_capture_value(self, symbol: str, value: str):
        if self.session is None or self.number is None:
            return
        self.session.set_capture(self.number, values={symbol: value}, save=False)
        self._touch()
        if self.sort_by == symbol:
            self.sort_changed.emit()

    def set_capture_comment(self, comment: str):
        if self.session is None or self.number is None:
            return
        self.session.set_capture(self.number, comment=comment, save=False)
        self._touch()

    def set_session_comment(self, comment: str):
        if self.session is None:
            return
        self.session.set_comment(comment, save=False)
        self._touch()

    def set_sort(self, symbol: str):
        self.sort_by = symbol if symbol in self.sort_choices() else SORT_NUMBER
        self.sort_changed.emit()

    def _structure_changed(self):
        self._later(self.rebuild)
        self.changed.emit()

    def _refuse(self, message: str):
        self.refused.emit(message)

    def _later(self, function):
        QtCore.QTimer.singleShot(0, function)

    def _tree_changed(self, _root, changes):
        if self._loading or self.session is None:
            return
        session_group = self.params.child("Séance")
        keys = session_group.child(PARAMS_GROUP)
        capture = self.params.child("Capture")
        for param, change, data in changes:
            if change == "childRemoved" and param is keys:
                index = int(data.name()[1:])
                if index < len(self.session.parameters):
                    self.remove_parameter(self.session.parameters[index].symbol)
                return
            if change != "value":
                continue
            parent = param.parent()
            if param is session_group.child("Commentaire"):
                self.set_session_comment(data)
            elif param is session_group.child("Trier par"):
                self.set_sort(data)
            elif parent is not None and parent.parent() is keys:
                index = int(parent.name()[1:])
                if index >= len(self.session.parameters):
                    continue
                symbol = self.session.parameters[index].symbol
                field = {"Symbole": "new_symbol", "Unité": "unit",
                         "Valeur courante": "value"}[param.name()]
                self.edit_parameter(symbol, **{field: data})
            elif parent is capture:
                if param.name() == "Commentaire":
                    self.set_capture_comment(data)
                else:
                    index = int(param.name()[1:])
                    if index < len(self.session.parameters):
                        self.set_capture_value(self.session.parameters[index].symbol, data)
