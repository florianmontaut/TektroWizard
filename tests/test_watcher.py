import datetime
import threading

from controller.watcher import WatchSettings, WatchWorker
from instrument.dpo7000 import CaptureSettings, SimulatedScope, image_format_of
from qtsocle import testing

FAST = (0.0, 0.01)


def run_worker(scope, cancel_after=None, snapshot_only=False, snapshot_after=None,
               **options):
    """Lance la boucle dans le fil courant ; renvoie (images, erreurs, nombre final)."""
    testing.get_app()
    options.setdefault("settle", 0.0)
    worker = WatchWorker(WatchSettings(link="Simulation", address=22,
                                       capture=CaptureSettings(), **options),
                         instrument=scope, snapshot_only=snapshot_only)
    images, errors, stopped = [], [], []
    states = run_worker.states = []
    origins = run_worker.origins = []
    worker.captured.connect(lambda data, when, state, origin: images.append((data, when)))
    worker.captured.connect(lambda data, when, state, origin: states.append(state))
    worker.captured.connect(lambda data, when, state, origin: origins.append(origin))
    worker.failed.connect(errors.append)
    modes = run_worker.modes = []
    worker.mode_found.connect(lambda follow, forced: modes.append((follow, forced)))
    worker.stopped.connect(stopped.append)
    if snapshot_after is not None:
        threading.Timer(snapshot_after, worker.request_snapshot).start()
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


def test_capture_immediate_seule():
    scope = SimulatedScope(delay=(3600.0, 3600.0))
    images, errors, stopped = run_worker(scope, snapshot_only=True)
    assert errors == [] and len(images) == 1 and stopped == [1]
    assert run_worker.origins == ["manuelle"]
    assert scope._fires_at is None              # oscilloscope ni armé ni modifié


def test_capture_immediate_pendant_la_surveillance():
    # aucun déclenchement : seule la capture demandée donne une image, puis on arrête
    scope = SimulatedScope(delay=(3600.0, 3600.0))
    images, errors, _ = run_worker(scope, snapshot_after=0.2, cancel_after=0.8)
    assert errors == [] and len(images) == 1
    assert run_worker.origins == ["manuelle"]


def test_captures_immediates_hors_nombre_maximal():
    scope = SimulatedScope(seed=0, delay=(0.3, 0.3))
    images, _, _ = run_worker(scope, max_count=1, snapshot_after=0.1)
    assert run_worker.origins == ["manuelle", "declenchement"]


def test_mode_single_suivi_sans_rearmement():
    """Single réglé sur l'oscilloscope : pas d'armement par l'utilitaire ; une image par
    réarmement fait sur l'appareil, puis attente."""
    scope = SimulatedScope(seed=0, delay=(0.05, 0.05), single=True, trigger_mode="AUTO")
    armed = []
    scope.arm = lambda: armed.append(True)             # l'utilitaire ne doit pas armer
    pressed = []

    def press():
        pressed.append(True)
        SimulatedScope.arm(scope)

    threading.Timer(0.1, press).start()
    threading.Timer(0.6, press).start()
    images, errors, stopped = run_worker(scope, cancel_after=1.2)
    assert errors == [] and armed == []               # mode AUTO accepté, rien d'armé
    assert len(pressed) == 2 and len(images) == 2 and stopped == [2]
    assert run_worker.origins == ["declenchement"] * 2


def test_mode_single_nombre_maximal():
    scope = SimulatedScope(seed=0, delay=(0.05, 0.05), single=True)
    scope.press_single()                               # déjà armé au démarrage
    images, errors, stopped = run_worker(scope, max_count=1)
    assert errors == [] and len(images) == 1 and stopped == [1]


def test_mode_reconnu_au_demarrage():
    run_worker(SimulatedScope(seed=0, delay=FAST), max_count=1)
    assert run_worker.modes == [(False, False)]                 # armé par l'utilitaire
    scope = SimulatedScope(seed=0, delay=(0.05, 0.05), single=True)
    scope.press_single()
    run_worker(scope, max_count=1)
    assert run_worker.modes == [(True, False)]                  # Single de l'appareil


def test_case_mode_single_jamais_de_rearmement():
    """Case cochée, oscilloscope pas en Single : suivi sans rien écrire."""
    scope = SimulatedScope(seed=0, delay=(0.05, 0.05), single=False)
    armed = []
    scope.arm = lambda: armed.append(True)             # l'utilitaire ne doit pas armer
    threading.Timer(0.1, lambda: SimulatedScope.arm(scope)).start()   # Single pressé
    images, errors, stopped = run_worker(scope, max_count=1, cancel_after=2.0,
                                         follow_single=True)
    assert errors == [] and armed == [] and len(images) == 1
    assert run_worker.modes == [(True, True)]
