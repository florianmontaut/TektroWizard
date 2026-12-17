# view/main_window.py
"""
Fenêtre principale : vignettes des captures à gauche, image sélectionnée au centre,
paramètres de liaison et de capture à droite.
"""
import pathlib

import pyqtgraph.parametertree as ptree
from PyQt6 import QtCore, QtGui, QtWidgets

from qtsocle import theme

THUMBNAIL = QtCore.QSize(160, 100)
ICONS = pathlib.Path(__file__).resolve().parent.parent / "ressources" / "icons"


class ImageView(QtWidgets.QLabel):
    """Image affichée en entier, mise à l'échelle de la zone en gardant ses proportions."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._pixmap = QtGui.QPixmap()
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(200, 150)
        self.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored,
                           QtWidgets.QSizePolicy.Policy.Ignored)
        self.clear_image()

    def set_image(self, pixmap: QtGui.QPixmap) -> None:
        self._pixmap = pixmap
        self._rescale()

    def clear_image(self, text: str = "Aucune capture") -> None:
        self._pixmap = QtGui.QPixmap()
        self.setPixmap(QtGui.QPixmap())
        self.setText(text)

    def has_image(self) -> bool:
        return not self._pixmap.isNull()

    def _rescale(self) -> None:
        if self._pixmap.isNull():
            return
        self.setPixmap(self._pixmap.scaled(
            self.size(), QtCore.Qt.AspectRatioMode.KeepAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale()


class MainWindow(QtWidgets.QMainWindow):
    # émis à la fermeture, avant la destruction : le contrôleur arrête la surveillance et
    # enregistre ses réglages
    closing = QtCore.pyqtSignal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle(QtWidgets.QApplication.applicationName())
        self.resize(1300, 800)
        self._build_actions()
        self._build_panels()

    def _build_actions(self):
        theme.add_icon_dir(ICONS)              # icônes propres (search), sans main.py aussi
        toolbar = self.addToolBar("Outils")
        toolbar.setMovable(False)
        toolbar.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

        def action(text, icon_name, tip, checkable=False):
            act = QtGui.QAction(text, self)
            act.setToolTip(tip)
            act.setCheckable(checkable)
            theme.set_action_icon(act, icon_name)
            toolbar.addAction(act)
            return act

        self.actionTestLink = action("Tester la liaison", "link",
                                     "Ouvre la liaison et lit l'identification de l'appareil")
        self.actionSearch = action("Rechercher", "search",
                                   "Cherche les oscilloscopes branchés (réseau, GPIB) et "
                                   "choisit celui qui répond")
        self.actionWatch = action("Démarrer", "play",
                                  "Capture l'écran de l'oscilloscope à chaque déclenchement")
        self.actionSnapshot = action("Capture immédiate", "import",
                                     "Capture l'écran de l'oscilloscope tel qu'il est (zoom, "
                                     "curseurs...), sans attendre de déclenchement (F5)")
        self.actionFiles = action("Fichiers de l'oscilloscope...", "table",
                                  "Parcourt les fichiers de l'oscilloscope et en rapatrie "
                                  "sur le PC (lecture seule)")
        toolbar.addSeparator()
        self.actionOpenSession = action("Ouvrir une séance...", "file",
                                        "Rouvre une séance enregistrée pour l'annoter "
                                        "(Ctrl+O)")
        self.actionOpenFolder = action("Ouvrir le dossier", "open",
                                       "Ouvre le dossier des captures de la séance")
        self.actionCopy = action("Copier", "export",
                                 "Copie l'image affichée dans le presse-papiers")
        toolbar.addSeparator()
        self.actionOptions = action("Options...", "settings", "Options de l'application")
        self.actionDark = action("Thème sombre", "moon", "Thème sombre", checkable=True)
        self.actionCopy.setShortcut(QtGui.QKeySequence.StandardKey.Copy)
        self.actionSnapshot.setShortcut(QtGui.QKeySequence("F5"))
        self.actionOpenSession.setShortcut(QtGui.QKeySequence.StandardKey.Open)

    def _build_panels(self):
        self.captureList = QtWidgets.QListView()
        self.captureList.setViewMode(QtWidgets.QListView.ViewMode.IconMode)
        self.captureList.setFlow(QtWidgets.QListView.Flow.TopToBottom)
        self.captureList.setWrapping(False)
        self.captureList.setIconSize(THUMBNAIL)
        self.captureList.setSpacing(4)
        self.captureList.setResizeMode(QtWidgets.QListView.ResizeMode.Adjust)
        self.captureList.setMovement(QtWidgets.QListView.Movement.Static)
        self.captureList.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)

        # annotations (séance, capture choisie), sous les vignettes
        self.annotations = ptree.ParameterTree()
        self.annotations.setHeaderHidden(True)
        self.leftSplitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self.leftSplitter.addWidget(self.captureList)
        self.leftSplitter.addWidget(self.annotations)
        self.leftSplitter.setSizes([380, 320])

        self.image = ImageView()
        self.parameters = ptree.ParameterTree()
        self.parameters.setHeaderHidden(True)

        splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        for widget in (self.leftSplitter, self.image, self.parameters):
            splitter.addWidget(widget)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([300, 650, 360])
        self.setCentralWidget(splitter)

        self.stateLabel = QtWidgets.QLabel("Arrêté")
        self.statusBar().addPermanentWidget(self.stateLabel)

    def refresh_theme(self):
        """À rappeler après theme.apply() (rien de spécifique pour l'instant)."""

    def closeEvent(self, event):
        self.closing.emit()
        super().closeEvent(event)
