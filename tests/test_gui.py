import json

from instrument.dpo7000 import VIEW_GRATICULE
from qtsocle import options_panel, theme

from helpers import dispose, make_controller, wait_for


def test_demarrage_avec_les_options_par_defaut(tmp_path):
    ctrl = make_controller(tmp_path)
    assert ctrl.options["captures_dir"] == str(tmp_path / "captures")
    assert ctrl.options["dark_mode"] is False
    assert ctrl.params.child("Liaison")["Adresse GPIB"] == 22
    dispose(ctrl)


def test_theme_sombre(tmp_path):
    ctrl = make_controller(tmp_path)
    ctrl.view.actionDark.setChecked(True)
    assert theme.colors() is theme.DARK
    ctrl.view.actionDark.setChecked(False)
    dispose(ctrl)


def test_reglages_enregistres_a_la_fermeture(tmp_path):
    ctrl = make_controller(tmp_path)
    ctrl.view.actionDark.setChecked(True)
    ctrl.params.child("Image", "Contenu").setValue(VIEW_GRATICULE)
    ctrl.params.child("Image", "Rendu").setValue("Économie d'encre (fond blanc)")
    ctrl.params.child("Surveillance", "Nombre maximal").setValue(5)
    dispose(ctrl)
    saved = json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert saved["dark_mode"] is True
    assert "Appareil" not in saved["parameters"]["Liaison"]

    ctrl = make_controller(tmp_path)
    assert ctrl.view.actionDark.isChecked()
    assert ctrl.capture_settings().view == VIEW_GRATICULE
    assert ctrl.capture_settings().image == "Économie d'encre (fond blanc)"
    assert ctrl.watch_settings().max_count == 5
    ctrl.view.actionDark.setChecked(False)
    dispose(ctrl)


def test_fenetre_d_options(tmp_path):
    ctrl = make_controller(tmp_path)
    dialog = options_panel.OptionsPannel(ctrl.schema, ctrl.options, ctrl.view)
    assert dialog.getOptions() == {"captures_dir": str(tmp_path / "captures"),
                                   "remote_file": "C:/Temp/TektroWizard"}
    dispose(ctrl)


def test_tester_la_liaison_simulee(tmp_path):
    ctrl = make_controller(tmp_path)
    ctrl.test_link()
    assert "DPO7054C" in ctrl.params.child("Liaison")["Appareil"]
    assert ctrl.params.child("Surveillance")["Déclenchement"] == "NORMAL"
    assert ctrl.errors == []
    dispose(ctrl)


def test_surveillance_capture_et_enregistre(tmp_path):
    ctrl = make_controller(tmp_path)
    ctrl.params.child("Surveillance", "Délai avant capture").setValue(0.0)
    ctrl.view.actionWatch.trigger()
    assert ctrl.watching
    assert ctrl.view.actionWatch.text() == "Arrêter"
    assert not ctrl.view.actionTestLink.isEnabled()
    wait_for(lambda: ctrl.capture_model.rowCount() >= 3)
    ctrl.view.actionWatch.trigger()
    wait_for(lambda: not ctrl.watching)
    assert ctrl.errors == []
    assert ctrl.view.actionWatch.text() == "Démarrer"

    count = ctrl.capture_model.rowCount()
    files = sorted(ctrl.session.folder.glob("*.png"))
    assert len(files) == count == len(ctrl.session)
    assert ctrl.params.child("Surveillance")["Images de la séance"] == count
    index = json.loads((ctrl.session.folder / "index.json").read_text(encoding="utf-8"))
    assert "DPO7054C" in index["appareil"]
    assert len(index["captures"]) == count
    # réglages de l'oscilloscope enregistrés avec chaque image
    assert index["captures"][0]["oscilloscope"]["channels"]["CH1"]["scale"] == 1.0
    # la dernière capture est sélectionnée et affichée
    assert ctrl.view.captureList.currentIndex().row() == count - 1
    assert ctrl.view.image.has_image()
    dispose(ctrl)


def test_nombre_maximal(tmp_path):
    ctrl = make_controller(tmp_path)
    ctrl.params.child("Surveillance", "Délai avant capture").setValue(0.0)
    ctrl.params.child("Surveillance", "Nombre maximal").setValue(2)
    ctrl.start_watch()
    wait_for(lambda: not ctrl.watching)
    assert len(ctrl.session) == 2
    dispose(ctrl)


def test_fermeture_pendant_la_surveillance(tmp_path):
    ctrl = make_controller(tmp_path)
    ctrl.start_watch()
    wait_for(lambda: ctrl.capture_model.rowCount() >= 1)
    dispose(ctrl)                  # arrête la surveillance avant la destruction
    assert (tmp_path / "settings.json").exists()


def test_mode_auto_signale(tmp_path):
    from controller.watcher import WatchWorker
    from instrument.dpo7000 import SimulatedScope
    ctrl = make_controller(tmp_path)
    ctrl._make_worker = lambda watch, snapshot_only=False: WatchWorker(
        watch, ctrl, instrument=SimulatedScope(delay=(0.0, 0.01), trigger_mode="AUTO"))
    ctrl.start_watch()
    wait_for(lambda: not ctrl.watching)
    assert "NORMAL" in ctrl.errors[0]
    dispose(ctrl)


def test_ancien_libelle_ignore(tmp_path):
    (tmp_path / "settings.json").write_text(json.dumps(
        {"parameters": {"Image": {"Contenu": "Graticule seul", "Format": "JPEG"}}}),
        encoding="utf-8")
    ctrl = make_controller(tmp_path)
    assert ctrl.capture_settings().view == VIEW_GRATICULE      # valeur par défaut
    assert ctrl.capture_settings().image_format == "JPEG"
    ctrl.capture_settings().validate()
    dispose(ctrl)


def test_capture_immediate_hors_surveillance(tmp_path):
    ctrl = make_controller(tmp_path)
    ctrl.view.actionSnapshot.trigger()
    assert not ctrl.view.actionWatch.isEnabled()          # pendant la capture
    wait_for(lambda: ctrl._snapshot is None)
    ctrl.capture_now()                                    # même séance
    wait_for(lambda: ctrl._snapshot is None)
    assert ctrl.errors == [] and len(ctrl.session) == 2
    assert ctrl.view.actionWatch.isEnabled()
    index = json.loads((ctrl.session.folder / "index.json").read_text(encoding="utf-8"))
    assert [c["origine"] for c in index["captures"]] == ["manuelle", "manuelle"]
    assert "oscilloscope" in index["captures"][0]
    assert "manuelle" in ctrl.capture_model.item(0).text()
    dispose(ctrl)


def test_capture_immediate_pendant_la_surveillance(tmp_path):
    from controller.watcher import WatchWorker
    from instrument.dpo7000 import SimulatedScope
    ctrl = make_controller(tmp_path)
    ctrl._make_worker = lambda watch, snapshot_only=False: WatchWorker(
        watch, ctrl, instrument=SimulatedScope(delay=(3600.0, 3600.0)))
    ctrl.start_watch()
    wait_for(lambda: ctrl.view.stateLabel.text().startswith("Armé"))
    ctrl.capture_now()
    wait_for(lambda: ctrl.capture_model.rowCount() == 1)
    assert ctrl.watching                                  # la surveillance continue
    ctrl.stop_watch()
    wait_for(lambda: not ctrl.watching)
    index = json.loads((ctrl.session.folder / "index.json").read_text(encoding="utf-8"))
    assert index["captures"][0]["origine"] == "manuelle"
    dispose(ctrl)


def test_adresse_selon_la_liaison(tmp_path):
    from instrument import dpo7000
    ctrl = make_controller(tmp_path)
    try:
        link = ctrl.params.child("Liaison")
        link["Type"] = dpo7000.LINK_LAN
        assert link.child("Adresse IP").opts["visible"]
        assert not link.child("Adresse GPIB").opts["visible"]
        link["Adresse IP"] = "10.0.0.5"
        watch = ctrl.watch_settings()
        assert (watch.link, watch.host) == (dpo7000.LINK_LAN, "10.0.0.5")
        link["Type"] = dpo7000.LINK_GPIB
        assert link.child("Adresse GPIB").opts["visible"]
        assert not link.child("Adresse IP").opts["visible"]
    finally:
        dispose(ctrl)


# ---------------------------------------------------------------- liste d'appareils
DPO_IDN = "TEKTRONIX,DPO7054C,C300772,CF:91.1CT FV:10.5.3 Build 1"
TDS_IDN = "TEKTRONIX,TDS7054,B010203,CF:91.1CT FV:1.2.3"


def fake_search(ctrl, results):
    """Recherche sans réseau : résultats donnés (liste de Found)."""
    from controller.search import SearchWorker
    by_host = {r.host or r.address: r.idn for r in results}

    class Scope:
        def __init__(self, idn):
            self.idn = idn

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def identify(self):
            return self.idn

    ctrl._make_search = lambda hosts: SearchWorker(
        hosts, ctrl,
        discover=lambda hosts, timeout, cancel: [r.host for r in results if r.host],
        gpib_addresses=lambda: [r.address for r in results if not r.host],
        opener=lambda link, address, host: Scope(by_host[host or address]))


def test_enregistrer_un_appareil(tmp_path):
    from instrument import dpo7000
    ctrl = make_controller(tmp_path)
    link = ctrl.params.child("Liaison")
    ctrl.test_link()                                   # simulation
    ctrl._ask_name = lambda default: "Banc 1"
    ctrl.save_device()
    assert link["Oscilloscope"] == "Banc 1"
    assert ctrl.devices.get("Banc 1").link == dpo7000.LINK_SIMULATION
    dispose(ctrl)
    ctrl = make_controller(tmp_path)                   # relu des réglages
    assert ctrl.devices.names() == ["Banc 1"]
    assert ctrl.params.child("Liaison")["Oscilloscope"] == "Banc 1"
    ctrl.remove_device()
    assert ctrl.devices.names() == []
    assert ctrl.params.child("Liaison")["Oscilloscope"] == "(autre)"
    dispose(ctrl)


def test_choix_d_un_appareil_remplit_la_liaison(tmp_path):
    from instrument import dpo7000
    from model.devices import Device
    ctrl = make_controller(tmp_path)
    ctrl.devices.put(Device("DPO", dpo7000.LINK_LAN, host="192.168.1.16",
                            model="DPO7054C", serial="C300772"))
    ctrl.devices.put(Device("TDS", dpo7000.LINK_GPIB, address=7))
    ctrl._refresh_devices()
    link = ctrl.params.child("Liaison")
    link["Oscilloscope"] = "DPO"
    assert (link["Type"], link["Adresse IP"]) == (dpo7000.LINK_LAN, "192.168.1.16")
    assert link["Appareil"] == "DPO7054C C300772"
    link["Oscilloscope"] = "TDS"
    assert (link["Type"], link["Adresse GPIB"]) == (dpo7000.LINK_GPIB, 7)
    dispose(ctrl)


def test_recherche_reconnait_et_met_a_jour(tmp_path):
    from controller.search import Found
    from instrument import dpo7000
    from model.devices import Device
    ctrl = make_controller(tmp_path)
    ctrl.devices.put(Device("DPO", dpo7000.LINK_LAN, host="192.168.1.16",
                            model="DPO7054C", serial="C300772"))
    ctrl._refresh_devices()
    # le DPO a changé d'adresse : reconnu par son numéro de série
    fake_search(ctrl, [Found(dpo7000.LINK_LAN, host="192.168.1.30", idn=DPO_IDN)])
    ctrl.search_devices()
    assert ctrl.busy and not ctrl.view.actionWatch.isEnabled()
    wait_for(lambda: ctrl._search is None)
    link = ctrl.params.child("Liaison")
    assert link["Oscilloscope"] == "DPO" and link["Adresse IP"] == "192.168.1.30"
    assert ctrl.devices.get("DPO").host == "192.168.1.30"
    assert "mise à jour" in ctrl.view.statusBar().currentMessage()
    assert ctrl.errors == []
    dispose(ctrl)


def test_recherche_plusieurs_et_inconnu(tmp_path):
    from controller.search import Found
    from instrument import dpo7000
    ctrl = make_controller(tmp_path)
    fake_search(ctrl, [Found(dpo7000.LINK_LAN, host="192.168.1.3", idn=TDS_IDN),
                       Found(dpo7000.LINK_GPIB, address=22, idn=DPO_IDN)])
    asked = []
    ctrl._ask_choice = lambda labels: asked.append(labels) or 0
    ctrl.search_devices()
    wait_for(lambda: ctrl._search is None)
    assert asked == [["TDS7054 B010203 (LAN 192.168.1.3)", "DPO7054C C300772 (GPIB 22)"]]
    link = ctrl.params.child("Liaison")
    assert link["Oscilloscope"] == "(autre)"
    assert (link["Type"], link["Adresse IP"]) == (dpo7000.LINK_LAN, "192.168.1.3")
    assert "Enregistrer" in ctrl.view.statusBar().currentMessage()
    ctrl._ask_name = lambda default: default           # nom proposé : modèle + série
    ctrl.save_device()
    device = ctrl.devices.get("TDS7054 B010203")
    assert (device.host, device.serial) == ("192.168.1.3", "B010203")
    dispose(ctrl)


def test_recherche_sans_reponse(tmp_path):
    ctrl = make_controller(tmp_path)
    fake_search(ctrl, [])
    ctrl.search_devices()
    wait_for(lambda: ctrl._search is None)
    assert "Aucun oscilloscope" in ctrl.errors[0]
    dispose(ctrl)


def test_nom_d_appareil_dans_la_seance(tmp_path):
    ctrl = make_controller(tmp_path)
    ctrl.test_link()
    ctrl._ask_name = lambda default: "Banc 1"
    ctrl.save_device()
    ctrl.capture_now()
    wait_for(lambda: ctrl._snapshot is None)
    index = json.loads((ctrl.session.folder / "index.json").read_text(encoding="utf-8"))
    assert index["nom_appareil"] == "Banc 1"
    dispose(ctrl)
