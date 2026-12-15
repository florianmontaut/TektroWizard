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
