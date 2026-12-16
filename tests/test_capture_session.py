import datetime
import json

import pytest

from model.capture_session import INDEX, CaptureSession, SessionError

START = datetime.datetime(2026, 12, 15, 14, 30, 12)


def test_dossier_cree_a_la_premiere_image(tmp_path):
    session = CaptureSession(tmp_path, "DPO", {"image_format": "PNG"}, started=START)
    assert session.folder == tmp_path / "2026-12-15_143012"
    assert not session.folder.exists()
    when = START.replace(second=17, microsecond=482000)
    path = session.add(b"abc", ".png", when)
    assert path.name == "0001_14h30m17.482s.png"
    assert path.read_bytes() == b"abc"
    session.add(b"de", ".png", when)
    index = json.loads((session.folder / INDEX).read_text(encoding="utf-8"))
    assert index["appareil"] == "DPO"
    assert index["reglages"] == {"image_format": "PNG"}
    assert [c["fichier"] for c in index["captures"]] == ["0001_14h30m17.482s.png",
                                                         "0002_14h30m17.482s.png"]
    assert len(session) == 2


def test_ecriture_impossible(tmp_path):
    blocker = tmp_path / "fichier"
    blocker.write_text("")
    session = CaptureSession(blocker, started=START)     # dossier sous un fichier
    with pytest.raises(SessionError):
        session.add(b"abc", ".png")


def test_parametres_cles(tmp_path):
    from model.capture_session import KeyParameter
    session = CaptureSession(tmp_path, started=START,
                             parameters=[KeyParameter("Ve", "V", "250")])
    session.add(b"a", ".png")
    session.add(b"b", ".png")
    # ajouté après coup : sa valeur va à toutes les captures existantes
    session.add_parameter("Pout", "W", "100")
    assert [c["parametres"] for c in session.captures] == [
        {"Ve": "250", "Pout": "100"}, {"Ve": "250", "Pout": "100"}]
    # valeur courante : seulement les captures suivantes
    session.edit_parameter("Pout", value="200")
    session.add(b"c", ".png")
    assert [c["parametres"]["Pout"] for c in session.captures] == ["100", "100", "200"]
    session.set_capture(1, comment="démarrage", values={"Pout": "50"})
    session.edit_parameter("Pout", new_symbol="Ps")
    assert list(session.captures[0]["parametres"]) == ["Ve", "Ps"]
    with pytest.raises(SessionError):
        session.add_parameter("Ve")                       # en double
    with pytest.raises(SessionError):
        session.edit_parameter("Ps", new_symbol=" ")      # vide
    assert [c["numero"] for c in session.sorted_captures("Ps")] == [1, 2, 3]
    session.set_capture(2, values={"Ps": "1e3"})
    assert [c["numero"] for c in session.sorted_captures("Ps")] == [1, 3, 2]
    session.set_comment("Essais du hacheur")
    session.remove_parameter("Ve")
    index = json.loads((session.folder / INDEX).read_text(encoding="utf-8"))
    assert index["commentaire"] == "Essais du hacheur"
    assert index["parametres"] == [{"symbole": "Ps", "unite": "W", "valeur": "200"}]
    assert index["captures"][0]["commentaire"] == "démarrage"
    assert index["captures"][0]["parametres"] == {"Ps": "50"}


def test_relecture_d_une_seance(tmp_path):
    session = CaptureSession(tmp_path, "DPO", started=START, device="Banc 1")
    session.add(b"a", ".png")
    session.add_parameter("Ve", "V", "250")
    session.set_capture(1, comment="ok")
    again = CaptureSession.load(session.folder / INDEX)    # le fichier ou le dossier
    assert again.loaded and again.folder == session.folder
    assert (again.instrument, again.device, again.started) == ("DPO", "Banc 1", START)
    assert again.parameters[0].symbol == "Ve"
    assert again.capture(1)["commentaire"] == "ok"
    again.add(b"b", ".png")                                 # numérotation poursuivie
    assert again.captures[-1]["numero"] == 2
    assert again.captures[-1]["parametres"] == {"Ve": "250"}


def test_relecture_d_une_ancienne_seance(tmp_path):
    folder = tmp_path / "2026-12-15_130946"
    folder.mkdir()
    (folder / INDEX).write_text(json.dumps({
        "application": "TektroWizard", "debut": "2026-12-15T13:09:46", "appareil": "DPO",
        "reglages": {}, "captures": [{"numero": 1, "fichier": "0001.png"}],
        "autre": 1}), encoding="utf-8")
    session = CaptureSession.load(folder)
    assert session.parameters == [] and session.capture(1)["parametres"] == {}
    session.set_comment("relue")
    index = json.loads((folder / INDEX).read_text(encoding="utf-8"))
    assert index["autre"] == 1 and index["commentaire"] == "relue"   # rien de perdu
    with pytest.raises(SessionError):
        CaptureSession.load(tmp_path)                       # pas de index.json


def test_dossier_de_la_premiere_image(tmp_path):
    first = CaptureSession(tmp_path, started=START)
    first.add(b"a", ".png")
    second = CaptureSession(tmp_path, started=START)        # même seconde
    second.add(b"b", ".png")
    assert second.folder.name == "2026-12-15_143012_2"
    prepared = CaptureSession(tmp_path)                     # début à la première image
    prepared.started = START
    prepared.add(b"c", ".png")
    assert prepared.started != START
