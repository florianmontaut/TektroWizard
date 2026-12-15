# tools/essai_liaison.py
"""
Essai pas à pas de la liaison GPIB avec le DPO7054C, sans interface : à lancer une fois
l'oscilloscope branché, avant d'utiliser l'application. Chaque étape affiche ce qu'elle
envoie et ce qu'elle reçoit ; une étape en échec n'empêche pas les suivantes.

    python tools\\essai_liaison.py                    (adresse 22)
    python tools\\essai_liaison.py --adresse 22 --sortie essai.png

Étapes : identification, mode de déclenchement, une capture d'écran par contenu et par
position des mesures (EXPort:VIEW x EXPort:READOuts, valeurs relues à l'appareil),
puis une acquisition unique : armer et attendre un déclenchement (Ctrl+C pour passer).
"""
import argparse
import pathlib
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from instrument.dpo7000 import (DEFAULT_REMOTE_FILE, DPO7000, CaptureSettings,  # noqa: E402
                                VIEWS, InstrumentError, image_format_of,
                                image_size)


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


def capture_matrix(scope, args) -> None:
    """
    Une image par contenu (EXPort:VIEW), et pour chacun les deux positions des mesures
    (EXPort:READOuts) : valeurs relues à l'appareil, dimensions de l'image. Le réglage
    EXPort:READOuts de l'oscilloscope est rétabli à la fin.
    """
    readouts = step("Position des mesures à l'export (EXPort:READOuts?)",
                    lambda: scope._query("EXPort:READOuts?"))
    positions = ("ONGRATICULE", "OFFGRATICULE") if readouts is not None else (None,)
    number = 0
    try:
        for view in VIEWS:
            for position in positions:
                number += 1
                settings = CaptureSettings(view=view, remote_file=args.fichier_distant)
                label = f"« {view} »" + (f", mesures {position}" if position else "")

                def capture():
                    if position:
                        scope._write(f"EXPort:READOuts {position}")
                    data = scope.screenshot(settings)
                    readback = (scope._query("EXPort:VIEW?"),
                                scope._query("EXPort:READOuts?") if position else "")
                    return data, readback

                result = step(f"Capture n°{number} {label}", capture)
                if result:
                    data, (view_back, readouts_back) = result
                    path = pathlib.Path(f"{args.sortie}_{number}{settings.extension}")
                    path.write_bytes(data)
                    print(f"    relu : VIEW={view_back}"
                          + (f", READOUTS={readouts_back}" if position else ""))
                    print(f"    {describe(data)} -> {path.resolve()}")
    finally:
        if readouts:
            try:
                scope._write(f"EXPort:READOuts {readouts}")
            except InstrumentError:
                pass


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

        capture_matrix(scope, args)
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
