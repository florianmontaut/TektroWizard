# view/file_browser.py
"""
Fenêtre de l'explorateur des fichiers de l'oscilloscope (lecture seule) : adresse, liste
du dossier (nom, type), rapatriement vers le PC. Sans logique : voir
controller/file_browser.py.
"""
from PyQt6 import QtCore, QtWidgets


class FileBrowserDialog(QtWidgets.QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Fichiers de l'oscilloscope (lecture seule)")
        self.setModal(True)
        self.resize(640, 520)

        self.addressLabel = QtWidgets.QLabel("Dossier :")
        self.address = QtWidgets.QLineEdit()
        self.address.setToolTip("Chemin sur l'oscilloscope (Entrée pour y aller)")
        self.goButton = QtWidgets.QPushButton("Aller")
        self.upButton = QtWidgets.QPushButton("Dossier parent")
        self.refreshButton = QtWidgets.QPushButton("Actualiser")
        top = QtWidgets.QHBoxLayout()
        for widget in (self.addressLabel, self.address, self.goButton, self.upButton,
                       self.refreshButton):
            top.addWidget(widget)

        self.table = QtWidgets.QTableView()
        self.table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setStretchLastSection(True)

        self.note = QtWidgets.QLabel()
        self.note.setWordWrap(True)
        self.statusLabel = QtWidgets.QLabel()
        self.statusLabel.setWordWrap(True)
        self.downloadButton = QtWidgets.QPushButton("Rapatrier vers...")
        self.downloadButton.setToolTip("Copie les fichiers choisis sur le PC (rien n'est "
                                       "modifié sur l'oscilloscope)")
        self.cancelButton = QtWidgets.QPushButton("Annuler")
        self.cancelButton.setToolTip("Arrête le rapatriement (après le morceau en cours)")
        self.cancelButton.setVisible(False)
        self.closeButton = QtWidgets.QPushButton("Fermer")
        bottom = QtWidgets.QHBoxLayout()
        bottom.addWidget(self.statusLabel, 1)
        bottom.addWidget(self.cancelButton)
        bottom.addWidget(self.downloadButton)
        bottom.addWidget(self.closeButton)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.note)
        layout.addWidget(self.table, 1)
        layout.addLayout(bottom)
        self.closeButton.clicked.connect(self.reject)
        self.goButton.setDefault(False)
        self.goButton.setAutoDefault(False)
        self.downloadButton.setAutoDefault(False)
        self.cancelButton.setAutoDefault(False)

    def set_busy(self, busy: bool, cancellable: bool = False) -> None:
        """Pendant une opération : commandes grisées, « Annuler » si elle s'arrête."""
        self.cancelButton.setVisible(busy and cancellable)
        for widget in (self.address, self.goButton, self.upButton, self.refreshButton,
                       self.table, self.downloadButton):
            widget.setEnabled(not busy)
        self.cancelButton.setEnabled(True)
        self.setCursor(QtCore.Qt.CursorShape.BusyCursor if busy
                       else QtCore.Qt.CursorShape.ArrowCursor)
