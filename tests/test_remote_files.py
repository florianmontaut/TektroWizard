import pytest

from instrument import remote_files
from instrument.dpo7000 import InstrumentError, SimulatedScope
from instrument.remote_files import Entry, RemoteFiles
from test_dpo7000 import FakeResource, scope_with

TREE = {"C:/": ["TekScope", "Temp", "TEK.xml", "found.000"],
        "C:/TekScope": [".", "..", "Setups", "reglage.set"],
        "C:/TekScope/Setups": [".", ".."], "C:/Temp": [".", ".."], "C:/found.000": [".", ".."]}
FILES = {"C:/TEK.xml": b"<tek/>", "C:/TekScope/reglage.set": b"\x00\nSET\n"}
READ_ONLY = ("FILESystem:CWD", "FILESystem:DIR?", "FILESystem:READFile", "*ESR?", "*CLS",
             "ALLEv?")


class FakeDPO(FakeResource):
    """
    DPO7054C / DPO7054 (sonde du 18/12/2026) : CWD d'un fichier ou d'un nom inexistant
    refusé (*ESR? 16, dossier courant inchangé), CWD? renvoie le chemin tel qu'envoyé,
    DIR? des noms seuls (« . » et « .. » hors racine), READFile d'un dossier sans réponse.
    """

    def __init__(self, cwd="C:\\TekScope\\"):
        super().__init__()
        self.cwd = cwd
        self.esr = 0
        self.reading = None

    @staticmethod
    def key(path):
        return remote_files.normalize(path)

    def write(self, command):
        super().write(command)
        if command.startswith("FILESystem:CWD"):
            path = command.split('"')[1]
            if self.key(path) in TREE:
                self.cwd = path
            else:
                self.esr |= 16
        elif command == "*CLS":
            self.esr = 0
        elif command.startswith("FILESystem:READFile"):
            self.reading = self.key(command.split('"')[1])

    def query(self, command):
        if command == "*ESR?":
            self.sent.append(command)
            esr, self.esr = self.esr, 0
            return f"{esr}\n"
        if command == "FILESystem:CWD?":
            self.sent.append(command)
            return f'"{self.cwd}"\n'
        if command == "FILESystem:DIR?":
            self.sent.append(command)
            return ",".join(f'"{n}"' for n in TREE[self.key(self.cwd)]) + "\n"
        return super().query(command)

    def read_raw(self):
        if self.reading not in FILES:
            raise TimeoutError("VI_ERROR_TMO")
        return FILES[self.reading]


@pytest.mark.parametrize("path, normal, up", [
    ("C:\\", "C:/", "C:/"), ('"C:\\TekScope\\"', "C:/TekScope", "C:/"),
    ("C:/A/B/", "C:/A/B", "C:/A"), ("C:", "C:/", "C:/")])
def test_chemins(path, normal, up):
    assert remote_files.normalize(path) == normal
    assert remote_files.parent(path) == up
    assert remote_files.join(normal, "x") == normal.rstrip("/") + "/x"


def test_dossiers_et_fichiers_distingues():
    resource = FakeDPO()
    files = RemoteFiles(scope_with(resource))
    files.open()
    assert files.navigable and files.folder == "C:/TekScope"
    assert files.list() == [Entry("Setups", True), Entry("reglage.set", False)]
    # dossier au nom de fichier (« found.000 ») et fichier : par CWD, pas par l'extension
    assert files.list("C:/") == [Entry("found.000", True), Entry("TekScope", True),
                                 Entry("Temp", True), Entry("TEK.xml", False)]
    assert files.folder == "C:/"
    assert files.read("C:\\TekScope\\reglage.set") == b"\x00\nSET\n"
    files.close()
    assert resource.cwd == "C:\\TekScope\\"                  # dossier d'origine rétabli
    # lecture seule : aucune autre commande
    assert all(c.startswith(READ_ONLY) for c in resource.sent), resource.sent


def test_dossier_introuvable():
    files = RemoteFiles(scope_with(FakeDPO()))
    files.open()
    with pytest.raises(InstrumentError, match="introuvable"):
        files.list("C:/Inexistant")
    assert files.folder == "C:/TekScope"


def test_lecture_d_un_dossier_refusee():
    files = RemoteFiles(scope_with(FakeDPO()))
    files.open()
    with pytest.raises(InstrumentError, match="Lecture de C:/Temp"):
        files.read("C:/Temp")


def test_tds_sans_navigation():
    """TDS 7054 : ni CWD?, DIR? (avec en-tête) limité à la racine ; type inconnu."""
    resource = FakeResource({"FILESYSTEM:DIR?": ':FILESYSTEM:DIR "WINDOWS","temp","AUTOEXEC.BAT"'})
    files = RemoteFiles(scope_with(resource))
    files.open()
    assert not files.navigable
    assert files.list() == [Entry("AUTOEXEC.BAT", None), Entry("temp", None),
                            Entry("WINDOWS", None)]
    files.close()
    assert not any(c.startswith("FILESystem:CWD ") for c in resource.sent)


def test_oscilloscope_simule():
    files = RemoteFiles(SimulatedScope())
    files.open()
    assert Entry("TekScope", True) in files.list()
    assert [e.name for e in files.list("C:/TekScope/Setups")] == ["reglage.set"]
    assert files.read("C:/TekScope/Setups/reglage.set").startswith(b"TRIGGER")


# ------------------------------------------------------------ lecture par morceaux
class ChunkedResource(FakeResource):
    """Ressource avec visalib : le fichier arrive en morceaux, ou cale (délai dépassé)."""

    def __init__(self, chunks, stall_after=None):
        super().__init__()
        from pyvisa import constants
        self.constants = constants
        self.chunks = list(chunks)
        self.stall_after = stall_after          # nombre de morceaux avant de caler
        self.timeouts = []
        self.visalib = self
        self.session = 1
        self.given = 0

    def ignore_warning(self, *codes):
        import contextlib
        return contextlib.nullcontext()

    def read(self, session, size):              # visalib.read
        self.timeouts.append(self.timeout)
        if self.stall_after is not None and self.given >= self.stall_after:
            raise TimeoutError("VI_ERROR_TMO")
        chunk = self.chunks[self.given]
        self.given += 1
        codes = self.constants.StatusCode
        last = self.given == len(self.chunks)
        return chunk, codes.success if last else codes.success_max_count_read


def test_lecture_par_morceaux():
    resource = ChunkedResource([b"a" * 10, b"b" * 10, b"c" * 5])
    scope = scope_with(resource)
    received, steps = bytearray(), []
    total = scope.fs_read_to("C:/gros.csv", received.extend,
                             progress=lambda n, s: steps.append(n))
    assert total == 25 and bytes(received) == b"a" * 10 + b"b" * 10 + b"c" * 5
    assert steps == [10, 20, 25]
    # premier morceau : long délai (fichier préparé par l'appareil), puis délai court
    assert resource.timeouts == [scope.FILE_FIRST_TIMEOUT_MS, scope.FILE_TIMEOUT_MS,
                                 scope.FILE_TIMEOUT_MS]
    assert resource.timeout == 20000 and resource.read_termination == "\n"   # rétablis


@pytest.mark.parametrize("stall, where", [(0, "avant le premier octet"),
                                          (2, "après 0.0 Mo reçus")])
def test_lecture_qui_cale(stall, where):
    resource = ChunkedResource([b"a" * 10] * 4, stall_after=stall)
    scope = scope_with(resource)
    resource.answers["ALLEV?"] = '2000,"Out of memory"'
    with pytest.raises(InstrumentError, match=where) as error:
        scope.fs_read_to("C:/gros.csv", bytearray().extend)
    assert "Out of memory" in str(error.value)     # message de l'oscilloscope repris
    assert ("probablement trop gros" in str(error.value)) == (stall == 0)   # rien reçu : taille
    assert resource.cleared == 1                   # sortie de l'appareil vidée
    assert resource.timeout == 20000


def test_lecture_annulee():
    from instrument.dpo7000 import ReadCancelled
    resource = ChunkedResource([b"a" * 10] * 4)
    scope = scope_with(resource)
    with pytest.raises(ReadCancelled):
        scope.fs_read_to("C:/gros.csv", bytearray().extend, cancelled=lambda: True)
    assert resource.given == 1 and resource.cleared == 1


def test_lecture_annulee_simulee():
    from instrument.dpo7000 import ReadCancelled
    scope = SimulatedScope()
    with pytest.raises(ReadCancelled):
        scope.fs_read_to("C:/TekScope/Waveforms/longue.csv", bytearray().extend,
                         cancelled=lambda: True)


def test_noms_accentues():
    """DPO7054 XP : « é » envoyé en 0xE9 (Windows-1252) ; PyVISA décodait en ascii."""
    from instrument.dpo7000 import scope_text, to_scope
    received = b"Essai \xe9t\xe9 \x80 \x81".decode("latin-1")   # tel que lu en latin-1
    name = scope_text(received)
    assert name.startswith("Essai été €")
    assert to_scope(name).encode("latin-1") == b"Essai \xe9t\xe9 \x80 \x81"  # sans perte
    resource = FakeDPO()
    TREE["C:/TekScope"].append("R\xe9sultats")                   # 0xE9 lu en latin-1
    TREE["C:/TekScope/R\xe9sultats"] = [".", ".."]
    try:
        files = RemoteFiles(scope_with(resource))
        files.open()
        assert Entry("Résultats", True) in files.list()
        assert 'FILESystem:CWD "C:/TekScope/R\xe9sultats"' in resource.sent
    finally:
        TREE["C:/TekScope"].remove("R\xe9sultats")
        del TREE["C:/TekScope/R\xe9sultats"]
