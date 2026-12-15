# tools/essai_liaison.py
"""
Essai pas à pas de la liaison GPIB avec le DPO7054C, sans interface : à lancer une fois
l'oscilloscope branché, avant d'utiliser l'application. Chaque étape affiche ce qu'elle
envoie et ce qu'elle reçoit ; une étape en échec n'empêche pas les suivantes.

    python tools\\essai_liaison.py                    (adresse 22)
    python tools\\essai_liaison.py --adresse 22 --sortie essai.png

Étapes : identification, mode de déclenchement, une capture d'écran par contenu
(EXPort + READFile),
puis une acquisition unique : armer et attendre un déclenchement (Ctrl+C pour passer).
"""
import argparse
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from instrument.dpo7000 import (DEFAULT_REMOTE_FILE, DPO7000, CaptureSettings,  # noqa: E402
                                VIEWS, InstrumentError, image_format_of)


def step(title, action):
    print(f"\n=== {title}")
    start = time.monotonic()
    try:
        result = action()
    except KeyboardInterrupt:
        print("    passé (Ctrl+C)")
        return None
    except InstrumentError as error:
        print(f"    ÉCHEC : {error}")
        return None
    print(f"    OK ({time.monotonic() - start:.2f} s) : {result!r}"[:300])
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--adresse", type=int, default=22)
    parser.add_argument("--fichier-distant", default=DEFAULT_REMOTE_FILE,
                        help="fichier temporaire sur le disque de l'oscilloscope")
    parser.add_argument("--sortie", default="essai_capture",
                        help="image enregistrée sur ce poste (extension ajoutée)")
    args = parser.parse_args(argv)

    scope = DPO7000(args.adresse)
    print(f"Ouverture de {scope.resource}")
    try:
        scope.open()
    except InstrumentError as error:
        print(f"ÉCHEC : {error}")
        return 1
    try:
        step("Identification (*IDN?)", scope.identify)
        step("Mode de déclenchement (TRIGger:A:MODe?)", scope.trigger_mode)
        step("État d'acquisition (ACQuire:STOPAfter?, ACQuire:STATE?)",
             lambda: (scope._query("ACQuire:STOPAfter?"), scope._query("ACQuire:STATE?")))

        # une image par contenu proposé (valide les valeurs de EXPort:VIEW)
        for number, view in enumerate(VIEWS, start=1):
            settings = CaptureSettings(view=view, remote_file=args.fichier_distant)
            data = step(f"Capture d'écran PNG « {view} » via {settings.remote_path}",
                        lambda: scope.screenshot(settings))
            if data:
                path = pathlib.Path(f"{args.sortie}_{number}{settings.extension}")
                path.write_bytes(data)
                print(f"    {len(data)} octets, format {image_format_of(data)}, "
                      f"enregistré dans {path.resolve()}")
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
