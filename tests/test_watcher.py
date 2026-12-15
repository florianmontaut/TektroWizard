import datetime
import threading

from controller.watcher import WatchSettings, WatchWorker
from instrument.dpo7000 import CaptureSettings, SimulatedScope, image_format_of
from qtsocle import testing

FAST = (0.0, 0.01)


def run_worker(scope, cancel_after=None, **options):
    """Lance la boucle dans le fil courant ; renvoie (images, erreurs, nombre final)."""
    testing.get_app()
    options.setdefault("settle", 0.0)
    worker = WatchWorker(WatchSettings(link="Simulation", address=22,
                                       capture=CaptureSettings(), **options),
                         instrument=scope)
    images, errors, stopped = [], [], []
    states = run_worker.states = []
    worker.captured.connect(lambda data, when, state: images.append((data, when)))
    worker.captured.connect(lambda data, when, state: states.append(state))
    worker.failed.connect(errors.append)
    worker.stopped.connect(stopped.append)
    if cancel_after is not None:
        threading.Timer(cancel_after, worker.cancel).start()
    worker.run()
    return images, errors, stopped


def test_arret_apres_le_nombre_maximal():
    images, errors, stopped = run_worker(SimulatedScope(seed=0, delay=FAST), max_count=3)
    assert errors == []
    assert stopped == [3]
    assert len(images) == 3
    data, when = images[0]
    assert image_format_of(data) == "PNG"
    assert isinstance(when, datetime.datetime)


def test_mode_auto_refuse():
    scope = SimulatedScope(delay=FAST, trigger_mode="AUTO")
    images, errors, stopped = run_worker(scope, max_count=1)
    assert images == [] and stopped == [0]
    assert "NORMAL" in errors[0]


def test_mode_auto_force_en_normal():
    scope = SimulatedScope(delay=FAST, trigger_mode="AUTO")
    images, errors, _ = run_worker(scope, max_count=1, force_normal=True)
    assert errors == [] and len(images) == 1
    assert scope.mode == "NORMAL"


def test_arret_pendant_l_attente():
    # aucun déclenchement avant une heure : seule l'annulation termine la boucle
    scope = SimulatedScope(delay=(3600.0, 3600.0))
    images, errors, stopped = run_worker(scope, cancel_after=0.3)
    assert images == [] and errors == [] and stopped == [0]
    assert scope._fires_at is None          # désarmé puis restauré


def test_intervalle_minimal():
    scope = SimulatedScope(seed=0, delay=(0.0, 0.0))
    images, _, _ = run_worker(scope, max_count=3, min_interval=0.2)
    times = [when for _, when in images]
    assert all((b - a).total_seconds() >= 0.19 for a, b in zip(times, times[1:]))


def test_reglages_lus_a_chaque_capture():
    run_worker(SimulatedScope(seed=0, delay=FAST), max_count=2)
    assert len(run_worker.states) == 2
    assert run_worker.states[0]["channels"]["CH1"]["displayed"] is True
    run_worker(SimulatedScope(seed=0, delay=FAST), max_count=1, read_state=False)
    assert run_worker.states == [None]
