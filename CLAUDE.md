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
  l'adresse 22 (`GPIB0::22::INSTR`). Ou LAN point à point (Keysight Connection Expert
  2025, 16/12/2026) : `TCPIP0::192.168.1.16::inst0::INSTR` (serveur VXI-11 de
  l'oscilloscope), `LINK_LAN`, `lan_resource(ip)` (ressource complète gardée, espace
  refusé), `DPO7000(resource=…)`, paramètre « Adresse IP » (`WatchSettings.host`),
  adresse GPIB / IP montrée selon le type (`_link_changed`), `essai_liaison.py --ip`.
  Mêmes commandes, `clear()` et retour en local (GTL) compris. Validé sur l'appareil par
  l'utilisateur (16/12/2026).
- Même forme de pilote que RLCmeter (`instrument/hp4194a.py`) : appareil réel, simulé,
  `open_instrument(liaison, adresse)`. La partie VISA générique est candidate à une
  remontée dans qtsocle quand elle aura tourné sur les deux appareils.
- Socle commun **qtsocle** (dépôt voisin, installé par `pip install -e ..\qtsocle`) :
  thème, icônes, fenêtre d'options, démarrage, chemins, construction de l'exécutable.
  Ne pas recopier son code ici : une correction du socle se fait dans qtsocle.
- Lancer : `python main.py`. Tests : `python -m pytest tests`. Exécutable : `build_exe.bat`
  (`--onedir`, qtsocle 0.2 : dossier `dist\TektroWizard\`, démarrage rapide ; le .exe
  unique se décompressait à chaque lancement, démarrage très lent, 17/12/2026).

## Architecture

- `main.py` : point d'entrée, délègue à `qtsocle.app.run`.
- `instrument/dpo7000.py` : `DPO7000` (pyvisa), `SimulatedScope`, `CaptureSettings`,
  lecture des blocs IEEE 488.2.
- `model/capture_session.py` : dossier daté par séance (date de la première image si le
  début n'est pas donné, suffixe `_2` si le dossier existe), une image par fichier,
  `index.json`. Annotations : `comment`, `parameters` (`KeyParameter` symbole, unité,
  valeur courante), par capture « commentaire » et « parametres » (symbole -> valeur, en
  texte) ; `add_parameter` (valeur copiée dans les captures existantes),
  `edit_parameter` (renommage propagé ; valeur courante = captures suivantes),
  `set_capture`, `sorted_captures` (`value_key` : nombres, puis texte, vide à la fin),
  `load(dossier)` (séance rouverte, `loaded`, clés inconnues de l'index gardées).
- `controller/annotations.py` : `Annotations`, arbre sous les vignettes
  (`MainWindow.annotations`, partage vertical `leftSplitter`) : Séance (commentaire,
  Trier par, Paramètres clés : `addText`, groupes `k<i>` supprimables) et Capture n°x
  (commentaire, `v<i>`). Ajout / retrait : arbre refait au tour suivant (`_later`), jamais
  dans son propre signal ; modification : titres sur place (`_retitle`). index.json écrit
  `SAVE_DELAY_MS` après la dernière frappe (`flush` au changement de séance et à la
  fermeture). Refus (symbole vide, en double) : signal `refused`.
- `controller/watcher.py` : `WatchWorker` (QThread) armer / attendre / capturer / réarmer.
- `model/devices.py` : `Device` (nom, liaison, adresse GPIB / IP, modèle, série),
  `DeviceList` (par nom, `find_serial`, `unique_name`), `parse_idn` -> `Identity`.
  Enregistrée dans les réglages (`options["devices"]`).
- `instrument/discovery.py` : recherche VXI-11 sans dépendance : GETPORT (RPC XDR) au
  portmapper UDP 111 en diffusion (socket liée à chaque carte du PC, `local_addresses`,
  sous-réseau supposé /24, et 255.255.255.255) et en direct aux adresses connues ;
  `gpib_addresses` par `list_resources`. `controller/search.py` : `SearchWorker`
  (QThread : recherche puis *IDN? de chacun, `Found`).
- `instrument/remote_files.py` : `RemoteFiles` (explorateur en lecture seule : `list`,
  `read`, dossier courant d'origine rétabli à `close`), `Entry`, chemins à barres
  obliques (`normalize`, `join`, `parent`). `DPO7000.fs_current` / `fs_change` /
  `fs_list` / `fs_read` / `fs_clear` (et `SimulatedScope`, arbre `FILES`).
  `controller/file_browser.py` : `FileBrowser`, `FilesTask` (QThread : une liaison
  ouverte par opération), `unique_path` ; `view/file_browser.py` : `FileBrowserDialog`
  (action « Fichiers de l'oscilloscope... », hors surveillance).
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
- Mode Single réglé sur l'appareil au démarrage (`is_single` : `ACQuire:STOPAfter?` =
  SEQuence) : `WatchWorker._follow`, aucune écriture (ni arm, ni prepare / restore, mode
  de déclenchement libre) ; capture quand `ACQuire:STATE?` repasse à 0, puis signal
  `waiting` et attente du réarmement par l'utilisateur, interrogé toutes les
  `REARM_PERIOD` (20 ms). Demande de l'utilisateur : l'utilitaire réarmait un oscilloscope
  réglé en Single. Case « Mode Single (ne jamais réarmer) » (`WatchSettings.follow_single`) :
  suivi imposé quel que soit l'état au démarrage. Signal `mode_found(suivi, imposé)` ->
  ligne « Armement » (état, `STATE_PARAMS`) et message de 30 s. Validé sur le TDS 7054
  (18/12/2026).
- Capture : `EXPort` vers un fichier du disque de l'oscilloscope, `FILESystem:READFile`,
  puis `FILESystem:DELEte`. Une image sans sa fin de fichier est refusée (et la sortie de
  l'appareil vidée) plutôt qu'enregistrée.
- Méthode de capture choisie à la première image (`DPO7000.capture_method`,
  `_detect_method`) : `EXPort:FORMat` envoyé, `*ESR?` bit 5 (commande inconnue) ->
  `METHOD_HARDCOPY`, sinon `METHOD_EXPORT`. HARDCopy (`_hardcopy`) : port et nom de
  fichier d'origine relevés une fois, fichier effacé AVANT l'impression (un fichier
  existant n'est pas remplacé : ancienne image relue à l'essai), `HARDCopy:PORT FILE`,
  `FILEName`, `STARt`, `*OPC?`, puis `_fetch` (READFile, image complète, DELEte) répété
  (`HARDCOPY_FIRST_WAIT` 1 s, 0,3 s faisait échouer la première lecture, lecture à 1 s de délai, `HARDCOPY_RETRY`, au plus
  `HARDCOPY_MAX_WAIT` 10 s) : *OPC? répond avant la fin de l'écriture ;
  `restore_hardcopy` à la fermeture. Écran entier PNG 640 x 480 quels que soient
  contenu, rendu et format. Signal `WatchWorker.method_found` -> message d'état,
  « methode_capture » de chaque capture dans `index.json`.
- Capture immédiate (F5, `MainController.capture_now`) : écran tel quel (zoom, curseurs),
  sans déclenchement. Pendant la surveillance : `WatchWorker.request_snapshot`, faite par
  `_wait` entre deux interrogations, sans désarmer ; hors surveillance : `WatchWorker(...,
  snapshot_only=True)` (ni armement ni état modifié), image ajoutée à la séance en cours.
  `captured(image, date, réglages, origine)`, « origine » dans `index.json`
  (`declenchement` / `manuelle`) ; le nombre maximal ne compte que les déclenchements.
- Réglages de l'oscilloscope lus après chaque image (`scope_state` -> `read_state` :
  voies affichées, échelle, position, offset, unité, nom ; base de temps, position,
  retard ; déclenchement), enregistrés dans `index.json` (« oscilloscope » de chaque
  capture). Valeurs brutes + déduites : `zero_div` (zéro de la voie en divisions
  au-dessus du centre), `t_left` / `t_right` (temps aux bords de la grille). Requête sans
  réponse : délai court (2 s), écartée pour la suite de la séance (`unsupported`),
  liaison resynchronisée. Sert à numériser les courbes sans lire les textes de l'écran.
- **Gestionnaire VISA jamais fermé** (`DPO7000.close`, `gpib_addresses`) : PyVISA n'en
  a qu'un pour tout le programme, le fermer coupe toutes les liaisons ouvertes. Plantage
  du 18/12/2026 (`0xc0000374`, corruption mémoire) : « Tester la liaison » sur une
  mauvaise adresse fermait le gestionnaire pendant une lecture de l'explorateur fermé.
  **Une seule liaison à la fois** : explorateur fermé pendant une lecture ->
  `MainController._closing_browser`, compté dans `busy` (actions de liaison grisées)
  jusqu'au signal `FileBrowser.disposed`.
  Fenêtre fermée pendant une lecture : aucune boîte de message ensuite
  (`FileBrowser._error`). La boîte, enfant de la fenêtre, laissait passer la fin de la
  tâche dans sa boucle d'attente, donc `dispose` : fenêtre détruite sous la boîte,
  fermeture instantanée du logiciel (18/12/2026, DPO7054C).
- Pas de récupération des courbes (`CURVe?`) : trop de points pour le débit du GPIB.
  Les événements pendant un transfert sont perdus, c'est accepté.
- Séance toujours présente (`MainController._set_session`) : vide au lancement, avec les
  paramètres clés de la fois précédente (`options["key_parameters"]`) ; « Démarrer » et
  une capture après « Ouvrir une séance » (`open_session`, `_ask_folder` pour les tests)
  en créent une nouvelle (`_new_session`, paramètres et valeurs courantes repris).
  Vignettes (`_fill_list`, `NUMBER_ROLE`, icônes gardées dans `_icons`) : numéro, heure,
  « manuelle », paramètres renseignés ; commentaire en infobulle ; ordre de « Trier par ».
- Plusieurs oscilloscopes (16/12/2026 : trois 7054, DPO7054C et TDS 7054 sous Windows 98) :
  paramètre « Oscilloscope » (liste + `OTHER_DEVICE`), actions « Enregistrer dans la
  liste » / « Retirer de la liste » (`save_device`, `remove_device`, nom par
  `_ask_name`), action « Rechercher » (`search_devices`, `_make_search` pour les tests,
  plusieurs réponses : `_ask_choice`). `_identified(idn, found)` après essai de liaison,
  connexion ou recherche : appareil reconnu par son numéro de série, choisi, adresse mise
  à jour si elle a changé ; appareil choisi sans série : série enregistrée ; autre
  appareil que celui choisi : avertissement. `nom_appareil` dans `index.json`.
  Recherche non validée sur l'appareil (pare-feu Windows, diffusion par carte).

## Validé sur l'appareil (tools/essai_liaison.py, 15/12/2026)

- `*IDN?` : `TEKTRONIX,DPO7054C,C300772,CF:91.1CT FV:10.5.3 Build 1`.
- `TRIGger:A:MODe?`, `ACQuire:STOPAfter?` (`RUNSTOP`), `ACQuire:STATE?` (`1` / `0`).
- Acquisition unique : `ACQuire:STATE?` repasse bien à 0 au déclenchement.
- `FILESystem:READFile` existe et renvoie les **octets bruts** du fichier (pas de bloc
  `#N`). Lecture en binaire avec le caractère de fin VISA désactivé : sinon la lecture
  s'arrête au LF de l'en-tête PNG (image de 4 octets au premier essai).

- Images PNG complètes (65 à 72 ko, 0,3 s par capture).
- `EXPort:VIEW` : FULLSCREEN = écran entier (1024 x 768) ; FULLNOMENU = sans la barre de
  menus (1024 x 736) mais avec les fenêtres de réglage ouvertes (menu trigger...) ;
  GRATICULE = graticule seul, échelles verticales et informations de déclenchement
  comprises (contenu par défaut). `EXPort:READOuts` (ON/OFFGRATICULE) n'y change rien.
- L'application en GPIB : une capture à chaque déclenchement (15/12/2026).
- Séance de référence : `tests/captures_DPO/2026-12-15_130946.zip` (9 captures 1024 x 736,
  vue graticule, 4 voies, avec et sans zoom, index.json et réglages). Réglages GPIB
  cohérents avec l'écran : échelles, `zero_div`, `t_left` / `t_right` (repère de la vue
  zoomée retrouvé à 0,1 ms près). `CH<x>:YUNits?` sans réponse sur ce firmware.
  `EXPort:IMAGe INKSAVER` sans effet (fond noir).
- Écran TekScope 10.5 : même disposition que celle lue par `model/scope.py` de
  ParamDigitizer (cadre orange, grille 10 x 10, pastilles C1..C4, lignes Z1C1 du zoom,
  repère ▼). `read_capture` y échoue seulement parce que les tracés cachent la ligne
  centrale de la grille (grille trouvée par bord haut + bord bas : essai concluant) ; base
  de temps mal lue (« ms » -> « ns ») et zéros cachés ou rognés au bord : à prendre des
  réglages GPIB.

## TDS 7054 (Windows 98)

- Carte réseau Intel GD82559ER : adresse matérielle perdue (FF-FF-FF-FF-FF-FF, vue par
  `winipcfg` et `arp -a` du PC) ; réglée par la valeur chaîne `NetworkAddress` =
  `020000000017` dans `HKLM\System\CurrentControlSet\Services\Class\Net\<carte>`
  (16/12/2026, ping OK). Adresse IP 192.168.1.3 (PC passé en 192.168.1.5).
- Essai du 17/12/2026 (TDS7054, série B010553, FV 2.1.0) : HEADer ON, réponses
  « :TRIGGER:A:MODE AUTO » (cassait `is_triggered`, `trigger_mode`, `is_single`) : en-tête
  retiré de toutes les réponses (`strip_header`, dans `_query` / `_optional_query`), sans
  envoyer HEADer OFF. Sans réponse : `HORizontal:MODe:SCAle?`, `:RECOrdlength?`,
  `ZOOm:ZOOM1:STATE?` -> variantes en tuple dans `HORIZONTAL_QUERIES` / `ZOOM_QUERIES`
  (`HORizontal:MAIn:SCAle?`, `HORizontal:SCAle?`, `HORizontal:RECOrdlength?`,
  `ZOOm:STATE?`), essayées dans l'ordre ; non validées. `FILESystem:CWD?`, `LDIR?`,
  `FREESpace?` absents ; `DIR?` répond (noms seuls, avec en-tête).
- Capture en échec (délai VISA dépassé à la lecture du fichier, `ALLEv?` : événements en
  attente). Hypothèses : `EXPort` inconnu (anciens firmwares : `HARDCopy PORT FILE`) ou
  `READFile` inconnu. `essai_liaison.py --diagnostic` (`diagnose_capture`) décompose :
  READFile d'un fichier existant, effet de CWD sur DIR?, EXPort pas à pas puis HARDCopy,
  `*ESR?` / `ALLEv?` après chaque commande.
- Diagnostic du 17/12/2026 (12 h 36) : `READFile` fonctionne (AUTOEXEC.BAT, 386 octets) ;
  `EXPort:*` et `FILESystem:CWD` inconnus (« Undefined header ») ; `DIR?` liste toujours
  la racine C:/ ; `MKDir "C:/Temp"` : « File name error » (dossier existant ?) ;
  `HARDCopy:PORT FILE`, `HARDCopy:FILEName`, `HARDCopy STARt` acceptés, `*OPC?` = 1,
  `HARDCopy:FORMat` inconnu. Fichier HARDCopy non vérifié (cherché par DIR? dans C:/Temp,
  invisible). Diagnostic corrigé : fichier écrit à la racine (.png, .bmp) et dans C:/Temp,
  lu directement par READFile, format reconnu aux premiers octets, copie sur le PC
  (`<sortie>_hardcopy_<n>.<format>`), effacé.
- Diagnostic du 17/12/2026 (12 h 41) : HARDCopy validé : PNG 640 x 480 (écran entier,
  menus, date de l'oscilloscope), 9 ko, 0,1 s + 0,05 s de lecture ; extension .bmp sans
  effet (PNG quand même). Le fichier déjà présent dans C:/Temp a été relu tel quel
  (image de 12:34:54) : pas remplacé par HARDCopy STARt. `HARDCopy:FORMat?`, `LAYout?`,
  `PALEtte?`, `VIEW?`, `INKSaver?` sans réponse ; `HARDCopy:FILEName?` répond. À la racine :
  temp, TekScope, Tektronix, My Documents.
- Essai complet du 17/12/2026 (12 h 50) : capture par le pilote en échec (READFile sans
  réponse) ; le fichier C:\temp\TektroWizard.png existait pourtant (nom MS-DOS
  TEKTRO~1.PNG ; créé 12:48:41, modifié 12:48:42) : READFile parti juste après *OPC?,
  avant l'écriture. L'« image non remplacée » de 12 h 41 s'explique de même. Correction :
  lecture répétée (voir Choix de conception), non validée. Réglages tous lus par les
  variantes (`HORizontal:MAIn:SCAle?` 2e-7 = écran, `HORizontal:RECOrdlength?` 5000,
  `ZOOm:STATE?`), mais en 7 s (3 requêtes inconnues x 2 s) : `read_state(old_first=)`,
  anciennes formes d'abord quand la capture passe par HARDCopy. Déclenchement détecté
  (`ACQuire:STATE?` avec en-tête retiré).
- Essai complet du 18/12/2026 (06 h 55), validé : capture par HARDCopy dans le pilote
  (1,75 s, PNG 640 x 480, 8750 octets) ; réglages lus en 0,94 s, toutes les requêtes ont
  répondu (anciennes formes d'abord) ; déclenchement NORMAL détecté. Reste à valider :
  l'application en surveillance, le mode Single, la capture immédiate.
- Temps de capture (essai du 18/12/2026, 07 h 07, `DPO7000.timings`) : commandes 0,03 s
  chacune, attente 1 s, puis READFile 0,63 s (13,5 ko) : la lecture d'un fichier en cours
  d'écriture attend sa fin (un fichier pas encore créé, lui, reste sans réponse). Environ
  1,6 s entre STARt et l'image complète, comme avec l'attente de 0,3 s : c'est le temps
  de l'oscilloscope (rendu et compression du PNG, plus long qu'au diagnostic où l'écran
  était plus simple : 8,7 ko). Capture courante 1,73 s, réglages 0,94 s.
- Application validée sur le TDS par l'utilisateur (18/12/2026) : surveillance (attente
  du déclenchement, capture par HARDCopy) et capture immédiate. Mode Single réglé sur
  l'oscilloscope : l'application réarmait. Le TDS répond pourtant bien en Single
  (`:ACQUIRE:STOPAFTER SEQUENCE`, `:ACQUIRE:STATE 0` après le déclenchement, `1` armé ;
  `:ACQUIRE:MODE SAMPLE`) et la surveillance simulée avec ces réponses n'écrit rien :
  cause probable, Single pressé après « Démarrer » (mode lu une seule fois). Ajout de la
  case « Mode Single » et de la ligne « Armement » : mode Single validé sur le TDS par
  l'utilisateur (18/12/2026). Application entièrement validée sur le TDS.
- Explorateur de fichiers (lecture seule) : sur le TDS, pas de `CWD` et `DIR?` limité à
  la racine : l'utilisateur saisit lui-même le chemin du fichier à rapatrier (décision du
  17/12/2026) ; racine listée sans distinction dossier / fichier (`is_dir` None).
  Non validé sur le TDS.

## DPO7054 (Windows XP)

- Série B054787, FV 5.3.5 Build 22, 192.168.1.1. Essai du 17/12/2026 : tout fonctionne
  (capture 0,7 s, réglages lus en 0,14 s).
- `FILESystem:CWD?` = « C:\TekScope\ » (barres inverses) ; `DIR?` : noms seuls, « . » et
  « .. » dans les sous-dossiers ; `FILESystem?` = `DIR?` ; `LDIR?` et `FREESpace?` absents.

## Explorateur de fichiers (DPO7054C et DPO7054)

- Sonde du 17/12/2026 (`essai_liaison.py --sonde-dossiers`, les deux DPO) : `CWD` vers
  un fichier ou un nom absent -> `*ESR?` = 16, `ALLEv?` « File system error; No such
  directory », dossier courant inchangé ; vers un dossier -> 0. `DIR?` en 0,01 s.
  `READFile` d'un dossier : sans réponse (délai dépassé) ; d'un fichier : octets bruts.
- D'où : dossier ou fichier reconnu en essayant `CWD` sur chaque nom (retour au dossier
  listé après chaque dossier), `*CLS` à la fin ; dossier courant d'origine rétabli à la
  fermeture. Commandes envoyées : `CWD?`, `CWD`, `DIR?`, `READFile`, `*ESR?`, `*CLS` seulement
  (test `test_remote_files`). Fichiers rapatriés sans écraser (`unique_path`), dossier
  de destination retenu (`options["remote_files_dir"]`).
- Explorateur validé par l'utilisateur sur le DPO7054 XP et le DPO7054C (18/12/2026) :
  navigation, types, rapatriement. Fichier CSV de plus de 100 Mo : délai VISA dépassé (lecture d'un
  bloc, 10 s). D'où `fs_read_to` : lecture par morceaux de 1 Mo (`visalib.read`, comme
  `read_raw` de PyVISA), premier morceau `FILE_FIRST_TIMEOUT_MS` (120 s, puis 15 s : l'appareil
  prépare peut-être tout le fichier avant d'envoyer), suivants `FILE_TIMEOUT_MS` (10 s) ;
  écrit au fil de l'eau dans `<nom>.part`, renommé à la fin, effacé en cas d'échec ;
  progression (Mo reçus, débit), « Annuler » (après le morceau en cours, `ReadCancelled`,
  liaison remise à zéro) ; message d'échec : avant le premier octet ou après X Mo, au bout
  de N s. Fenêtre fermée pendant une lecture : explorateur détruit à la fin de la tâche
  (`FileBrowser.dispose`) ; fermeture de l'application : attente de la tâche
  (`FileBrowser.wait`).
- Essais du 18/12/2026, tous sur le **DPO7054C** (Windows 7) : fichiers de 61 Mo et moins
  rapatriés, premier morceau en moins d'une seconde, 43,5 Mo/s ; 71 Mo, CSV de 90 à
  400 Mo, H5 de 97 Mo : aucun octet (120 s puis 30 s), `ALLEv?` vide. Seuil, pas délai :
  limite de 64 Mio (67 108 864 octets) de READFile, encadrée le même jour : 66 391 365
  octets rapatriés (54,5 Mo en 1 s, 47 Mo/s), 67 807 196 octets refusés. READFile n'a ni position ni longueur, et `LDIR?` manque (taille inconnue
  avant lecture) : au-delà, partage de fichiers Windows. Premier délai 15 s
  (`FILE_FIRST_TIMEOUT_MS`), message « fichier probablement trop gros »
  (`FILE_LIMIT_TEXT`) quand rien n'est arrivé.
- Noms accentués (18/12/2026, DPO7054C, dossier « Screen Captures ») : `DIR?` envoie
  « é » en 0xE9 (Windows-1252) ; PyVISA décodait en ascii (« 'ascii' codec can't
  decode byte 0xe9 »). Liaison en latin-1 (`DPO7000.open`), noms convertis par
  `scope_text` / `to_scope` (cp1252 avec surrogateescape : sans perte). Validé par
  l'utilisateur (18/12/2026).
- Icônes du système selon l'extension (`FileIcons` : `QFileIconProvider` sur un fichier
  vide de même extension, créé une fois dans un `QTemporaryDir`). Non vérifié sous Windows.

## Non validé sur l'appareil réel

- `EXPort:IMAGe` (NORMAL, INKSAVER) ; formats JPEG et BMP.
- Délai avant capture suffisant pour que l'écran soit à jour.
- Capture immédiate pendant que l'oscilloscope est armé (EXPort pendant ACQuire:STATE RUN).
- Essai du 15/12/2026 après-midi : `CH<x>:PRObe:UNIts?` répond (« V », « A ») ;
  `ZOOm:ZOOM1:STATE?` répond ; `ZOOm:ZOOM1:HORizontal:SCAle?` / `:POSition?` sans réponse
  (retirées) ; `ZOOm:ZOOM1:CH<x>:VERTical:SCAle?` (facteur, 1.0) / `:POSition?` répondent.
- Zoom validé (essai de 14 h 49) : `ZOOm:ZOOM1:CH<x>:HORizontal:SCAle?` = facteur de zoom
  (200), `:POSition?` = centre de la vue en % de l'acquisition ; `_zoom_window` retrouve
  le panneau (« Z1C1 250.0µs -26.24ms », borne de droite tronquée à l'écran « -23. »).
  Toutes les requêtes répondent, réglages lus en 0,24 s. Une requête refusée est écartée pour toutes les voies
  (`any_channel`).

## Suite prévue

Numérisation des courbes dans **ParamDigitizer** (dépôt WABdigitizer, branche
`tektronix`, `model/scope.py` écrit pour les MSO / MDO) : un lecteur DPO7000 calibré par
les réglages de `index.json`, puis import d'une séance TektroWizard. TektroWizard reste
l'outil d'acquisition (léger) au moins jusque-là.
