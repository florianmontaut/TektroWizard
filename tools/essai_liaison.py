# tools/essai_liaison.py
"""
Essai pas à pas de la liaison GPIB ou LAN avec le DPO7054C, sans interface : à lancer une fois
l'oscilloscope branché, avant d'utiliser l'application. Chaque étape affiche ce qu'elle
envoie et ce qu'elle reçoit ; une étape en échec n'empêche pas les suivantes.

    python tools\\essai_liaison.py                    (adresse 22)
    python tools\\essai_liaison.py --adresse 22 --sortie essai.png
    python tools\\essai_liaison.py --ip 192.168.1.16      (LAN, serveur VXI-11)
    python tools\\essai_liaison.py --recherche          (oscilloscopes qui répondent)

Étapes : identification, mode de déclenchement, une capture d'écran par contenu
(EXPort:VIEW relu à l'appareil, dimensions de l'image), réglages des voies et de la base
de temps (enregistrés avec chaque image par l'application),
système de fichiers (dossier courant, liste, place libre : base de l'explorateur
distant), puis une acquisition unique : armer et attendre un déclenchement (Ctrl+C pour
passer).

    python tools\\essai_liaison.py --ip 192.168.1.3 --dossier "C:/TekScope"
    python tools\\essai_liaison.py --ip 192.168.1.3 --diagnostic   (capture pas à pas)
    python tools\\essai_liaison.py --ip 192.168.1.16 --sonde-dossiers   (dossier ou fichier ?)
"""
import argparse
import json
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from instrument import discovery                                           # noqa: E402
from instrument.dpo7000 import (DEFAULT_REMOTE_FILE, DPO7000, EXTENSIONS,  # noqa: E402
                                METHOD_EXPORT, METHOD_HARDCOPY, VIEWS, CaptureSettings,
                                InstrumentError, image_format_of,
                                image_size, lan_resource)


def step(title, action):
    print(f"\n=== {title}")
    start = time.monotonic()
    try:
        result = action()
        shown = result
        if isinstance(result, bytes):
            shown = f"{len(result)} octets"        # pas d'image en clair à l'écran
        elif isinstance(result, tuple) and result and isinstance(result[0], bytes):
            shown = f"{len(result[0])} octets"
    except KeyboardInterrupt:
        print("    passé (Ctrl+C)")
        return None
    except InstrumentError as error:
        print(f"    ÉCHEC : {error}")
        return None
    print(f"    OK ({time.monotonic() - start:.2f} s) : {shown!r}"[:300])
    return result


def describe(data: bytes) -> str:
    size = image_size(data)
    dims = f"{size[0]} x {size[1]} px, " if size else ""
    return f"{dims}{len(data)} octets, format {image_format_of(data)}"


def capture_views(scope, args) -> None:
    """
    Une image par contenu (EXPort:VIEW) : valeur relue à l'appareil, dimensions. Ancien
    firmware (capture par HARDCopy : écran entier seulement) : une seule image.
    """
    for number, view in enumerate(VIEWS, start=1):
        settings = CaptureSettings(view=view, remote_file=args.fichier_distant)
        result = step(f"Capture n°{number} « {view} »",
                      lambda: (scope.screenshot(settings),
                               scope._query("EXPort:VIEW?")
                               if scope.capture_method == METHOD_EXPORT else "-"))
        print(f"    méthode de capture : {scope.capture_method}")
        show_timings(scope)
        if result:
            data, view_back = result
            kind = image_format_of(data) or settings.image_format
            path = pathlib.Path(f"{args.sortie}_{number}{EXTENSIONS[kind]}")
            path.write_bytes(data)
            print(f"    relu : VIEW={view_back}")
            print(f"    {describe(data)} -> {path.resolve()}")
        if scope.capture_method == METHOD_HARDCOPY:
            print("    HARDCopy : écran entier quel que soit le contenu demandé")
            # deuxième image : durée d'une capture courante (sans choix de méthode ni
            # relevé des réglages d'impression, faits à la première)
            again = step("Capture n°2 (HARDCopy, durée d'une capture courante)",
                         lambda: scope.screenshot(settings))
            show_timings(scope)
            if again:
                path = pathlib.Path(f"{args.sortie}_2.png")
                path.write_bytes(again)
                print(f"    {describe(again)} -> {path.resolve()}")
            break


def show_timings(scope) -> None:
    """Détail de la dernière capture : durée de chaque étape."""
    timings = getattr(scope, "timings", [])
    if not timings:
        return
    print(f"    détail ({sum(t for _, t in timings):.2f} s au total) :")
    for label, seconds in timings:
        print(f"      {seconds:6.3f} s  {label}")


def show_state(scope) -> None:
    """Réglages lus pour la numérisation (index.json de l'application), requête par requête."""
    print("\n=== Réglages de l'oscilloscope (enregistrés avec chaque image)")
    start = time.monotonic()
    try:
        state = scope.scope_state()
    except InstrumentError as error:
        print(f"    ÉCHEC : {error}")
        return
    print(f"    lus en {time.monotonic() - start:.2f} s")
    print("    horizontal : " + json.dumps(state["horizontal"], ensure_ascii=False))
    print("    zoom : " + json.dumps(state["zoom"], ensure_ascii=False))
    for name, values in state["channels"].items():
        print(f"    {name} : " + json.dumps(values, ensure_ascii=False))
    print("    déclenchement : " + json.dumps(state["trigger"], ensure_ascii=False))
    if scope.unsupported:
        print("    requêtes sans réponse (écartées) : " + ", ".join(sorted(scope.unsupported)))
    else:
        print("    toutes les requêtes ont répondu")


def show_files(scope, folder: str = "") -> None:
    """
    Commandes FILESystem (explorateur distant à venir) : réponses brutes affichées en
    entier, pour savoir ce que ce firmware donne (noms seuls, tailles, dossiers...).
    Requêtes sans réponse : délai court (2 s), sans arrêter l'essai.
    """
    def show(title, command):
        print(f"\n=== {title} ({command})")
        start = time.monotonic()
        answer = scope._optional_query(command)
        if answer is None:
            print("    sans réponse (inconnue de ce firmware ?)")
        else:
            print(f"    OK ({time.monotonic() - start:.2f} s), {len(answer)} caractères :")
            for line in answer.replace('","', '",\n"').splitlines()[:60]:
                print(f"    {line}")
        return answer

    start_dir = show("Dossier courant", "FILESystem:CWD?")
    show("Contenu du dossier courant", "FILESystem:DIR?")
    show("Liste détaillée (modèles récents seulement)", "FILESystem:LDIR?")
    show("Place libre", "FILESystem:FREESpace?")
    show("Résumé du système de fichiers", "FILESystem?")
    for target in [folder] if folder else ["C:/"]:
        print(f'\n=== Changement de dossier (FILESystem:CWD "{target}")')
        try:
            scope._write(f'FILESystem:CWD "{target}"')
        except InstrumentError as error:
            print(f"    ÉCHEC : {error}")
            continue
        show("Dossier courant après CWD", "FILESystem:CWD?")
        show(f"Contenu de {target}", "FILESystem:DIR?")
        show("Erreurs signalées (ALLEv?)", "ALLEv?")
    if start_dir:                             # dossier de départ rétabli
        try:
            scope._write(f"FILESystem:CWD {start_dir}")
        except InstrumentError:
            pass


def probe_folders(scope, folder: str = "C:/") -> None:
    """
    Explorateur distant : comment distinguer un dossier d'un fichier, DIR? ne donnant que
    des noms (DPO7054C, DPO7054, TDS 7054). Entrée (CWD) dans un dossier, un fichier et
    un nom inexistant pris dans « folder » : *ESR?, ALLEv?, CWD?, début de DIR? et son
    temps de réponse (un dossier commence par « . »). Puis READFile d'un dossier et d'un
    petit fichier, délai court. Lecture seule : changements de dossier et lectures ;
    dossier courant d'origine rétabli.
    """
    def query(command, timeout_ms=3000):
        """(réponse ou None, durée en s)."""
        previous = scope._inst.timeout
        start = time.monotonic()
        try:
            scope._inst.timeout = timeout_ms
            return scope._query(command), time.monotonic() - start
        except InstrumentError:
            scope._flush()
            return None, time.monotonic() - start
        finally:
            scope._inst.timeout = previous

    def events():
        esr, _ = query("*ESR?")
        allev, _ = query("ALLEv?")
        return f"*ESR? = {esr} ; ALLEv? = {allev}"

    def cwd(path):
        try:
            scope._write(f'FILESystem:CWD "{path}"')
        except InstrumentError as error:
            print(f'    CWD "{path}" : ÉCHEC à l\'envoi ({error})')
            return
        print(f'    CWD "{path}" -> {events()}')

    def listing(label):
        answer, seconds = query("FILESystem:DIR?")
        if answer is None:
            print(f"    DIR? ({label}) : sans réponse après {seconds:.2f} s")
            return []
        names = re.findall(r'"([^"]*)"', answer)
        shown = ", ".join(names[:8]) + (" ..." if len(names) > 8 else "")
        print(f"    DIR? ({label}) : {len(names)} noms en {seconds:.2f} s, commence par "
              f"« . » : {'OUI' if names[:1] == ['.'] else 'NON'} : {shown}")
        return names

    def read_file(path):
        previous = scope._inst.timeout
        start = time.monotonic()
        try:
            scope._write(f'FILESystem:READFile "{path}"')
            scope._inst.timeout = 3000
            data = scope._read_raw()
            print(f"    READFile {path} : {len(data)} octets en "
                  f"{time.monotonic() - start:.2f} s, début {data[:40]!r}")
        except InstrumentError as error:
            scope._flush()
            print(f"    READFile {path} : sans réponse après "
                  f"{time.monotonic() - start:.2f} s ({str(error)[:60]})")
        finally:
            scope._inst.timeout = previous
        print(f"    {events()}")

    def join(base, name):
        return base if not name else base.rstrip("/\\") + "/" + name

    print("\n=== Sonde des dossiers (lecture seule)")
    print(f"    erreurs en attente au départ : {events()}")
    original, _ = query("FILESystem:CWD?")
    print(f"    dossier courant d'origine : {original}")
    folder = folder or "C:/"

    print(f"\n--- Contenu de {folder}")
    cwd(folder)
    names = [n for n in listing(folder) if n not in (".", "..")]
    known_dirs = ("TekScope", "Temp", "temp", "Windows", "WINDOWS", "Users", "Tektronix")
    directory = next((n for n in known_dirs if n in names), None) or next(
        (n for n in names if "." not in n), None)
    small = (".txt", ".ini", ".xml", ".bat", ".set", ".log", ".reg")
    file = next((n for n in names if n.lower().endswith(small)), None) or next(
        (n for n in names if "." in n), None)
    missing = "TektroWizard_inexistant"
    print(f"    choisis : dossier {directory!r}, fichier {file!r}, inexistant {missing!r}")

    for label, name in (("dossier", directory), ("fichier", file),
                        ("nom inexistant", missing)):
        if not name:
            print(f"\n--- Entrée dans un {label} : aucun dans ce dossier")
            continue
        target = join(folder, name)
        print(f"\n--- Entrée dans un {label} : {target}")
        cwd(target)
        answer, _ = query("FILESystem:CWD?")
        print(f"    CWD? = {answer}")
        listing(label)
        cwd(folder)                           # retour au dossier de départ

    print("\n--- Lecture d'un dossier et d'un fichier (READFile, délai 3 s)")
    if directory:
        read_file(join(folder, directory))
    if file:
        read_file(join(folder, file))

    print("\n--- Dossier courant d'origine rétabli")
    if original:
        try:
            scope._write(f"FILESystem:CWD {original}")
        except InstrumentError as error:
            print(f"    ÉCHEC : {error}")
    answer, _ = query("FILESystem:CWD?")
    print(f"    CWD? = {answer}")


def diagnose_capture(scope, remote_file: str, output: str = "essai_capture") -> None:
    """
    Capture pas à pas, pour un firmware où elle échoue (TDS 7054, FV 2.1.0, essai du
    17/12/2026 : EXPort et FILESystem:CWD inconnus, DIR? limité à la racine, READFile
    accepté, HARDCopy PORT / FILEName / STARt acceptés mais pas HARDCopy:FORMat).
    Erreurs lues après chaque commande (*ESR?, ALLEv?). L'image écrite par HARDCopy est
    lue directement par READFile (DIR? ne voit que la racine), son format reconnu à ses
    premiers octets, une copie enregistrée sur ce poste, le fichier effacé de
    l'oscilloscope. HARDCopy STARt seulement si le port FILE est accepté (sinon il
    imprimerait) ; port d'origine rétabli.
    """
    def query(command, timeout_ms=3000):
        previous = scope._inst.timeout
        try:
            scope._inst.timeout = timeout_ms
            return scope._query(command)
        except InstrumentError as error:
            scope._flush()
            return f"(sans réponse : {str(error)[:80]})"
        finally:
            scope._inst.timeout = previous

    def events():
        return f"*ESR? = {query('*ESR?')} ; ALLEv? = {query('ALLEv?')}"

    def send(command):
        """Envoie, affiche les erreurs ; True si l'oscilloscope n'en signale aucune."""
        try:
            scope._write(command)
        except InstrumentError as error:
            print(f"    {command:<45} ÉCHEC d'envoi : {error}")
            return False
        esr = query("*ESR?")
        allev = query("ALLEv?")
        print(f"    {command:<45} *ESR? = {esr} ; ALLEv? = {allev}")
        return esr.strip() == "0"

    def read_file(path, timeout_ms=10000):
        """Octets de FILESystem:READFile, ou None (délai dépassé : fichier absent)."""
        previous = scope._inst.timeout
        start = time.monotonic()
        try:
            scope._write(f'FILESystem:READFile "{path}"')
            scope._inst.timeout = timeout_ms
            data = scope._read_raw()
            print(f"    READFile {path} : {len(data)} octets en "
                  f"{time.monotonic() - start:.2f} s, début {data[:24]!r}")
            return data
        except InstrumentError as error:
            scope._flush()
            print(f"    READFile {path} : ÉCHEC ({str(error)[:90]})")
            print(f"    {events()}")
            return None
        finally:
            scope._inst.timeout = previous

    print("\n=== Diagnostic de la capture")
    print(f"    erreurs en attente au départ : {events()}")

    print("\n--- 1. Lecture d'un fichier existant (READFile seul)")
    read_file("C:/AUTOEXEC.BAT", 5000)

    print("\n--- 2. Racine du disque (DIR?, liste entière)")
    root = query("FILESystem:DIR?")
    print(f"    {root}")
    names = {n.strip().strip('"').upper() for n in root.split(",")}
    for folder in ("TEMP", "TEKSCOPE", "TEKTRONIX", "MY DOCUMENTS"):
        print(f"    {folder:<13}: {'présent' if folder in names else 'absent'}")

    print("\n--- 3. Export de l'écran (EXPort)")
    if not send("EXPort:FORMat PNG"):
        print("    EXPort inconnu de ce firmware : étape abandonnée")
    else:
        path = f"{remote_file}.png"
        for command in ("EXPort:VIEW FULLSCREEN", f'EXPort:FILEName "{path}"',
                        "EXPort STARt"):
            send(command)
        print(f"    *OPC? = {query('*OPC?', 20000)}")
        if read_file(path) is not None:
            send(f'FILESystem:DELEte "{path}"')

    print("\n--- 4. Variante HARDCopy (anciens firmwares)")
    port = query("HARDCopy:PORT?")
    print(f"    HARDCopy:PORT? = {port}")
    if port.startswith("(sans"):
        print("    HARDCopy inconnu : variante abandonnée")
        return
    for info in ("HARDCopy:FILEName?", "HARDCopy:FORMat?", "HARDCopy:LAYout?",
                 "HARDCopy:PALEtte?", "HARDCopy:VIEW?", "HARDCopy:INKSaver?"):
        print(f"    {info:<22} = {query(info)}")
    send("HARDCopy:PORT FILE")
    if not query("HARDCopy:PORT?").upper().startswith("FILE"):
        print("    port FILE refusé : pas de HARDCopy STARt (il imprimerait)")
    else:
        # racine (visible par DIR?), extensions .png / .bmp, puis le dossier de la veille
        # (C:/Temp/TektroWizard_hc.png peut y être resté : lu puis effacé)
        folder = remote_file.rsplit("/", 1)[0]
        for number, path in enumerate(("C:/TektroWizard_hc.png", "C:/TektroWizard_hc.bmp",
                                       f"{folder}/TektroWizard_hc.png"), 1):
            print(f"\n    essai {number} : {path}")
            send(f'HARDCopy:FILEName "{path}"')
            start = time.monotonic()
            send("HARDCopy STARt")
            print(f"    *OPC? = {query('*OPC?', 30000)} "
                  f"({time.monotonic() - start:.2f} s après STARt)")
            if path.startswith("C:/TektroWizard"):
                name = path[3:].upper()
                listed = query("FILESystem:DIR?").upper()
                print(f"    dans DIR? : {'OUI' if chr(34) + name + chr(34) in listed else 'NON'}")
            data = read_file(path)
            if data is None:
                continue
            print(f"    image : {describe(data)}")
            kind = image_format_of(data)
            if kind:
                local = pathlib.Path(f"{output}_hardcopy_{number}.{kind.lower()}")
                local.write_bytes(data)
                print(f"    copie enregistrée : {local.resolve()}")
            send(f'FILESystem:DELEte "{path}"')
    send(f"HARDCopy:PORT {port}")          # port d'origine rétabli


def search(host: str = "") -> int:
    """Recherche (diffusion sur chaque carte du PC, plus host s'il est donné)."""
    print("Cartes du PC :", ", ".join(discovery.local_addresses()) or "aucune")
    hosts = [host] if host and not host.upper().startswith("TCPIP") else []
    found = step("Serveurs VXI-11 (portmapper, UDP 111)",
                 lambda: discovery.discover(hosts=hosts, timeout=2.0)) or []
    for ip in found:
        step(f"*IDN? de {ip}", lambda: _idn(DPO7000(resource=lan_resource(ip))))
    gpib = step("Adresses GPIB (VISA)", discovery.gpib_addresses) or []
    for address in gpib:
        step(f"*IDN? de GPIB {address}", lambda: _idn(DPO7000(address)))
    if not found and not gpib:
        print("\nAucun appareil : câble, adresse IP du PC (même sous-réseau), serveur "
              "VXI-11 de l'oscilloscope, pare-feu du PC (réponses UDP du port 111).")
    return 0


def _idn(scope) -> str:
    with scope:
        return scope.identify()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--adresse", type=int, default=22, help="adresse GPIB")
    parser.add_argument("--ip", default="",
                        help="liaison LAN : adresse IP ou ressource TCPIP0::…::INSTR")
    parser.add_argument("--recherche", action="store_true",
                        help="cherche les serveurs VXI-11 du réseau et les appareils GPIB, "
                             "affiche leur identité, puis s'arrête")
    parser.add_argument("--dossier", default="",
                        help="dossier de l'oscilloscope à lister (par défaut C:/)")
    parser.add_argument("--fichiers", action="store_true",
                        help="étape « système de fichiers » seule (identification "
                             "comprise), sans capture ni acquisition")
    parser.add_argument("--sonde-dossiers", action="store_true",
                        help="explorateur : distinguer dossiers et fichiers (CWD, DIR?, "
                             "READFile) dans --dossier (C:/ par défaut), sans le reste")
    parser.add_argument("--diagnostic", action="store_true",
                        help="capture pas à pas (erreurs après chaque commande, lecture "
                             "de fichier seule, variante HARDCopy), sans le reste")
    parser.add_argument("--fichier-distant", default=DEFAULT_REMOTE_FILE,
                        help="fichier temporaire sur le disque de l'oscilloscope")
    parser.add_argument("--sortie", default="essai_capture",
                        help="image enregistrée sur ce poste (extension ajoutée)")
    args = parser.parse_args(argv)
    if args.recherche:
        return search(args.ip)

    try:
        scope = (DPO7000(resource=lan_resource(args.ip)) if args.ip
                 else DPO7000(args.adresse))
    except InstrumentError as error:
        print(f"ÉCHEC : {error}")
        return 1
    print(f"Ouverture de {scope.resource}")
    try:
        scope.open()
    except InstrumentError as error:
        print(f"ÉCHEC : {error}")
        return 1
    try:
        step("Identification (*IDN?)", scope.identify)
        if args.fichiers:
            show_files(scope, args.dossier)
            return 0
        if args.sonde_dossiers:
            probe_folders(scope, args.dossier or "C:/")
            return 0
        if args.diagnostic:
            diagnose_capture(scope, args.fichier_distant, args.sortie)
            return 0
        step("Mode de déclenchement (TRIGger:A:MODe?)", scope.trigger_mode)
        step("État d'acquisition (ACQuire:STOPAfter?, ACQuire:STATE?)",
             lambda: (scope._query("ACQuire:STOPAfter?"), scope._query("ACQuire:STATE?")))

        capture_views(scope, args)
        show_state(scope)
        show_files(scope, args.dossier)
        step("Erreurs signalées par l'oscilloscope (ALLEv?)",
             lambda: scope._query("ALLEv?"))

        print("\n=== Acquisition unique : déclenchez l'oscilloscope (Ctrl+C pour passer)")
        try:
            scope.prepare()
            scope.arm()
            start = time.monotonic()
            while not scope.is_triggered():
                time.sleep(0.15)
            print(f"    déclenchement détecté après {time.monotonic() - start:.1f} s")
        except KeyboardInterrupt:
            print("    passé (Ctrl+C)")
            scope.disarm()
        except InstrumentError as error:
            print(f"    ÉCHEC : {error}")
        finally:
            try:
                scope.restore()
            except InstrumentError as error:
                print(f"    restauration de l'état d'acquisition impossible : {error}")
    finally:
        scope.close()
    print("\nTerminé.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
