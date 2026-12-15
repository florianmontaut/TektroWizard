# TektroWizard — contexte pour Claude

Application de bureau Python : récupère les captures d'écran d'un oscilloscope
**Tektronix DPO7054C** (TekScope 10.5.3 build 1) en GPIB à chaque déclenchement.
Dépôt : https://github.com/florianmontaut/TektroWizard (branche `main`).

## Travailler avec l'utilisateur

- Répondre en **français**. Avis francs, formulés avec douceur.
- Ne committer / pousser que sur demande explicite.
- Proposer et discuter l'approche avant un développement important.

## Environnement

- Python 3.11, PyQt6, pyqtgraph, PyVISA, pytest (`requirements.txt`).
- Matériel : Keysight IO Libraries + adaptateur 82357B, oscilloscope en Talk/Listen à
  l'adresse 22 (`GPIB0::22::INSTR`).
- Même forme de pilote que RLCmeter (`instrument/hp4194a.py`) : appareil réel, simulé,
  `open_instrument(liaison, adresse)`. La partie VISA générique est candidate à une
  remontée dans qtsocle quand elle aura tourné sur les deux appareils.
- Socle commun **qtsocle** (dépôt voisin, installé par `pip install -e ..\qtsocle`) :
  thème, icônes, fenêtre d'options, démarrage, chemins, construction de l'exécutable.
  Ne pas recopier son code ici : une correction du socle se fait dans qtsocle.
- Lancer : `python main.py`. Tests : `python -m pytest tests`. Exécutable : `build_exe.bat`.

## Architecture

- `main.py` : point d'entrée, délègue à `qtsocle.app.run`.
- `instrument/dpo7000.py` : `DPO7000` (pyvisa), `SimulatedScope`, `CaptureSettings`,
  lecture des blocs IEEE 488.2.
- `model/capture_session.py` : dossier daté par séance, une image par fichier, `index.json`.
- `controller/watcher.py` : `WatchWorker` (QThread) armer / attendre / capturer / réarmer.
- `tools/essai_liaison.py` : essai console pas à pas sur l'appareil réel.
- `model/` : calcul et données, sans Qt.
- `view/` : fenêtres, sans logique.
- `controller/` : relie les deux.
- `ressources/` : schéma des options (`app_settings.py`), icônes propres à l'application.
- `tests/` : interface comprise, sans écran (`helpers.make_controller`, `helpers.dispose`).

## Choix de conception à respecter

- Données de l'utilisateur dans le dossier donné par `qtsocle.paths.user_data_dir`,
  jamais à côté du code : dans l'exécutable, ce dossier-là est temporaire.
- Fermeture : destruction ordonnée par `qtsocle.app.run`, modèles Qt parentés à leurs
  vues, slots en méthodes liées. Sinon plantage aléatoire en sortie.
- Tests d'interface : `dispose(ctrl)` en fin de test ; `helpers.make_controller` remplace
  les boîtes de message par `ctrl.errors` et utilise un oscilloscope simulé rapide.
- Détection du déclenchement : acquisition unique (`ACQuire:STOPAfter SEQuence`, puis
  `ACQuire:STATE RUN`), interrogation de `ACQuire:STATE?` toutes les 150 ms (annulable).
  Pas de `*OPC?` bloquant ni de SRQ. Mode NORMAL exigé. État d'acquisition rétabli à l'arrêt.
- Capture : `EXPort` vers un fichier du disque de l'oscilloscope, `FILESystem:READFile`,
  puis `FILESystem:DELEte`.
- Pas de récupération des courbes (`CURVe?`) : trop de points pour le débit du GPIB.
  Les événements pendant un transfert sont perdus, c'est accepté.

## Non validé sur l'appareil réel

- `FILESystem:READFile` sur ce firmware et la forme de sa réponse (bloc ou octets bruts).
  Solution de secours si absente : enregistrement de l'oscilloscope dans un partage réseau.
- Valeurs de `EXPort:VIEW` (FULLSCREEN, FULLNOMENU, GRATICULE) et `EXPort:IMAGe`
  (NORMAL, INKSAVER) ; dossier `C:/Temp` sur l'oscilloscope.
- `ACQuire:STATE?` qui repasse à 0 après une acquisition unique ; délai avant capture
  suffisant pour que l'écran soit à jour.
