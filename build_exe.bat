@echo off
rem Construit dist\TektroWizard\ : TektroWizard.exe et son dossier _internal (demarrage
rem rapide, rien a decompresser a chaque lancement ; c'est le dossier entier qui se copie).
rem A lancer dans l'environnement Python du projet, depuis ce dossier. Demande qtsocle 0.2.
python -m qtsocle.build main.py --name TektroWizard --icon ressources\icons\icon.ico --data ressources --onedir
