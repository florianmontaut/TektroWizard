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
"""
import argparse
import json
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from instrument import discovery                                           # noqa: E402
from instrument.dpo7000 import (DEFAULT_REMOTE_FILE, DPO7000, CaptureSettings,  # noqa: E402
                                VIEWS, InstrumentError, image_format_of,
                                image_size, lan_resource)


def step(title, action):
    print(f"\n=== {title}")
    start = time.monotonic()
    try:
        result = action()
        shown = result
        if isinstance(result, tuple) and result and isinstance(result[0], bytes):
            shown = f"{len(result[0])} octets"     # pas d'image en clair à l'écran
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
    """Une image par contenu (EXPort:VIEW) : valeur relue à l'appareil, dimensions."""
    for number, view in enumerate(VIEWS, start=1):
        settings = CaptureSettings(view=view, remote_file=args.fichier_distant)
        result = step(f"Capture n°{number} « {view} »",
                      lambda: (scope.screenshot(settings), scope._query("EXPort:VIEW?")))
        if result:
            data, view_back = result
            path = pathlib.Path(f"{args.sortie}_{number}{settings.extension}")
            path.write_bytes(data)
            print(f"    relu : VIEW={view_back}")
            print(f"    {describe(data)} -> {path.resolve()}")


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
