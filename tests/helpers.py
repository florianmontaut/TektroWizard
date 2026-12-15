"""Outils communs aux tests de l'interface (sans écran)."""
import time

from qtsocle import testing

from controller.main_controller import MainController
from controller.watcher import WatchWorker
from instrument.dpo7000 import SimulatedScope
from view.main_window import MainWindow


def make_controller(tmp_path, fast=True):
    """
    Contrôleur sur un dossier de données temporaire. Les boîtes de message sont
    remplacées par une liste (ctrl.errors) ; fast : oscilloscope simulé qui se déclenche
    toutes les quelques dizaines de millisecondes.
    """
    testing.get_app()
    ctrl = MainController(MainWindow(), tmp_path)
    ctrl.errors = []
    ctrl._error = ctrl.errors.append
    if fast:
        ctrl._make_worker = lambda watch, snapshot_only=False: WatchWorker(
            watch, ctrl, instrument=SimulatedScope(seed=1, delay=(0.02, 0.05)),
            snapshot_only=snapshot_only)
    return ctrl


def wait_for(condition, timeout=10.0):
    """Traite les événements Qt jusqu'à ce que condition() soit vraie."""
    end = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > end:
            raise TimeoutError("condition non atteinte")
        testing.process_events()
        time.sleep(0.01)


def dispose(ctrl):
    testing.dispose(ctrl.view)
