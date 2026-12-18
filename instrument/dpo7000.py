# instrument/dpo7000.py
"""
Pilote de l'oscilloscope Tektronix DPO7054C (série DPO7000C, TekScope 10.x) en GPIB, et un
oscilloscope simulé pour travailler sans l'appareil.

Principe d'une capture (voir controller/watcher.py) :
    1. arm()           : acquisition unique (ACQuire:STOPAfter SEQuence) puis RUN ;
    2. is_triggered()  : ACQuire:STATE? repasse à 0 quand l'acquisition est faite, c'est-à-
                         dire après un déclenchement (en mode NORMAL) ;
    3. screenshot()    : l'oscillo enregistre son écran dans un fichier (EXPort), que l'on
                         rapatrie par GPIB (FILESystem:READFile) puis efface.

À VALIDER sur l'appareil (tools/essai_liaison.py) :
    - FILESystem:READFile sur ce firmware, et la forme de sa réponse (octets bruts ou bloc
      IEEE 488.2 « #N... ») : les deux sont acceptés ;
    - les valeurs de EXPort:VIEW et EXPort:IMAGe ;
    - le dossier du fichier temporaire sur le disque de l'oscillo.
"""
from __future__ import annotations

import random
import re
import struct
import time
import zlib
from dataclasses import asdict, dataclass

# contenu de l'image : libellé affiché -> valeur de EXPort:VIEW. Sur le DPO7054C
# (1024 x 768) : FULLSCREEN = écran entier ; FULLNOMENU = sans la barre de menus du haut
# (1024 x 736) mais avec les fenêtres de réglage ouvertes ; GRATICULE = graticule seul,
# échelles verticales et informations de déclenchement comprises. EXPort:READOuts
# (mesures dans ou hors du graticule) n'y change rien.
VIEW_GRATICULE = "Graticule seul (échelles et déclenchement)"
VIEWS = {
    "Écran complet (barre de menus comprise)": "FULLSCREEN",
    "Écran sans barre de menus (fenêtres de réglage comprises)": "FULLNOMENU",
    VIEW_GRATICULE: "GRATICULE",
}
# rendu : libellé affiché -> valeur de EXPort:IMAGe
IMAGES = {
    "Normal (fond noir)": "NORMAL",
    "Économie d'encre (fond blanc)": "INKSAVER",
}
FORMATS = ("PNG", "JPEG", "BMP")
EXTENSIONS = {"PNG": ".png", "JPEG": ".jpg", "BMP": ".bmp"}

LINK_SIMULATION = "Simulation"
LINK_GPIB = "GPIB"
LINK_LAN = "LAN (VXI-11)"
LINKS = (LINK_SIMULATION, LINK_GPIB, LINK_LAN)
DEFAULT_ADDRESS = 22
DEFAULT_HOST = "192.168.1.16"      # liaison Ethernet point à point du poste de mesure


def lan_resource(host: str) -> str:
    """
    Ressource VISA LAN (VXI-11, comme Keysight Connection Expert) : « 192.168.1.16 »
    -> « TCPIP0::192.168.1.16::inst0::INSTR » ; une ressource complète (« TCPIP… »)
    est gardée telle quelle.
    """
    text = (host or "").strip()
    if not text:
        raise InstrumentError("Adresse IP de l'oscilloscope non renseignée.")
    if any(c.isspace() for c in text):
        raise InstrumentError(f"Adresse IP « {text} » : espace en trop ?")
    if text.upper().startswith("TCPIP"):
        return text
    return f"TCPIP0::{text}::inst0::INSTR"

# fichier écrit puis effacé sur le disque de l'oscillo (extension ajoutée selon le format)
DEFAULT_REMOTE_FILE = "C:/Temp/TektroWizard"

TRIGGER_NORMAL = "NORMAL"

# méthode de capture, choisie à la première image (DPO7000.capture_method)
METHOD_EXPORT = "EXPort"            # DPO7054C (FV 10.5), DPO7054 (FV 5.3)
METHOD_HARDCOPY = "HARDCopy"        # TDS 7054 (FV 2.1.0) : EXPort inconnu
ESR_COMMAND_ERROR = 32              # bit 5 de *ESR? : commande inconnue
ESR_ERRORS = 0x3C                   # bits 2 à 5 : erreurs de requête, appareil, exécution, commande


class InstrumentError(Exception):
    pass


def scope_text(text: str) -> str:
    """
    Texte reçu de l'oscilloscope (décodé en latin-1) -> texte lisible : les noms de
    fichiers sont en Windows-1252 (« é » = 0xE9, « € » = 0x80). Les octets que
    Windows-1252 ne définit pas sont gardés tels quels (surrogateescape) : to_scope
    rend exactement les octets d'origine.
    """
    return text.encode("latin-1").decode("cp1252", "surrogateescape")


def to_scope(text: str) -> str:
    """Inverse de scope_text : texte à envoyer (encodé ensuite en latin-1 par PyVISA)."""
    return text.encode("cp1252", "surrogateescape").decode("latin-1")


class ReadCancelled(InstrumentError):
    """Lecture d'un fichier arrêtée à la demande de l'utilisateur."""


class Cancelled(Exception):
    """Surveillance arrêtée par l'utilisateur."""


@dataclass
class CaptureSettings:
    image_format: str = "PNG"
    view: str = VIEW_GRATICULE
    image: str = "Normal (fond noir)"
    remote_file: str = DEFAULT_REMOTE_FILE

    def validate(self) -> None:
        if self.image_format not in FORMATS:
            raise InstrumentError(f"Format d'image inconnu : {self.image_format}")
        if self.view not in VIEWS:
            raise InstrumentError(f"Contenu d'image inconnu : {self.view}")
        if self.image not in IMAGES:
            raise InstrumentError(f"Rendu d'image inconnu : {self.image}")
        if not self.remote_file.strip():
            raise InstrumentError("Fichier temporaire de l'oscilloscope non renseigné.")

    @property
    def extension(self) -> str:
        return EXTENSIONS[self.image_format]

    @property
    def remote_path(self) -> str:
        return self.remote_file.strip() + self.extension

    def to_dict(self) -> dict:
        return asdict(self)


# --------------------------------------------------------------------------- outils
def wait_until(condition, timeout: float | None, cancel=None, period: float = 0.15) -> bool:
    """
    Interroge condition() toutes les period secondes jusqu'à ce qu'elle soit vraie (True),
    ou jusqu'à timeout secondes (False ; None : sans limite). Lève Cancelled si cancel()
    devient vrai.
    """
    start = time.monotonic()
    while True:
        if cancel is not None and cancel():
            raise Cancelled()
        if condition():
            return True
        elapsed = time.monotonic() - start
        if timeout is not None and elapsed >= timeout:
            return False
        delay = period if timeout is None else min(period, max(timeout - elapsed, 0.0))
        time.sleep(delay)


def sleep(duration: float, cancel=None) -> None:
    """Pause annulable."""
    wait_until(lambda: False, duration, cancel)


def parse_block(data: bytes) -> bytes:
    """
    Contenu d'un fichier reçu de l'oscillo : bloc IEEE 488.2 « #<n><longueur><octets> »,
    « #0<octets> », ou octets bruts. Le caractère de fin éventuel est retiré.
    """
    if data[:1] == b"#" and len(data) >= 2 and data[1:2].isdigit():
        digits = int(data[1:2])
        if digits == 0:
            return trim_image(data[2:])
        size = int(data[2:2 + digits])
        body = data[2 + digits:2 + digits + size]
        if len(body) != size:
            raise InstrumentError(f"Fichier incomplet : {len(body)} octets reçus sur {size}.")
        return body
    return trim_image(data)


def trim_image(data: bytes) -> bytes:
    """Retire ce qui suit la fin d'une image PNG, JPEG ou BMP (caractère de fin GPIB)."""
    if data.startswith(b"\x89PNG"):
        end = data.rfind(b"IEND")
        if end >= 0:
            return data[:end + 8]             # « IEND » puis son CRC sur 4 octets
    elif data.startswith(b"\xff\xd8"):
        end = data.rfind(b"\xff\xd9")
        if end >= 0:
            return data[:end + 2]
    elif data.startswith(b"BM") and len(data) >= 6:
        size = struct.unpack("<I", data[2:6])[0]
        if 0 < size <= len(data):
            return data[:size]
    return data.rstrip(b"\r\n")


def image_complete(data: bytes) -> bool:
    """Vrai si data est une image PNG, JPEG ou BMP entière (fin de fichier présente)."""
    kind = image_format_of(data)
    if kind == "PNG":
        return data.endswith(b"IEND\xaeB`\x82")
    if kind == "JPEG":
        return data.endswith(b"\xff\xd9")
    if kind == "BMP":
        return len(data) >= 6 and struct.unpack("<I", data[2:6])[0] == len(data)
    return False


def image_size(data: bytes) -> tuple[int, int] | None:
    """(largeur, hauteur) d'une image PNG ou BMP, None sinon."""
    kind = image_format_of(data)
    if kind == "PNG" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if kind == "BMP" and len(data) >= 26:
        width, height = struct.unpack("<ii", data[18:26])
        return width, abs(height)
    return None


def image_format_of(data: bytes) -> str | None:
    """Format reconnu d'après les premiers octets, ou None."""
    if data.startswith(b"\x89PNG"):
        return "PNG"
    if data.startswith(b"\xff\xd8"):
        return "JPEG"
    if data.startswith(b"BM"):
        return "BMP"
    return None


# --------------------------------------------------------------------------- réglages
CHANNELS = ("CH1", "CH2", "CH3", "CH4")
GRATICULE_DIVISIONS = 10            # divisions horizontales de la grille

# réglage -> requête ; {ch} remplacé par CH1..CH4. À VALIDER sur l'appareil
# (tools/essai_liaison.py) : une requête inconnue de l'oscilloscope est écartée.
# Un tuple : variantes essayées dans l'ordre, la première qui répond est gardée (anciens
# firmwares : TDS 7054 FV 2.1.0 sans HORizontal:MODe:..., ni ZOOm:ZOOM1:..., 17/12/2026 ;
# variantes HORizontal:MAIn:SCAle?, HORizontal:RECOrdlength?, ZOOm:STATE? à valider).
HORIZONTAL_QUERIES = {
    "scale": ("HORizontal:MODe:SCAle?", "HORizontal:MAIn:SCAle?",
              "HORizontal:SCAle?"),                 # s / division
    "position": "HORizontal:POSition?",             # % de l'écran avant le déclenchement
    "delay_mode": "HORizontal:DELay:MODe?",
    "delay_time": "HORizontal:DELay:TIMe?",         # s
    "record_length": ("HORizontal:MODe:RECOrdlength?", "HORizontal:RECOrdlength?"),
}
CHANNEL_QUERIES = {
    "displayed": "SELect:{ch}?",
    "scale": "{ch}:SCAle?",                         # unités / division
    "position": "{ch}:POSition?",                   # divisions au-dessus du centre
    "offset": "{ch}:OFFSet?",                       # unités
    "unit": "{ch}:PRObe:UNIts?",                    # {ch}:YUNits? inconnue (FV 10.5.3)
    "label": "{ch}:LABel:NAMe?",
}
# vue zoomée (zoom 1)
# Sur ce firmware, les réglages du zoom sont par voie (ZOOm:ZOOM1:HORizontal:SCAle? et
# :POSition? restent sans réponse) ; l'échelle verticale y est un facteur de zoom (1.0).
ZOOM_QUERIES = {
    "state": ("ZOOm:ZOOM1:STATE?", "ZOOm:STATE?"),
}
ZOOM_CHANNEL_QUERIES = {
    "zoom_h_scale": "ZOOm:ZOOM1:{ch}:HORizontal:SCAle?",        # facteur de zoom (200)
    "zoom_h_position": "ZOOm:ZOOM1:{ch}:HORizontal:POSition?",  # % de l'acquisition (centre)
    "zoom_scale": "ZOOm:ZOOM1:{ch}:VERTical:SCAle?",            # facteur de zoom vertical
    "zoom_position": "ZOOm:ZOOM1:{ch}:VERTical:POSition?",      # divisions
}
TRIGGER_QUERIES = {
    "mode": "TRIGger:A:MODe?",
    "type": "TRIGger:A:TYPe?",
    "source": "TRIGger:A:EDGE:SOUrce?",
    "slope": "TRIGger:A:EDGE:SLOpe?",
}
_TEXT_FIELDS = {"delay_mode", "unit", "label", "mode", "type", "source", "slope", "state"}


def any_channel(command: str) -> str:
    """Requête sans le numéro de voie : « CH2:SCAle? » -> « CH*:SCAle? »."""
    return re.sub(r"CH[1-4]", "CH*", command)


def strip_header(text: str) -> str:
    """
    Réponse sans son en-tête : un oscilloscope en HEADer ON (TDS 7054, FV 2.1.0) répond
    « :TRIGGER:A:MODE AUTO » au lieu de « AUTO ». Le réglage HEADer n'est pas modifié.
    """
    text = text.strip()
    if text.startswith(":") and " " in text:
        text = text.split(" ", 1)[1].strip()
    elif text.startswith("*") and " " in text:     # « *ESR 4 » (commandes communes)
        text = text.split(" ", 1)[1].strip()
    return text


def _answer(text: str):
    """Réponse de l'oscilloscope : en-tête éventuel retiré, nombre, booléen ou texte."""
    return strip_header(text).strip('"')


def _number(text):
    try:
        return float(text)
    except (TypeError, ValueError):
        return None


def _zoom_window(zoom: dict, channels: dict, horizontal: dict, width: float) -> None:
    """
    Temps de la vue zoomée, d'après les réglages horizontaux de zoom de la première voie
    affichée qui en a. L'échelle lue est un facteur de zoom si elle dépasse la base de
    temps principale (un zoom ne peut que resserrer), sinon des s/div. La position est le
    centre de la vue, en % de l'acquisition. Vérifié sur l'appareil (facteur 200).
    """
    for values in channels.values():
        scale, position = values.get("zoom_h_scale"), values.get("zoom_h_position")
        if values.get("displayed") and scale and position is not None:
            break
    else:
        return
    per_div = scale if scale <= horizontal["scale"] else horizontal["scale"] / scale
    center = horizontal["t_left"] + position / 100.0 * width
    zoom["scale"] = per_div
    zoom["t_left"] = center - GRATICULE_DIVISIONS / 2 * per_div
    zoom["t_right"] = center + GRATICULE_DIVISIONS / 2 * per_div


def read_state(query, old_first: bool = False) -> dict:
    """
    Réglages utiles à la numérisation d'une capture, lus par query(requête) -> texte, ou
    None si l'oscilloscope ne connaît pas la requête. Valeurs brutes, puis valeurs
    déduites (à valider sur l'appareil) :
        - voie : « zero_div », ordonnée du zéro en divisions au-dessus du centre de la
          grille (position - offset / échelle) ;
        - horizontal : « t_left » / « t_right », temps aux bords de la grille, le
          déclenchement étant à « position » % de la largeur (plus le retard s'il est actif)
          (vérifié sur les captures du 15/12/2026) ;
        - zoom : « scale » (s/div), « t_left » / « t_right » de la vue zoomée (_zoom_window).
    old_first : pour une requête à plusieurs formes (tuple, la récente d'abord), la
    récente essayée en dernier (ancien firmware : TDS 7054).
    """
    def read(commands, field):
        if isinstance(commands, str):
            commands = (commands,)
        elif old_first:
            commands = tuple(commands[1:]) + (commands[0],)
        for command in commands:
            text = query(command)
            if text is not None:
                value = _answer(text)
                return value if field in _TEXT_FIELDS else _number(value)
        return None

    horizontal = {k: read(q, k) for k, q in HORIZONTAL_QUERIES.items()}
    zoom = {k: read(q, k) for k, q in ZOOM_QUERIES.items()}
    zoom_on = str(zoom["state"]).upper() in ("1", "ON")
    channels = {}
    for ch in CHANNELS:
        values = {k: read(q.format(ch=ch), k) for k, q in CHANNEL_QUERIES.items()}
        if zoom_on:
            values.update({k: read(q.format(ch=ch), k)
                           for k, q in ZOOM_CHANNEL_QUERIES.items()})
        displayed = values.pop("displayed")
        values["displayed"] = None if displayed is None else bool(displayed)
        scale, position, offset = values["scale"], values["position"], values["offset"]
        if scale and position is not None:
            values["zero_div"] = position - (offset or 0.0) / scale
        channels[ch] = values
    trigger = {k: read(q, k) for k, q in TRIGGER_QUERIES.items()}

    scale, position = horizontal["scale"], horizontal["position"]
    if scale and position is not None:
        width = GRATICULE_DIVISIONS * scale
        delay = (horizontal["delay_time"] or 0.0) if str(
            horizontal["delay_mode"]).upper() in ("1", "ON") else 0.0
        horizontal["t_left"] = delay - position / 100.0 * width
        horizontal["t_right"] = horizontal["t_left"] + width
        if zoom_on:
            _zoom_window(zoom, channels, horizontal, width)
    return {"horizontal": horizontal, "zoom": zoom, "channels": channels,
            "trigger": trigger}


# --------------------------------------------------------------------------- appareil réel
class DPO7000:
    """
    DPO7054C via VISA (Keysight IO Libraries) : GPIB (interface 82357B) ou LAN (serveur
    VXI-11 de l'oscilloscope, ressource TCPIP0::<ip>::inst0::INSTR). Mêmes commandes.
    """

    TIMEOUT_MS = 20000          # le transfert d'une image prend de l'ordre d'une seconde
    STATE_TIMEOUT_MS = 2000     # réglages : une requête inconnue reste sans réponse
    # capture par HARDCopy : fichier écrit en 1 s environ après *OPC? (TDS 7054 ; avec
    # 0,3 s, la première lecture échouait : capture en 1,75 s, essai du 18/12/2026)
    HARDCOPY_FIRST_WAIT = 1.0           # s, avant la première lecture
    HARDCOPY_READ_TIMEOUT_MS = 1000     # fichier absent : READFile sans réponse
    HARDCOPY_RETRY = 0.2                # s, entre deux lectures
    HARDCOPY_MAX_WAIT = 10.0            # s, au-delà : échec
    CHUNK_SIZE = 1024 * 1024

    def __init__(self, address: int = DEFAULT_ADDRESS, board: int = 0,
                 resource: str | None = None):
        """resource : ressource VISA complète (LAN) ; sinon GPIB<board>::<address>."""
        self.resource = resource or f"GPIB{board}::{int(address)}::INSTR"
        self._rm = None
        self._inst = None
        self._saved_state = None
        self.unsupported: set[str] = set()      # requêtes restées sans réponse
        self.capture_method: str | None = None  # METHOD_EXPORT / METHOD_HARDCOPY
        self._hardcopy_saved = None             # (port, nom de fichier) d'origine
        self.timings: list[tuple[str, float]] = []  # étapes de la dernière capture (s)
        self._mark_time = 0.0

    # -- liaison
    def open(self) -> None:
        try:
            import pyvisa
        except ImportError as error:
            raise InstrumentError("Le paquet pyvisa n'est pas installé.") from error
        try:
            self._rm = pyvisa.ResourceManager()
            self._inst = self._rm.open_resource(self.resource)
            self._inst.timeout = self.TIMEOUT_MS
            self._inst.chunk_size = self.CHUNK_SIZE
            self._inst.write_termination = "\n"
            self._inst.read_termination = "\n"
            # latin-1 : tout octet passe, sans perte (noms de fichiers accentués, voir
            # scope_text) ; PyVISA décode en ascii par défaut
            self._inst.encoding = "latin-1"
            self._inst.clear()                # vide une réponse restée en attente
        except Exception as error:
            self.close()
            hint = ""
            if self.resource.upper().startswith("TCPIP"):
                hint = ("\nVérifiez l'adresse IP (Keysight Connection Expert), le câble "
                        "Ethernet et que le serveur VXI-11 de l'oscilloscope est actif.")
            raise InstrumentError(f"Ouverture de {self.resource} impossible : {error}{hint}") \
                from error

    def close(self) -> None:
        """
        Rétablit les réglages d'impression (capture par HARDCopy), rend la main à la face
        avant (GTL) et ferme la liaison.
        """
        if self._inst is not None:
            try:
                self.restore_hardcopy()
            except InstrumentError:
                pass            # réglage d'impression non rétabli : sans conséquence
            try:
                from pyvisa import constants
                self._inst.control_ren(constants.RENLineOperation.address_gtl)
            except Exception:
                pass            # retour en local non critique
            try:
                self._inst.close()
            except Exception:
                pass
        # Le gestionnaire VISA n'est PAS fermé : PyVISA n'en a qu'un pour tout le
        # programme, et le fermer coupe toutes les liaisons ouvertes, y compris celle
        # d'un autre fil en pleine lecture (corruption mémoire, 0xc0000374, 18/12/2026).
        # PyVISA le ferme lui-même à la sortie.
        self._inst = self._rm = None

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()

    def _write(self, command: str) -> None:
        try:
            self._inst.write(command)
        except Exception as error:
            raise InstrumentError(f"Envoi de « {command} » impossible : {error}") from error

    def _query(self, command: str) -> str:
        try:
            return strip_header(self._inst.query(command))
        except Exception as error:
            raise InstrumentError(f"Pas de réponse à « {command} » : {error}") from error

    def _read_raw(self) -> bytes:
        """
        Octets bruts jusqu'à la fin du message (EOI). Le caractère de fin de lecture est
        désactivé le temps de la lecture : sinon VISA s'arrête au premier octet LF, et
        l'en-tête d'un PNG en contient un dès son 6e octet (« \\x89PNG\\r\\n »).
        """
        previous = self._inst.read_termination
        try:
            self._inst.read_termination = None
            return self._inst.read_raw()
        except Exception as error:
            raise InstrumentError(f"Lecture du fichier impossible : {error}") from error
        finally:
            self._inst.read_termination = previous

    def _flush(self) -> None:
        """Vide la sortie de l'appareil après une lecture incomplète (device clear)."""
        try:
            self._inst.clear()
        except Exception:
            pass

    def _optional_query(self, command: str) -> str | None:
        """
        Réponse, ou None si l'oscilloscope ne répond pas (requête inconnue de ce firmware) :
        la requête n'est plus envoyée ensuite, pour aucune voie (« CH* »), et la liaison
        est resynchronisée.
        """
        if any_channel(command) in self.unsupported:
            return None
        previous = self._inst.timeout
        try:
            self._inst.timeout = self.STATE_TIMEOUT_MS
            return strip_header(self._inst.query(command))
        except Exception:
            self.unsupported.add(any_channel(command))
            self._flush()
            try:
                self._inst.write("*CLS")
            except Exception:
                pass
            return None
        finally:
            self._inst.timeout = previous

    # -- commandes
    def identify(self) -> str:
        return self._query("*IDN?")

    def scope_state(self) -> dict:
        """Réglages des voies, de la base de temps et du déclenchement (voir read_state)."""
        # ancien firmware (capture par HARDCopy) : anciennes formes des requêtes d'abord,
        # sinon 2 s perdues par requête inconnue à la première image de chaque liaison
        return read_state(self._optional_query,
                          old_first=self.capture_method == METHOD_HARDCOPY)

    def trigger_mode(self) -> str:
        """AUTO ou NORMAL."""
        mode = self._query("TRIGger:A:MODe?").upper()
        return TRIGGER_NORMAL if mode.startswith("NORM") else mode

    def set_trigger_normal(self) -> None:
        self._write("TRIGger:A:MODe NORMal")

    def prepare(self) -> None:
        """Mémorise l'état d'acquisition, rétabli par restore() en fin de surveillance."""
        self._saved_state = (self._query("ACQuire:STOPAfter?"),
                             self._query("ACQuire:STATE?"))
        self._write("*CLS")

    def restore(self) -> None:
        if self._saved_state is None:
            return
        stop_after, state = self._saved_state
        self._saved_state = None
        self._write(f"ACQuire:STOPAfter {stop_after}")
        self._write(f"ACQuire:STATE {state}")

    def arm(self) -> None:
        """Acquisition unique : l'oscillo attend le prochain déclenchement."""
        self._write("ACQuire:STOPAfter SEQuence")
        self._write("ACQuire:STATE RUN")

    def disarm(self) -> None:
        self._write("ACQuire:STATE STOP")

    def is_triggered(self) -> bool:
        """Vrai quand l'acquisition armée par arm() est terminée."""
        return self._query("ACQuire:STATE?").strip() in ("0", "STOP", "OFF")

    def is_running(self) -> bool:
        """Acquisition en cours (armée, en attente d'un déclenchement)."""
        return not self.is_triggered()

    def is_single(self) -> bool:
        """Mode Single réglé sur l'oscilloscope (une acquisition puis arrêt)."""
        return self._query("ACQuire:STOPAfter?").strip().upper().startswith("SEQ")

    def screenshot(self, settings: CaptureSettings) -> bytes:
        """
        Image de l'écran. Par EXPort (format et contenu demandés) ; si l'oscilloscope ne
        connaît pas EXPort (TDS 7054, FV 2.1.0), par HARDCopy vers un fichier : écran
        entier en PNG, quels que soient les réglages. Méthode choisie à la première image.
        """
        settings.validate()
        self.timings = []
        self._mark_time = time.monotonic()
        if self.capture_method is None:
            self.capture_method = self._detect_method(settings)
            self._mark(f"choix de la méthode ({self.capture_method})")
        if self.capture_method == METHOD_HARDCOPY:
            return self._hardcopy(settings)
        path = settings.remote_path
        self._make_folder(path)
        for command in (f"EXPort:FORMat {settings.image_format}",
                        f"EXPort:VIEW {VIEWS[settings.view]}",
                        f"EXPort:IMAGe {IMAGES[settings.image]}",
                        f'EXPort:FILEName "{path}"',
                        "EXPort STARt"):
            self._write(command)
        self._mark("EXPort (réglages, STARt)")
        self._query("*OPC?")                  # attend que le fichier soit écrit
        self._mark("*OPC?")
        return self._fetch(path)

    def _mark(self, label: str) -> None:
        """Durée de l'étape terminée (timings : détail de la dernière capture)."""
        now = time.monotonic()
        self.timings.append((label, now - self._mark_time))
        self._mark_time = now

    def _make_folder(self, path: str) -> None:
        folder = path.rsplit("/", 1)[0] if "/" in path else ""
        if folder:
            # erreur sans conséquence si le dossier existe : effacée par *CLS
            self._write(f'FILESystem:MKDir "{folder}"')
            self._write("*CLS")

    def _detect_method(self, settings: CaptureSettings) -> str:
        """EXPort, sauf si l'oscilloscope le refuse (commande inconnue dans *ESR?)."""
        self._write("*CLS")
        self._write(f"EXPort:FORMat {settings.image_format}")
        try:
            esr = int(float(self._query("*ESR?")))
        except ValueError:
            esr = 0
        self._write("*CLS")
        return METHOD_HARDCOPY if esr & ESR_COMMAND_ERROR else METHOD_EXPORT

    def _fetch(self, path: str, timeout_ms: int | None = None) -> bytes:
        """
        Fichier de l'oscilloscope lu (image complète exigée), puis effacé. timeout_ms :
        délai de la lecture (un fichier absent reste sans réponse).
        """
        self._write(f'FILESystem:READFile "{path}"')
        previous = self._inst.timeout
        try:
            if timeout_ms is not None:
                self._inst.timeout = timeout_ms
            data = parse_block(self._read_raw())
        except InstrumentError as error:
            self._mark(f"READFile sans réponse ({str(error)[:60]})")
            self._flush()
            raise
        finally:
            self._inst.timeout = previous
        self._mark(f"READFile ({len(data)} octets)")
        if not image_complete(data):
            self._flush()
            raise InstrumentError(f"Image reçue incomplète ou illisible ({len(data)} "
                                  f"octets, début : {data[:16]!r}).")
        self._write(f'FILESystem:DELEte "{path}"')
        self._mark("effacement du fichier")
        return data

    def _hardcopy(self, settings: CaptureSettings) -> bytes:
        """
        Capture des anciens firmwares (validée sur le TDS 7054 le 17/12/2026) : HARDCopy
        vers un fichier, écran entier, PNG 640 x 480 (HARDCopy:FORMat inconnu, extension
        sans effet). Le fichier est effacé AVANT l'impression : un fichier existant n'est
        pas remplacé (essai : ancienne image relue). Réglages d'impression d'origine
        relevés une fois, rétablis par restore_hardcopy().
        """
        path = settings.remote_file.strip() + EXTENSIONS["PNG"]
        if self._hardcopy_saved is None:
            self._hardcopy_saved = (self._optional_query("HARDCopy:PORT?"),
                                    self._optional_query("HARDCopy:FILEName?"))
            self._mark("réglages d'impression relevés")
        self._make_folder(path)
        self._write(f'FILESystem:DELEte "{path}"')
        self._write("*CLS")                   # fichier absent : erreur effacée
        self._mark("dossier, effacement préalable")
        for command in ("HARDCopy:PORT FILE", f'HARDCopy:FILEName "{path}"',
                        "HARDCopy STARt"):
            self._write(command)
        self._mark("HARDCopy PORT, FILEName, STARt")
        self._query("*OPC?")
        self._mark("*OPC?")
        # *OPC? répond avant la fin de l'écriture (essai du 17/12/2026 : fichier créé à
        # 12:48:41, modifié à 12:48:42, READFile parti trop tôt resté sans réponse) :
        # lecture répétée, délai court, jusqu'à ce que le fichier soit là et complet
        time.sleep(self.HARDCOPY_FIRST_WAIT)
        self._mark("attente avant la première lecture")
        end = time.monotonic() + self.HARDCOPY_MAX_WAIT
        while True:
            try:
                return self._fetch(path, self.HARDCOPY_READ_TIMEOUT_MS)
            except InstrumentError as error:
                self._write("*CLS")
                if time.monotonic() >= end:
                    raise InstrumentError(
                        f"Image HARDCopy non lue après {self.HARDCOPY_MAX_WAIT:.0f} s "
                        f"({path}) : {error}") from error
                time.sleep(self.HARDCOPY_RETRY)
                self._mark("*CLS, attente avant relecture")

    def restore_hardcopy(self) -> None:
        """Port et nom de fichier d'impression rétablis tels qu'avant la première image."""
        if self._hardcopy_saved is None:
            return
        port, name = self._hardcopy_saved
        self._hardcopy_saved = None
        if port:
            self._write(f"HARDCopy:PORT {port}")
        if name:
            name = name.strip()
            if not name.startswith('"'):
                name = f'"{name}"'
            self._write(f"HARDCopy:FILEName {name}")


    # -- système de fichiers (explorateur, lecture seule : CWD et lectures seulement)
    # READFile : attente du premier morceau. DPO7054C (18/12/2026) : premier morceau en
    # moins d'une seconde jusqu'à 61 Mo (43,5 Mo/s), jamais rien à 71 Mo et au-delà,
    # même en 120 s : délai court, pour ne pas attendre en vain (un morceau de 1 Mo en
    # GPIB : quelques secondes)
    FILE_FIRST_TIMEOUT_MS = 15000
    # limite de READFile sur le DPO7054C (18/12/2026) : 66 391 365 octets lus,
    # 67 807 196 refusés, 64 Mio = 67 108 864 entre les deux
    FILE_LIMIT_TEXT = "64 Mio (67,1 Mo)"
    FILE_TIMEOUT_MS = 10000         # puis de chaque morceau suivant
    FILE_CHUNK = 1024 * 1024

    def fs_current(self) -> str | None:
        """Dossier courant (FILESystem:CWD?), None si l'oscilloscope ne le connaît pas."""
        answer = self._optional_query("FILESystem:CWD?")
        return None if answer is None else scope_text(answer.strip().strip('"'))

    def fs_change(self, path: str) -> bool:
        """
        Entre dans un dossier ; faux si l'oscilloscope le refuse (*ESR? 16, « No such
        directory » : fichier ou nom inexistant, dossier courant inchangé ; validé sur les
        DPO7054C et DPO7054 le 18/12/2026) ou s'il ne connaît pas CWD (TDS 7054).
        """
        self._write(f'FILESystem:CWD "{to_scope(path)}"')
        try:
            esr = int(float(self._query("*ESR?")))
        except ValueError:
            esr = 0
        return not esr & ESR_ERRORS

    def fs_list(self) -> list[str]:
        """Noms du dossier courant (FILESystem:DIR?), « . » et « .. » compris."""
        return [scope_text(name) for name in
                re.findall(r'"([^"]*)"', self._query("FILESystem:DIR?"))]

    def fs_read(self, path: str, timeout_ms: int | None = None) -> bytes:
        """Octets d'un fichier (FILESystem:READFile) ; sans réponse : InstrumentError."""
        data = bytearray()
        self.fs_read_to(path, data.extend, first_timeout_ms=timeout_ms)
        return bytes(data)

    def fs_read_to(self, path: str, write, progress=None, cancelled=None,
                   first_timeout_ms: int | None = None) -> int:
        """
        Fichier lu par morceaux de FILE_CHUNK octets, chacun passé à write(octets) dès
        reçu : un gros fichier (100 Mo et plus) ne tient pas tout en mémoire, et le délai
        s'applique à chaque morceau. Premier morceau : FILE_FIRST_TIMEOUT_MS (l'appareil
        peut préparer tout le fichier avant d'envoyer le premier octet) ; les suivants :
        FILE_TIMEOUT_MS. progress(octets reçus, secondes) après chaque morceau ;
        cancelled() vrai : liaison remise à zéro, ReadCancelled. Renvoie le nombre
        d'octets. Échec : InstrumentError disant combien d'octets étaient arrivés.
        """
        self._write(f'FILESystem:READFile "{to_scope(path)}"')
        previous = (self._inst.timeout, self._inst.read_termination)
        start = time.monotonic()
        total = 0
        try:
            self._inst.read_termination = None
            chunks = self._read_chunks(first_timeout_ms or self.FILE_FIRST_TIMEOUT_MS,
                                       self.FILE_TIMEOUT_MS)
            while True:
                try:
                    chunk = next(chunks)
                except StopIteration:
                    return total
                except Exception as error:
                    elapsed = time.monotonic() - start
                    self._flush()
                    where = ("avant le premier octet" if not total else
                             f"après {total / 1e6:.1f} Mo reçus")
                    events = self._scope_events()
                    hint = ("" if total else
                            "\nFichier probablement trop gros : l'oscilloscope n'envoie "
                            f"pas les fichiers de plus de {self.FILE_LIMIT_TEXT}. "
                            "Copiez-le par le partage de fichiers Windows.")
                    raise InstrumentError(
                        f"Lecture de {path} impossible {where}, au bout de "
                        f"{elapsed:.0f} s (fichier absent, dossier, fichier trop gros ou "
                        f"délai dépassé) : {error}"
                        + (f"\nMessage de l'oscilloscope : {events}" if events else "")
                        + hint) from error
                write(chunk)
                total += len(chunk)
                if progress is not None:
                    progress(total, time.monotonic() - start)
                if cancelled is not None and cancelled():
                    chunks.close()
                    self._flush()
                    raise ReadCancelled(f"Lecture de {path} annulée après "
                                        f"{total / 1e6:.1f} Mo.")
        finally:
            self._inst.timeout, self._inst.read_termination = previous

    def _scope_events(self) -> str:
        """Erreurs en attente sur l'oscilloscope (ALLEv?), vide s'il n'y en a pas."""
        answer = self._optional_query("ALLEv?")
        if not answer or answer.strip().startswith("0,"):
            return ""
        return answer.strip()

    def _read_chunks(self, first_timeout_ms: int, timeout_ms: int):
        """Morceaux d'un message jusqu'à sa fin (EOI), comme read_raw de PyVISA."""
        inst = self._inst
        inst.timeout = first_timeout_ms
        if not hasattr(inst, "visalib"):        # ressource simulée des tests
            yield bytes(inst.read_raw())
            return
        from pyvisa import constants
        more = constants.StatusCode.success_max_count_read
        status = more
        with inst.ignore_warning(constants.StatusCode.success_device_not_present, more):
            while status == more:
                chunk, status = inst.visalib.read(inst.session, self.FILE_CHUNK)
                inst.timeout = timeout_ms
                yield bytes(chunk)

    def fs_clear(self) -> None:
        """Erreurs laissées par les essais d'entrée dans un fichier effacées (*CLS)."""
        self._write("*CLS")


# --------------------------------------------------------------------------- simulation
class SimulatedScope:
    """
    Faux DPO7054C : en mode NORMAL, un déclenchement survient au hasard 1 à 4 s après
    l'armement ; l'image est un oscillogramme généré (PNG, quel que soit le format choisi).
    """
    DELAY = (1.0, 4.0)
    WIDTH, HEIGHT = 640, 400

    def __init__(self, seed=None, trigger_mode: str = TRIGGER_NORMAL, delay=None,
                 single: bool = False):
        self._rng = random.Random(seed)
        self.mode = trigger_mode
        self.single = single            # mode Single réglé « sur l'appareil »
        self.delay = delay or self.DELAY
        self._fires_at = None
        self.count = 0
        self.capture_method = METHOD_EXPORT

    def open(self) -> None:
        pass

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        pass

    def identify(self) -> str:
        return "TEKTRONIX,DPO7054C,SIMULATION,CF:91.1CT FV:10.5.3 Build 1"

    def trigger_mode(self) -> str:
        return self.mode

    def set_trigger_normal(self) -> None:
        self.mode = TRIGGER_NORMAL

    def prepare(self) -> None:
        pass

    def restore(self) -> None:
        self._fires_at = None

    def arm(self) -> None:
        self._fires_at = time.monotonic() + self._rng.uniform(*self.delay)

    def disarm(self) -> None:
        self._fires_at = None

    def is_triggered(self) -> bool:
        return self._fires_at is not None and time.monotonic() >= self._fires_at

    def is_running(self) -> bool:
        return self._fires_at is not None and time.monotonic() < self._fires_at

    def is_single(self) -> bool:
        return self.single

    # -- système de fichiers simulé (explorateur)
    FILES = {"C:/": {"TekScope": {"Waveforms": {"essai.wfm": b"WFM" * 1000,
                                                "longue.csv": b"0.0,0.0\r\n" * 30000},
                                  "Setups": {"reglage.set": b"TRIGGER:A:MODE NORMAL"},
                                  "Masks": {}},
                     "Temp": {},
                     "TEK.xml": b"<tek/>",
                     "TestResult.txt": b"OK"}}

    def _fs_node(self, path: str):
        node = self.FILES["C:/"]
        for part in [p for p in path.replace("\\", "/")[2:].split("/") if p]:
            if not isinstance(node, dict) or part not in node:
                return None
            node = node[part]
        return node

    def fs_current(self) -> str | None:
        return getattr(self, "_fs_cwd", "C:/")

    def fs_change(self, path: str) -> bool:
        if isinstance(self._fs_node(path), dict):
            self._fs_cwd = path
            return True
        return False

    def fs_list(self) -> list[str]:
        node = self._fs_node(self.fs_current())
        return ([] if self.fs_current().rstrip("/") == "C:" else [".", ".."]) + list(node)

    def fs_read(self, path: str, timeout_ms=None) -> bytes:
        data = bytearray()
        self.fs_read_to(path, data.extend)
        return bytes(data)

    def fs_read_to(self, path: str, write, progress=None, cancelled=None,
                   first_timeout_ms=None) -> int:
        data = self._fs_node(path)
        if not isinstance(data, bytes):
            raise InstrumentError(f"Lecture de {path} impossible avant le premier octet "
                                  "(fichier absent, dossier ou délai dépassé).")
        step = 64 * 1024
        for start in range(0, max(len(data), 1), step):
            write(data[start:start + step])
            done = min(start + step, len(data))
            if progress is not None:
                progress(done, 0.0)
            if cancelled is not None and cancelled() and done < len(data):
                raise ReadCancelled(f"Lecture de {path} annulée après {done / 1e6:.1f} Mo.")
        return len(data)

    def fs_clear(self) -> None:
        pass

    def press_single(self) -> None:
        """Tests : l'utilisateur appuie sur Single (réarmement depuis la face avant)."""
        self.arm()

    ANSWERS = {"HORizontal:MODe:SCAle?": "1.0E-6", "HORizontal:POSition?": "20.0",
               "HORizontal:DELay:MODe?": "0", "HORizontal:DELay:TIMe?": "0.0",
               "HORizontal:MODe:RECOrdlength?": "5000", "SELect:CH1?": "1",
               "CH1:SCAle?": "1.0", "CH1:POSition?": "0.0", "CH1:OFFSet?": "0.0",
               "CH1:LABel:NAMe?": '""', "TRIGger:A:TYPe?": "EDGE",
               "TRIGger:A:EDGE:SOUrce?": "CH1", "TRIGger:A:EDGE:SLOpe?": "RISE",
               "ZOOm:ZOOM1:STATE?": "0", "CH1:PRObe:UNIts?": '"V"'}

    def scope_state(self) -> dict:
        answers = dict(self.ANSWERS, **{"TRIGger:A:MODe?": self.mode})
        for ch in CHANNELS[1:]:
            answers[f"SELect:{ch}?"] = "0"
        return read_state(answers.get)

    def screenshot(self, settings: CaptureSettings) -> bytes:
        settings.validate()
        self.count += 1
        return simulated_png(self.WIDTH, self.HEIGHT, self._rng.uniform(1.5, 4.0),
                             self._rng.uniform(0.0, 6.28),
                             white=IMAGES[settings.image] == "INKSAVER")


def simulated_png(width: int, height: int, periods: float, phase: float,
                  white: bool = False) -> bytes:
    """Oscillogramme : graticule 10 x 8 et une sinusoïde amortie, en PNG (sans numpy)."""
    import math
    background = (255, 255, 255) if white else (0, 0, 0)
    grid = (190, 190, 190) if white else (70, 70, 70)
    trace = (200, 150, 0) if white else (255, 220, 0)
    rows = [bytearray(bytes(background) * width) for _ in range(height)]

    def put(x, y, color):
        if 0 <= x < width and 0 <= y < height:
            rows[y][3 * x:3 * x + 3] = bytes(color)

    for i in range(11):
        x = min(i * width // 10, width - 1)
        for y in range(0, height, 3):
            put(x, y, grid)
    for j in range(9):
        y = min(j * height // 8, height - 1)
        for x in range(0, width, 3):
            put(x, y, grid)
    previous = None
    for x in range(width):
        t = x / width
        value = math.exp(-2.5 * t) * math.sin(2 * math.pi * periods * t + phase)
        y = int(height / 2 - value * height * 0.38)
        span = range(min(y, previous), max(y, previous) + 1) if previous is not None else (y,)
        for yy in span:
            put(x, yy, trace)
            put(x, yy + 1, trace)
        previous = y

    raw = b"".join(b"\x00" + bytes(row) for row in rows)

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (struct.pack(">I", len(body)) + kind + body
                + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF))

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def open_instrument(link: str, address: int = DEFAULT_ADDRESS, host: str = DEFAULT_HOST):
    """Oscilloscope (non encore ouvert) pour le type de liaison choisi."""
    if link == LINK_SIMULATION:
        return SimulatedScope()
    if link == LINK_GPIB:
        return DPO7000(address)
    if link == LINK_LAN:
        return DPO7000(resource=lan_resource(host))
    raise InstrumentError(f"Type de liaison inconnu : {link}")
