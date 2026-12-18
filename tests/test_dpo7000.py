import struct

import pytest

from instrument import dpo7000
from instrument.dpo7000 import (CaptureSettings, DPO7000, InstrumentError, SimulatedScope,
                                image_complete, image_format_of, image_size, parse_block, simulated_png)

PNG = simulated_png(40, 30, 2.0, 0.0)


class FakeResource:
    """Ressource VISA : enregistre les commandes, répond selon un dictionnaire."""

    def __init__(self, answers=None, raw=b""):
        self.sent = []
        self.read_termination = "\n"
        self.timeout = 20000
        self.cleared = 0
        self.answers = {"*IDN?": "TEKTRONIX,DPO7054C,B0,CF:91.1CT FV:10.5.3 Build 1",
                        "TRIGGER:A:MODE?": "NORMAL", "ACQUIRE:STATE?": "0",
                        "ACQUIRE:STOPAFTER?": "RUNSTOP", "*OPC?": "1", "*ESR?": "0",
                        **(answers or {})}
        self.raw = raw

    def write(self, command):
        self.sent.append(command)

    def query(self, command):
        self.sent.append(command)
        if command.upper() not in self.answers:
            raise TimeoutError("VI_ERROR_TMO")        # requête inconnue : pas de réponse
        return self.answers[command.upper()] + "\n"

    def read_raw(self):
        # comme VISA : avec un caractère de fin actif, la lecture s'arrête au premier LF
        if self.read_termination:
            end = self.raw.find(self.read_termination.encode())
            if end >= 0:
                return self.raw[:end + 1]
        return self.raw

    def clear(self):
        self.cleared += 1


def scope_with(resource):
    scope = DPO7000(22)
    scope._inst = resource
    scope.HARDCOPY_FIRST_WAIT = scope.HARDCOPY_RETRY = 0.0      # essais rapides
    return scope


def test_adresse_gpib():
    assert DPO7000(22).resource == "GPIB0::22::INSTR"


def test_png_simule_valide():
    assert image_format_of(PNG) == "PNG"
    assert PNG.endswith(b"IEND\xaeB`\x82")


@pytest.mark.parametrize("wrapped", [
    PNG,                                                    # octets bruts
    PNG + b"\n",                                            # caractère de fin
    b"#0" + PNG + b"\n",                                    # bloc de longueur indéfinie
    f"#{len(str(len(PNG)))}{len(PNG)}".encode() + PNG + b"\n",   # bloc IEEE 488.2
])
def test_lecture_des_blocs(wrapped):
    assert parse_block(wrapped) == PNG


def test_bloc_incomplet():
    with pytest.raises(InstrumentError):
        parse_block(b"#3999" + PNG[:10])


def test_bmp_et_jpeg_tronques_a_leur_fin():
    bmp = b"BM" + struct.pack("<I", 10) + b"\0" * 4
    assert parse_block(bmp + b"\n") == bmp
    jpeg = b"\xff\xd8abc\xff\xd9"
    assert parse_block(jpeg + b"\n") == jpeg


def test_reglages_de_capture():
    settings = CaptureSettings(image_format="JPEG", remote_file="C:/Temp/essai")
    settings.validate()
    assert settings.remote_path == "C:/Temp/essai.jpg"
    with pytest.raises(InstrumentError):
        CaptureSettings(view="inconnu").validate()
    with pytest.raises(InstrumentError):
        CaptureSettings(remote_file=" ").validate()


def test_capture_d_ecran_commandes_envoyees():
    resource = FakeResource(raw=b"#" + str(len(str(len(PNG)))).encode()
                            + str(len(PNG)).encode() + PNG + b"\n")
    scope = scope_with(resource)
    no_menu = "Écran sans barre de menus (fenêtres de réglage comprises)"
    settings = CaptureSettings(view=no_menu, image="Économie d'encre (fond blanc)",
                               remote_file="C:/Temp/tw")
    assert scope.screenshot(settings) == PNG
    sent = resource.sent
    assert 'FILESystem:MKDir "C:/Temp"' in sent
    assert "EXPort:FORMat PNG" in sent
    assert "EXPort:VIEW FULLNOMENU" in sent
    assert "EXPort:IMAGe INKSAVER" in sent
    assert 'EXPort:FILEName "C:/Temp/tw.png"' in sent
    # le fichier est écrit (EXPort STARt, *OPC?) avant d'être lu, puis effacé
    order = [sent.index(c) for c in ("EXPort STARt", "*OPC?",
                                     'FILESystem:READFile "C:/Temp/tw.png"',
                                     'FILESystem:DELEte "C:/Temp/tw.png"')]
    assert order == sorted(order)


def test_capture_illisible():
    resource = FakeResource(raw=b"erreur\n")
    with pytest.raises(InstrumentError):
        scope_with(resource).screenshot(CaptureSettings())
    assert resource.cleared == 1


def test_capture_en_octets_bruts_avec_lf_dans_l_image():
    # réponse observée sur le DPO7054C (FV 10.5.3) : octets bruts, sans en-tête de bloc ;
    # l'en-tête PNG contient un LF : la lecture ne doit pas s'y arrêter
    resource = FakeResource(raw=PNG + b"\n")
    assert scope_with(resource).screenshot(CaptureSettings()) == PNG
    assert resource.read_termination == "\n"           # rétabli après la lecture


def test_image_tronquee_refusee():
    assert image_complete(PNG)
    assert not image_complete(PNG[:4])
    assert not image_complete(PNG[:-20])


def test_armement_et_restauration():
    resource = FakeResource()
    scope = scope_with(resource)
    assert scope.trigger_mode() == dpo7000.TRIGGER_NORMAL
    scope.prepare()
    scope.arm()
    assert scope.is_triggered()
    scope.restore()
    assert resource.sent[-5:] == ["ACQuire:STOPAfter SEQuence", "ACQuire:STATE RUN",
                                  "ACQuire:STATE?",
                                  # état d'avant la surveillance, lu par prepare()
                                  "ACQuire:STOPAfter RUNSTOP", "ACQuire:STATE 0"]


def test_mode_auto_reconnu():
    scope = scope_with(FakeResource({"TRIGGER:A:MODE?": "AUTO"}))
    assert scope.trigger_mode() == "AUTO"


def test_oscilloscope_simule():
    scope = SimulatedScope(seed=0, delay=(0.0, 0.0))
    assert not scope.is_triggered()
    scope.arm()
    assert scope.is_triggered()
    assert image_format_of(scope.screenshot(CaptureSettings())) == "PNG"


def test_liaison_inconnue():
    with pytest.raises(InstrumentError):
        dpo7000.open_instrument("USB")


def test_dimensions_de_l_image():
    assert image_size(PNG) == (40, 30)
    assert image_size(b"rien") is None


STATE = {"HORIZONTAL:MODE:SCALE?": "2.0E-6", "HORIZONTAL:POSITION?": "50.0",
         "HORIZONTAL:DELAY:MODE?": "0", "HORIZONTAL:DELAY:TIME?": "0.0E+0",
         "HORIZONTAL:MODE:RECORDLENGTH?": "10000",
         "SELECT:CH1?": "1", "CH1:SCALE?": "5.0E-1", "CH1:POSITION?": "-2.0",
         "CH1:OFFSET?": "1.0", "CH1:PROBE:UNITS?": '"V"', "CH1:LABEL:NAME?": '"Vds"',
         "SELECT:CH2?": "0", "TRIGGER:A:TYPE?": "EDGE", "TRIGGER:A:EDGE:SOURCE?": "CH1",
         "TRIGGER:A:EDGE:SLOPE?": "RISE"}


def test_reglages_lus():
    resource = FakeResource(STATE)
    scope = scope_with(resource)
    state = scope.scope_state()
    h = state["horizontal"]
    assert h["scale"] == 2e-6 and h["record_length"] == 10000
    assert h["t_left"] == pytest.approx(-10e-6) and h["t_right"] == pytest.approx(10e-6)
    ch1 = state["channels"]["CH1"]
    assert ch1["displayed"] is True and ch1["unit"] == "V" and ch1["label"] == "Vds"
    assert ch1["zero_div"] == pytest.approx(-2.0 - 1.0 / 0.5)
    assert state["channels"]["CH2"]["displayed"] is False
    assert state["trigger"]["source"] == "CH1" and state["trigger"]["mode"] == "NORMAL"
    # requêtes sans réponse (voies 2 à 4) : écartées, liaison remise en état, délai rétabli
    assert "CH*:SCAle?" in scope.unsupported         # écartée pour toutes les voies
    assert state["channels"]["CH3"]["scale"] is None
    assert resource.cleared >= 1 and resource.timeout == 20000
    sent = len(resource.sent)
    scope.scope_state()
    assert "CH2:SCAle?" not in resource.sent[sent:]          # plus redemandée
    assert "CH3:SCAle?" not in resource.sent                 # ni pour les autres voies
    assert state["zoom"]["state"] is None


def test_reglages_avec_en_tete_et_retard():
    answers = dict(STATE, **{"HORIZONTAL:MODE:SCALE?": ":HORIZONTAL:MODE:SCALE 1.0E-3",
                             "HORIZONTAL:POSITION?": "0.0", "HORIZONTAL:DELAY:MODE?": "ON",
                             "HORIZONTAL:DELAY:TIME?": "5.0E-3"})
    h = dpo7000.read_state(lambda c: answers.get(c.upper()))["horizontal"]
    assert h["scale"] == 1e-3
    assert h["t_left"] == pytest.approx(5e-3) and h["t_right"] == pytest.approx(15e-3)


def test_reglages_simules():
    state = SimulatedScope().scope_state()
    assert state["channels"]["CH1"]["displayed"] is True
    assert state["channels"]["CH1"]["zero_div"] == 0.0
    assert state["horizontal"]["t_left"] == pytest.approx(-2e-6)


ZOOM_0005 = dict(STATE, **{"HORIZONTAL:MODE:SCALE?": "5.0E-2", "HORIZONTAL:POSITION?": "80.0",
                           "ZOOM:ZOOM1:STATE?": "1", "ZOOM:ZOOM1:CH1:VERTICAL:SCALE?": "1.0",
                           "ZOOM:ZOOM1:CH1:HORIZONTAL:POSITION?": "57.7"})


@pytest.mark.parametrize("h_scale", ["10.0", "5.0E-3"])     # facteur de zoom ou s/div
def test_reglages_du_zoom(h_scale):
    # capture 0005 du 15/12/2026 : 50 ms/div, déclenchement à 80 %, vue zoomée à 5 ms/div
    # affichée de -136,5 à -86,5 ms (panneau « Z1C1 100.0V 5.0ms -136.5ms -86.5ms »)
    answers = dict(ZOOM_0005, **{"ZOOM:ZOOM1:CH1:HORIZONTAL:SCALE?": h_scale})
    state = dpo7000.read_state(lambda c: answers.get(c.upper()))
    assert state["horizontal"]["t_left"] == pytest.approx(-0.4)
    assert state["zoom"]["scale"] == pytest.approx(5e-3)
    assert state["zoom"]["t_left"] == pytest.approx(-0.1365, abs=1e-4)
    assert state["zoom"]["t_right"] == pytest.approx(-0.0865, abs=1e-4)
    assert state["channels"]["CH1"]["zoom_scale"] == 1.0


def test_zoom_sans_reglage_horizontal():
    state = dpo7000.read_state(lambda c: ZOOM_0005.get(c.upper()))
    assert "t_left" not in state["zoom"]


def test_voie_generique():
    assert dpo7000.any_channel("ZOOm:ZOOM1:CH3:VERTical:SCAle?") == "ZOOm:ZOOM1:CH*:VERTical:SCAle?"
    assert dpo7000.any_channel("HORizontal:MODe:SCAle?") == "HORizontal:MODe:SCAle?"


def test_zoom_releve_sur_l_appareil():
    # essai du 15/12/2026, 14 h 49 : 50 ms/div à 80 %, facteur de zoom 200, centre à
    # 75,0025 % ; panneau « Z1C1 100.0V 250.0µs -26.24ms -23.(74) »
    answers = dict(ZOOM_0005, **{"ZOOM:ZOOM1:CH1:HORIZONTAL:SCALE?": "200.0",
                                 "ZOOM:ZOOM1:CH1:HORIZONTAL:POSITION?": "75.0025"})
    zoom = dpo7000.read_state(lambda c: answers.get(c.upper()))["zoom"]
    assert zoom["scale"] == pytest.approx(250e-6)
    assert zoom["t_left"] == pytest.approx(-26.24e-3, abs=5e-6)
    assert zoom["t_right"] == pytest.approx(-23.74e-3, abs=5e-6)


def test_liaison_lan():
    assert dpo7000.lan_resource("192.168.1.16") == "TCPIP0::192.168.1.16::inst0::INSTR"
    assert dpo7000.lan_resource(" 192.168.1.16 ") == "TCPIP0::192.168.1.16::inst0::INSTR"
    full = "TCPIP0::192.168.1.16::inst0::INSTR"
    assert dpo7000.lan_resource(full) == full
    for bad in ("", "  ", "192.168.1.16 2", "TCPIP0::192.168.1.16 2::inst0::INSTR"):
        with pytest.raises(dpo7000.InstrumentError):
            dpo7000.lan_resource(bad)
    scope = dpo7000.open_instrument(dpo7000.LINK_LAN, host="192.168.1.16")
    assert isinstance(scope, DPO7000) and scope.resource == full
    assert dpo7000.open_instrument(dpo7000.LINK_GPIB, 22).resource == "GPIB0::22::INSTR"


@pytest.mark.parametrize("text, expected", [
    (":TRIGGER:A:MODE AUTO\n", "AUTO"), ("NORMAL", "NORMAL"), ("*ESR 4", "4"),
    (':CH1:LABEL:NAME "Vds"', '"Vds"'), ("1.0E-3", "1.0E-3"), (":ACQUIRE:STATE 0", "0")])
def test_en_tete_retire(text, expected):
    assert dpo7000.strip_header(text) == expected


def test_oscilloscope_en_header_on():
    """TDS 7054 (FV 2.1.0) : réponses précédées de leur en-tête."""
    resource = FakeResource({"TRIGGER:A:MODE?": ":TRIGGER:A:MODE NORMAL",
                             "ACQUIRE:STATE?": ":ACQUIRE:STATE 0",
                             "ACQUIRE:STOPAFTER?": ":ACQUIRE:STOPAFTER SEQUENCE"})
    scope = scope_with(resource)
    assert scope.trigger_mode() == "NORMAL"
    assert scope.is_triggered() and scope.is_single()


def test_requetes_des_anciens_firmwares():
    """TDS 7054 : ni HORizontal:MODe:*, ni ZOOm:ZOOM1:STATE? ; variantes essayées."""
    answers = dict(STATE)
    for old in ("HORIZONTAL:MODE:SCALE?", "HORIZONTAL:MODE:RECORDLENGTH?"):
        answers.pop(old, None)
    answers.update({"HORIZONTAL:MAIN:SCALE?": ":HORIZONTAL:MAIN:SCALE 2.0E-6",
                    "HORIZONTAL:RECORDLENGTH?": "5000", "ZOOM:STATE?": "0"})
    asked = []
    state = dpo7000.read_state(lambda c: asked.append(c) or answers.get(c.upper()))
    assert state["horizontal"]["scale"] == 2e-6
    assert state["horizontal"]["record_length"] == 5000
    assert state["zoom"]["state"] == "0"
    assert "HORizontal:SCAle?" not in asked              # arrêt à la première réponse


class FakeTDS(FakeResource):
    """
    TDS 7054 (FV 2.1.0) : EXPort inconnu (*ESR? = 32), réponses avec en-tête, HARDCopy
    vers un fichier, écrit après la réponse à *OPC? : le fichier n'apparaît qu'après
    « late » lectures (sans réponse d'ici là, ou l'ancien fichier s'il en reste un).
    """

    def __init__(self, late=0):
        super().__init__({"HARDCOPY:PORT?": ":HARDCOPY:PORT PRINTER",
                          "HARDCOPY:FILENAME?": ':HARDCOPY:FILENAME "C:/hardcopy.png"'})
        self.files = {}
        self.esr = 0
        self.name = None
        self.reading = None
        self.late = late
        self.writing = None             # (nom, image) en cours d'écriture
        self.reads = 0

    def write(self, command):
        super().write(command)
        if command.startswith("EXPort"):
            self.esr |= 32
        elif command == "*CLS":
            self.esr = 0
        elif command.startswith("HARDCopy:FILEName"):
            self.name = command.split('"')[1]
        elif command == "HARDCopy STARt":
            self.writing = (self.name, simulated_png(64, 48, 2.0, 0.5))
            self.reads = 0
            if not self.late:
                self._written()
        elif command.startswith("FILESystem:DELEte"):
            if self.files.pop(command.split('"')[1], None) is None:
                self.esr |= 16
        elif command.startswith("FILESystem:READFile"):
            self.reading = command.split('"')[1]

    def query(self, command):
        if command == "*ESR?":
            self.sent.append(command)
            esr, self.esr = self.esr, 0
            return f"*ESR {esr}\n"
        return super().query(command)

    def _written(self):
        name, data = self.writing
        self.files[name] = data
        self.writing = None

    def read_raw(self):
        self.reads += 1
        if self.writing and self.reads > self.late:
            self._written()
        if self.reading not in self.files:
            raise TimeoutError("VI_ERROR_TMO")
        return self.files[self.reading]


def test_capture_par_hardcopy():
    resource = FakeTDS()
    scope = scope_with(resource)
    settings = CaptureSettings(image_format="JPEG", remote_file="C:/Temp/tw")
    data = scope.screenshot(settings)
    assert scope.capture_method == dpo7000.METHOD_HARDCOPY
    assert image_format_of(data) == "PNG" and image_size(data) == (64, 48)
    assert resource.files == {}                              # effacé après lecture
    sent = resource.sent
    assert not any(c.startswith("EXPort") for c in sent[sent.index("*ESR?"):])
    order = [sent.index(c) for c in ('FILESystem:DELEte "C:/Temp/tw.png"',
                                     "HARDCopy:PORT FILE",
                                     'HARDCopy:FILEName "C:/Temp/tw.png"',
                                     "HARDCopy STARt", "*OPC?",
                                     'FILESystem:READFile "C:/Temp/tw.png"')]
    assert order == sorted(order)
    # méthode et réglages d'origine relevés une seule fois
    scope.screenshot(settings)
    assert sent.count("EXPort:FORMat JPEG") == 1
    assert sent.count("HARDCopy:PORT?") == 1
    # rétablis à la fermeture
    scope.restore_hardcopy()
    assert sent[-2:] == ["HARDCopy:PORT PRINTER", 'HARDCopy:FILEName "C:/hardcopy.png"']


def test_hardcopy_ecrit_apres_opc():
    """*OPC? répond avant la fin de l'écriture : lecture répétée jusqu'au fichier."""
    resource = FakeTDS(late=3)
    data = scope_with(resource).screenshot(CaptureSettings(remote_file="C:/Temp/tw"))
    assert image_size(data) == (64, 48) and resource.files == {}
    assert resource.sent.count('FILESystem:READFile "C:/Temp/tw.png"') == 4
    assert resource.timeout == 20000                         # délai rétabli


def test_hardcopy_jamais_ecrit():
    resource = FakeTDS(late=10 ** 6)
    scope = scope_with(resource)
    scope.HARDCOPY_MAX_WAIT = 0.05
    with pytest.raises(InstrumentError, match="HARDCopy non lue"):
        scope.screenshot(CaptureSettings())


def test_hardcopy_ne_relit_pas_une_ancienne_image():
    """Fichier d'une capture précédente resté sur le disque : effacé avant l'impression."""
    resource = FakeTDS(late=2)
    old = simulated_png(10, 10, 1.0, 0.0)
    resource.files["C:/Temp/tw.png"] = old
    data = scope_with(resource).screenshot(CaptureSettings(remote_file="C:/Temp/tw"))
    assert data != old and image_size(data) == (64, 48)


def test_hardcopy_retabli_a_la_fermeture():
    resource = FakeTDS()
    scope = scope_with(resource)
    scope.screenshot(CaptureSettings())
    scope.close()
    assert "HARDCopy:PORT PRINTER" in resource.sent


def test_export_garde_sur_un_dpo():
    resource = FakeResource(raw=PNG)
    scope = scope_with(resource)
    scope.screenshot(CaptureSettings())
    assert scope.capture_method == dpo7000.METHOD_EXPORT
    assert "EXPort STARt" in resource.sent and "HARDCopy STARt" not in resource.sent
    scope.restore_hardcopy()                                 # rien à rétablir
    assert not any(c.startswith("HARDCopy") for c in resource.sent)


def test_anciennes_requetes_d_abord_sur_un_ancien_firmware():
    """TDS 7054 : pas de requête inconnue (2 s chacune) avant les anciennes formes."""
    answers = {"HORIZONTAL:MAIN:SCALE?": "2.0E-7", "HORIZONTAL:RECORDLENGTH?": "5000",
               "ZOOM:STATE?": "0"}
    asked = []
    state = dpo7000.read_state(lambda c: asked.append(c) or answers.get(c.upper()),
                               old_first=True)
    assert state["horizontal"]["scale"] == 2e-7
    for recent in ("HORizontal:MODe:SCAle?", "HORizontal:MODe:RECOrdlength?",
                   "ZOOm:ZOOM1:STATE?"):
        assert recent not in asked


def test_reglages_apres_capture_hardcopy():
    resource = FakeTDS()
    resource.answers["HORIZONTAL:MAIN:SCALE?"] = ":HORIZONTAL:MAIN:SCALE 2.0E-7"
    scope = scope_with(resource)
    scope.screenshot(CaptureSettings())
    assert scope.scope_state()["horizontal"]["scale"] == 2e-7
    assert "HORizontal:MAIn:SCAle?" in resource.sent
    assert "HORizontal:MODe:SCAle?" not in resource.sent


def test_gestionnaire_visa_jamais_ferme():
    """PyVISA n'a qu'un gestionnaire : le fermer couperait les autres liaisons."""
    class Manager:
        closed = False

        def close(self):
            self.closed = True

    scope = scope_with(FakeResource())
    scope._rm = manager = Manager()
    scope.close()
    assert not manager.closed and scope._inst is None
