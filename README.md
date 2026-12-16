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
```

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
6. *Aperçu en direct* (F6, bouton à bascule) : l'écran de l'oscilloscope affiché en
   continu, sans rien enregistrer, pendant la surveillance comme en dehors (la barre
   d'état donne le nombre d'images par seconde). Chaque image est exportée par
   l'oscilloscope : quelques images par seconde au mieux (environ 0,3 s par image en
   GPIB), réglable par « Période de l'aperçu » (0 : aussi vite que possible). Pendant la
   surveillance, l'aperçu s'intercale entre les interrogations, sans désarmer ; une
   image d'aperçu en cours retarde d'autant la capture d'un déclenchement. Pour une
   vraie vidéo, le bureau à distance de Windows sur l'oscilloscope reste le bon outil.

Avec chaque image, les réglages de l'oscilloscope (échelles, positions, base de temps,
déclenchement) sont enregistrés dans `index.json` : ils serviront à numériser les courbes.

Réglages de surveillance : délai avant capture (le temps que l'écran se redessine),
intervalle minimal entre deux images, nombre maximal d'images, période de l'aperçu.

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

Le résultat est `dist\TektroWizard.exe`, un seul fichier à diffuser.
