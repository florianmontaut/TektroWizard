# TektroWizard

Récupère les captures d'écran d'un oscilloscope **Tektronix DPO7054C** (GPIB ou LAN) à chaque
déclenchement : l'oscilloscope est armé en acquisition unique, l'application attend le
déclenchement, rapatrie l'image de l'écran, l'enregistre et réarme.

## Matériel

- Interface USB-GPIB Keysight 82357B, Keysight IO Libraries (implémentation VISA).
- Oscilloscope : GPIB en « Talk/Listen », adresse 22 (réglable dans l'application).
- Ou liaison **LAN** (Ethernet, par exemple en point à point) : Liaison › Type
  « LAN (VXI-11) », Adresse IP de l'oscilloscope (celle de Keysight Connection Expert,
  192.168.1.16 par défaut), ou la ressource complète `TCPIP0::<ip>::inst0::INSTR`.
  Mêmes fonctions qu'en GPIB. Essai console : `python tools\essai_liaison.py --ip <ip>`.
- Déclenchement en mode **NORMAL** : en AUTO, chaque balayage automatique donnerait une
  image (l'application refuse de démarrer, sauf si « Forcer le mode NORMAL » est coché).
- Oscilloscope en mode **Single** au démarrage : l'application ne le réarme pas. Elle
  capture l'écran quand l'acquisition s'arrête, puis attend que vous appuyiez de nouveau
  sur Single (barre d'état « réarmez l'oscilloscope »). Le mode AUTO est alors accepté.
  Une acquisition très courte (moins de 20 ms entre l'appui et la fin) peut passer
  inaperçue : la capture immédiate (F5) la rattrape.

## Plusieurs oscilloscopes

- **Liste d'appareils** (Liaison › Oscilloscope) : chaque appareil a un nom, une liaison et
  son adresse. Le choisir remplit la liaison. « Enregistrer dans la liste » garde la
  liaison affichée (nom proposé : modèle et numéro de série lus par *Tester la liaison*) ;
  « Retirer de la liste » l'enlève. Un appareil est reconnu par son **numéro de série** :
  s'il répond à une autre adresse, la liste est mise à jour (message dans la barre d'état).
- **Rechercher** : interroge le réseau (serveurs VXI-11 : diffusion sur chaque carte du PC,
  et adresses déjà connues) et les adresses GPIB, lit l'identité de chaque appareil qui
  répond et choisit celui-ci (liste à choix s'il y en a plusieurs). En point à point,
  seul l'oscilloscope branché répond : changer de câble, puis Rechercher.
  Le pare-feu du PC peut bloquer les réponses (UDP, port 111) : l'adresse saisie à la main
  reste possible. Essai console : `python tools\essai_liaison.py --recherche`.
- Chaque appareil a sa propre adresse IP, différente de celle du PC, dans le même
  sous-réseau (par exemple PC 192.168.1.5, oscilloscopes 192.168.1.1, 192.168.1.3 et 192.168.1.16,
  masque 255.255.255.0).
- Le nom de l'appareil est enregistré dans `index.json` de la séance (« nom_appareil »).

## Lancer

```
pip install -e ..\qtsocle
pip install -r requirements.txt
python main.py
python -m pytest tests
```

Avant le premier usage sur l'appareil, l'essai pas à pas de la liaison :

```
python tools\essai_liaison.py --adresse 22
python tools\essai_liaison.py --recherche
python tools\essai_liaison.py --ip 192.168.1.3 --fichiers            (système de fichiers seul)
python tools\essai_liaison.py --ip 192.168.1.3 --fichiers --dossier "C:/TekScope"
python tools\essai_liaison.py --ip 192.168.1.3 --diagnostic          (capture pas à pas)
```

`--diagnostic` décompose la capture : lecture d'un fichier existant, changement de dossier,
export de l'écran puis variante `HARDCopy` des anciens firmwares, avec les erreurs de
l'appareil (`*ESR?`, `ALLEv?`) après chaque commande. Pour un oscilloscope dont la capture
échoue (TDS 7054).

Anciens firmwares (TDS 7054, FV 2.1.0) : la capture passe par `HARDCopy` (vers un
fichier) quand l'oscilloscope ne connaît pas `EXPort` : écran entier en PNG 640 x 480,
quels que soient le contenu, le rendu et le format choisis (message dans la barre d'état,
« methode_capture » dans `index.json`). Les réglages d'impression de l'oscilloscope sont
rétablis à la fin. Les réponses précédées de leur en-tête
(« :TRIGGER:A:MODE AUTO ») sont acceptées, et les réglages sont lus par les requêtes que
l'appareil connaît (`HORizontal:MAIn:SCAle?` à défaut de `HORizontal:MODe:SCAle?`...).

## Utilisation

1. *Tester la liaison* : lit l'identification et le mode de déclenchement.
2. Choisir le contenu de l'image (écran complet, sans menus, graticule seul), le rendu
   (fond noir ou économie d'encre) et le format.
3. *Démarrer* : chaque déclenchement donne une image, affichée et enregistrée aussitôt.
   Les événements qui surviennent pendant le transfert d'une image (environ une seconde)
   sont perdus : l'outil récupère des images, il ne compte pas d'événements.
4. *Arrêter* : l'état d'acquisition de l'oscilloscope (RUN/STOP, mode d'arrêt) est rétabli.
5. *Capture immédiate* (F5) : l'écran tel qu'il est (zoom, curseurs, mesures ajoutées
   après coup), sans attendre de déclenchement ; pendant la surveillance comme en dehors.
   L'image rejoint la séance en cours, marquée « manuelle ».
6. *Fichiers de l'oscilloscope...* (hors surveillance) : explorateur en **lecture seule**
   du disque de l'oscilloscope. Double-clic sur un dossier pour l'ouvrir, sur un fichier
   pour le rapatrier ; ou sélection de plusieurs fichiers puis *Rapatrier vers...*. Un
   fichier déjà présent sur le PC n'est pas remplacé (« nom (2).ext »). Rien n'est
   modifié sur l'oscilloscope (dossier courant rétabli après chaque lecture). Un dossier
   ne se rapatrie pas en bloc : ses fichiers un par un. Les gros fichiers (100 Mo et
   plus) arrivent par morceaux : quantité reçue et débit affichés, *Annuler* possible ;
   un fichier incomplet n'est jamais gardé (« nom.part » effacé). L'oscilloscope peut
   refuser les fichiers trop gros : le DPO7054C n'envoie rien au-delà de 64 Mio (67 Mo)
   environ (61 Mo rapatrié à 43 Mo/s, 71 Mo refusé). Échec au bout de 15 s ; pour ces
   fichiers, passer par le partage de fichiers Windows de l'oscilloscope.
   TDS 7054 (Windows 98) : pas de changement de dossier possible, seule la racine est
   listée ; saisir le chemin complet du fichier (« C:/Temp/essai.png ») puis *Aller*.

## Annotations

Sous la liste des vignettes, l'arbre **Annotations** :

- **Séance** : commentaire (objet de la série d'essais), tri des vignettes (par numéro ou
  par la valeur d'un paramètre clé), et les **paramètres clés** : « Ajouter un
  paramètre », puis symbole, unité et **valeur courante** (par exemple Ve, V, 250).
  Un paramètre ajouté donne sa valeur à toutes les captures déjà prises ; chaque nouvelle
  capture reçoit la valeur courante. Réglez donc « Pout = 200 » avant l'essai : toutes ses
  captures porteront 200 W. Retrait : clic droit sur le paramètre, « Remove ».
- **Capture n°x** (celle choisie) : commentaire et valeur de chaque paramètre, propres à
  cette capture.
- Les paramètres clés passent d'une séance à la suivante, et d'un lancement au suivant.
- *Ouvrir une séance...* (Ctrl+O) rouvre une séance enregistrée pour l'annoter après coup.
  Une capture faite ensuite ouvre une nouvelle séance (la séance rouverte n'est pas
  complétée).

Tout est écrit dans `index.json` : « commentaire » et « parametres » de la séance
(symbole, unité, valeur courante) et de chaque capture (symbole -> valeur).

Avec chaque image, les réglages de l'oscilloscope (échelles, positions, base de temps,
déclenchement) sont enregistrés dans `index.json` : ils serviront à numériser les courbes.

Réglages de surveillance : délai avant capture (le temps que l'écran se redessine),
intervalle minimal entre deux images, nombre maximal d'images.

## Où sont les captures

Une séance = un dossier daté, dans le répertoire des captures (Options) :

```
captures\2026-12-15_143012\
    0001_14h30m17.482s.png
    0002_14h31m02.118s.png
    index.json        appareil, réglages, liste des images
```

| Lancement | Réglages, captures, journal des erreurs |
|---|---|
| Depuis les sources | `donnees_locales\` (ignoré par git) |
| Depuis l'exécutable | `%APPDATA%\TektroWizard\` |

## Construire l'exécutable

```
build_exe.bat
```

Le résultat est le dossier `dist\TektroWizard\` (`TektroWizard.exe` et son dossier
`_internal`) : c'est le dossier entier qui se copie ou se zippe, le .exe seul ne démarre
pas. Il démarre bien plus vite qu'un .exe unique, qui se décompresse à chaque lancement
(option `--onedir` de qtsocle 0.2).
