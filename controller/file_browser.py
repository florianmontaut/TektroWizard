# controller/file_browser.py
"""
Explorateur des fichiers de l'oscilloscope, en lecture seule : liste d'un dossier,
navigation, rapatriement de fichiers vers le PC. Chaque opération ouvre la liaison dans un
fil à part (FilesTask), relève le dossier courant de l'oscilloscope, fait son travail et
rétablit ce dossier avant de refermer : rien ne reste changé sur l'appareil.
"""
import pathlib
import threading

from PyQt6 import QtCore, QtGui, QtWidgets

from instrument import remote_files
from instrument.dpo7000 import InstrumentError, ReadCancelled
from instrument.remote_files import RemoteFiles

IS_DIR_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1
PART = ".part"                  # fichier en cours de rapatriement, renommé à la fin
# extensions dont un fichier vide donnerait une icône fausse (raccourcis, icônes)
NO_SAMPLE = {".lnk", ".url", ".ico", ".cur", ".ani", ".pif", ".scf"}


class FileIcons:
    """
    Icônes de l'explorateur du système (Windows : celles de l'Explorateur) selon
    l'extension. Le fichier distant n'existe pas sur le PC : un fichier vide de même
    extension est créé une fois dans un dossier temporaire, effacé avec l'objet.
    """

    def __init__(self):
        self._provider = QtWidgets.QFileIconProvider()
        self._folder = self._provider.icon(QtWidgets.QFileIconProvider.IconType.Folder)
        self._file = self._provider.icon(QtWidgets.QFileIconProvider.IconType.File)
        self._dir = QtCore.QTemporaryDir()
        self._cache: dict[str, QtGui.QIcon] = {}

    def icon(self, name: str, is_dir) -> QtGui.QIcon:
        if is_dir:
            return self._folder
        suffix = pathlib.PurePosixPath(name).suffix.lower()
        if is_dir is None or not suffix or suffix in NO_SAMPLE or not self._dir.isValid():
            return self._file
        if suffix not in self._cache:
            sample = pathlib.Path(self._dir.path()) / f"exemple{suffix}"
            try:
                sample.touch()
                icon = self._provider.icon(QtCore.QFileInfo(str(sample)))
            except OSError:
                icon = QtGui.QIcon()
            self._cache[suffix] = self._file if icon.isNull() else icon
        return self._cache[suffix]


def size_text(count: int) -> str:
    if count < 1e6:
        return f"{count / 1e3:.0f} ko"
    return f"{count / 1e6:.1f} Mo"


class FilesTask(QtCore.QThread):
    """job(files: RemoteFiles, progress, cancelled) -> résultat, liaison ouverte."""

    done = QtCore.pyqtSignal(object)
    failed = QtCore.pyqtSignal(str)
    progress = QtCore.pyqtSignal(str)

    def __init__(self, opener, job, parent=None):
        super().__init__(parent)
        self._opener = opener
        self._job = job
        self._cancel = threading.Event()

    def cancel(self) -> None:
        self._cancel.set()

    def run(self):
        try:
            instrument = self._opener()
            with instrument:
                files = RemoteFiles(instrument)
                files.open()
                try:
                    result = self._job(files, self.progress.emit, self._cancel.is_set)
                finally:
                    files.close()
            self.done.emit(result)
        except InstrumentError as error:
            self.failed.emit(str(error))
        except Exception as error:      # erreur imprévue : affichée, pas avalée
            self.failed.emit(f"{type(error).__name__} : {error}")


def unique_path(folder: pathlib.Path, name: str) -> pathlib.Path:
    """Chemin libre dans folder : « nom (2).ext »... si le fichier existe déjà."""
    path = folder / name
    number = 2
    while path.exists():
        path = folder / f"{pathlib.Path(name).stem} ({number}){pathlib.Path(name).suffix}"
        number += 1
    return path


class FileBrowser(QtCore.QObject):
    """Relie la fenêtre (view.file_browser) et les fichiers de l'oscilloscope."""

    downloaded = QtCore.pyqtSignal(list)        # chemins écrits sur le PC
    disposed = QtCore.pyqtSignal()              # tâche finie, explorateur détruit

    def __init__(self, dialog, opener, target_dir: str, parent=None):
        super().__init__(parent)
        self.dialog = dialog
        self.opener = opener
        self.target_dir = target_dir            # dernier dossier de rapatriement
        self.folder = remote_files.ROOT
        self.navigable = True
        self.entries: list = []
        self._task: FilesTask | None = None
        self._dispose_when_idle = False
        self.icons = FileIcons()
        self.errors_to = None                   # tests : liste au lieu d'une boîte

        # modèle parenté à sa vue : détruit avec elle
        self.model = QtGui.QStandardItemModel(dialog.table)
        self.model.setHorizontalHeaderLabels(["Nom", "Type"])
        dialog.table.setModel(self.model)
        header = dialog.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeMode.ResizeToContents)
        dialog.goButton.clicked.connect(self.go_typed)
        dialog.address.returnPressed.connect(self.go_typed)
        dialog.upButton.clicked.connect(self.go_up)
        dialog.refreshButton.clicked.connect(self.refresh)
        dialog.downloadButton.clicked.connect(self.download)
        dialog.cancelButton.clicked.connect(self.cancel)
        dialog.table.doubleClicked.connect(self._on_double_clicked)
        dialog.finished.connect(self._on_finished)

    # ------------------------------------------------------------ actions
    def start(self) -> None:
        """Ouvre la fenêtre et liste le dossier courant de l'oscilloscope."""
        self.dialog.open()
        self._list(None)

    def refresh(self) -> None:
        self._list(self.folder)

    def go_up(self) -> None:
        if self.navigable:
            self._list(remote_files.parent(self.folder))

    def go_typed(self) -> None:
        text = self.dialog.address.text().strip()
        if not text:
            return
        if self.navigable:
            self._list(text)
        else:
            self._download([remote_files.normalize(text)])

    def navigate(self, name: str) -> None:
        self._list(remote_files.join(self.folder, name))

    def download(self) -> None:
        """Fichiers choisis ; sans choix (TDS), le chemin saisi."""
        rows = sorted({i.row() for i in self.dialog.table.selectionModel().selectedRows()})
        names = [self.entries[r].name for r in rows if self.entries[r].is_dir is not True]
        if names:
            self._download([remote_files.join(self.folder, n) for n in names])
            return
        typed = self.dialog.address.text().strip()
        if not self.navigable and typed and remote_files.normalize(typed) != self.folder:
            self._download([remote_files.normalize(typed)])
            return
        self._error("Choisissez un ou plusieurs fichiers (les dossiers ne se rapatrient "
                    "pas)." if self.navigable else
                    "Saisissez le chemin complet du fichier, par exemple "
                    "C:/TekScope/reglage.set, puis « Rapatrier vers... ».")

    # ------------------------------------------------------------ liste
    def _list(self, folder) -> None:
        def job(files: RemoteFiles, progress, cancelled):
            progress("Lecture du dossier...")
            entries = files.list(folder)
            return files.navigable, files.folder, entries
        self._run(job, self._on_listed)

    def _on_listed(self, result) -> None:
        self.navigable, self.folder, self.entries = result
        d = self.dialog
        d.upButton.setVisible(self.navigable)
        d.refreshButton.setVisible(True)
        if self.navigable:
            d.addressLabel.setText("Dossier :")
            d.address.setText(self.folder)
            d.note.setText("Double-clic sur un dossier pour l'ouvrir. Lecture seule : rien "
                           "n'est modifié sur l'oscilloscope.")
        else:
            d.addressLabel.setText("Fichier :")
            d.address.setText(self.folder)
            d.note.setText("Cet oscilloscope ne permet pas de parcourir ses dossiers : "
                           "seule la racine est listée. Saisissez le chemin complet d'un "
                           "fichier (par exemple C:/TekScope/reglage.set) puis « Rapatrier "
                           "vers... ».")
        self.model.removeRows(0, self.model.rowCount())
        for entry in self.entries:
            kind = {True: "Dossier", False: "Fichier", None: "?"}[entry.is_dir]
            name = QtGui.QStandardItem(self.icons.icon(entry.name, entry.is_dir),
                                       entry.name)
            name.setData(entry.is_dir, IS_DIR_ROLE)
            self.model.appendRow([name, QtGui.QStandardItem(kind)])
        d.table.resizeColumnToContents(0)
        folders = sum(1 for e in self.entries if e.is_dir)
        d.statusLabel.setText(f"{folders} dossier(s), {len(self.entries) - folders} "
                              "fichier(s)" if self.navigable
                              else f"{len(self.entries)} élément(s) à la racine")

    def _on_double_clicked(self, index) -> None:
        entry = self.entries[index.row()]
        if entry.is_dir:
            self.navigate(entry.name)
        elif entry.is_dir is False:
            self._download([remote_files.join(self.folder, entry.name)])

    # ------------------------------------------------------------ rapatriement
    def _download(self, paths: list) -> None:
        target = self._ask_target()
        if not target:
            return
        self.target_dir = target
        folder = pathlib.Path(target)

        def job(files: RemoteFiles, progress, cancelled):
            written, failed = [], []
            for number, path in enumerate(paths, 1):
                if cancelled():
                    break
                name = remote_files.name_of(path)
                head = f"Rapatriement {number}/{len(paths)} : {name}"
                progress(f"{head}... (attente de l'oscilloscope)")

                def show(count, seconds, head=head):
                    rate = f", {count / 1e6 / seconds:.1f} Mo/s" if seconds > 0.5 else ""
                    progress(f"{head} : {size_text(count)} reçus en {seconds:.0f} s{rate}")
                part = unique_path(folder, name + PART)
                try:
                    with open(part, "wb") as output:
                        files.read_to(path, output.write, show, cancelled)
                except ReadCancelled as error:
                    part.unlink(missing_ok=True)
                    failed.append(str(error))
                    break
                except (InstrumentError, OSError) as error:
                    part.unlink(missing_ok=True)
                    failed.append(f"{path} : {error}")
                    continue
                local = unique_path(folder, name)
                part.rename(local)
                written.append(local)
            return written, failed
        self._run(job, self._on_downloaded, cancellable=True)

    def _on_downloaded(self, result) -> None:
        written, failed = result
        total = sum(p.stat().st_size for p in written)
        self.dialog.statusLabel.setText(
            f"{len(written)} fichier(s) rapatrié(s) ({size_text(total)}) dans "
            f"{self.target_dir}")
        if failed:
            self._error("Fichiers non rapatriés :\n" + "\n".join(failed))
        self.downloaded.emit([str(p) for p in written])

    def _ask_target(self) -> str:
        """Dossier du PC où rapatrier (remplacé dans les tests)."""
        return QtWidgets.QFileDialog.getExistingDirectory(
            self.dialog, "Rapatrier vers", self.target_dir)

    # ------------------------------------------------------------ tâches
    def cancel(self) -> None:
        """Rapatriement arrêté après le morceau en cours (1 Mo)."""
        if self._task is not None:
            self._task.cancel()
            self.dialog.statusLabel.setText("Arrêt demandé...")

    def _run(self, job, on_done, cancellable: bool = False) -> None:
        if self._task is not None:
            return
        self._task = FilesTask(self.opener, job, self)
        self._task.progress.connect(self.dialog.statusLabel.setText)
        self._task.done.connect(on_done)
        self._task.failed.connect(self._on_failed)
        self._task.finished.connect(self._on_task_finished)
        self.dialog.set_busy(True, cancellable)
        self._task.start()

    def _on_failed(self, message: str) -> None:
        self.dialog.statusLabel.setText("Échec.")
        self._error(message)

    def _on_task_finished(self) -> None:
        if self._task is not None:
            self._task.deleteLater()
        self._task = None
        self.dialog.set_busy(False)
        if self._dispose_when_idle:
            self.dispose()

    @property
    def busy(self) -> bool:
        return self._task is not None

    def _on_finished(self, _result) -> None:
        """Fenêtre fermée : une lecture en cours s'arrête après le morceau en cours."""
        if self._task is not None:
            self._task.cancel()

    def dispose(self) -> None:
        """Fenêtre et explorateur détruits, une fois la tâche en cours terminée."""
        if self._task is not None:
            self._dispose_when_idle = True
            return
        self._dispose_when_idle = False
        self.disposed.emit()
        self.dialog.deleteLater()
        self.deleteLater()

    def wait(self, timeout_ms: int) -> None:
        """Fermeture de l'application : la tâche en cours doit finir avant."""
        if self._task is not None:
            self._task.cancel()
            self._task.wait(timeout_ms)

    def _error(self, text: str) -> None:
        """
        Message d'erreur, sauf fenêtre déjà fermée : la boîte aurait la fenêtre pour
        parent, et sa boucle d'attente laisserait passer la fin de la tâche, donc dispose
        (deleteLater) : fenêtre et explorateur détruits sous la boîte encore ouverte,
        plantage (18/12/2026, fermeture pendant un rapatriement).
        """
        if self._dispose_when_idle:
            return
        if self.errors_to is not None:
            self.errors_to.append(text)
            return
        QtWidgets.QMessageBox.warning(self.dialog, self.dialog.windowTitle(), text)
