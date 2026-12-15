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
        self.cleared = 0
        self.answers = {"*IDN?": "TEKTRONIX,DPO7054C,B0,CF:91.1CT FV:10.5.3 Build 1",
                        "TRIGGER:A:MODE?": "NORMAL", "ACQUIRE:STATE?": "0",
                        "ACQUIRE:STOPAFTER?": "RUNSTOP", "*OPC?": "1", **(answers or {})}
        self.raw = raw

    def write(self, command):
        self.sent.append(command)

    def query(self, command):
        self.sent.append(command)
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
