@echo off
rem Construit dist\TektroWizard.exe (un seul fichier). A lancer dans l'environnement Python
rem du projet, depuis ce dossier.
python -m qtsocle.build main.py --name TektroWizard --icon ressources\icons\icon.ico --data ressources
