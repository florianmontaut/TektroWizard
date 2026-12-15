# ressources/app_settings.py
"""
Schéma des options de l'application (voir qtsocle.options_panel) : un onglet par groupe
de premier niveau, « key » est le nom de l'option dans les réglages.
"""
from instrument.dpo7000 import DEFAULT_REMOTE_FILE


def schema(default_captures: str) -> dict:
    return {
        "Général": {
            "type": "group",
            "children": {
                # une séance de surveillance = un sous-dossier daté
                "Répertoire des captures": {
                    "type": "file",
                    "fileMode": "Directory",
                    "default": default_captures,
                    "key": "captures_dir",
                },
            },
        },
        "Oscilloscope": {
            "type": "group",
            "children": {
                # écrit par l'oscilloscope sur son disque, rapatrié puis effacé ;
                # extension ajoutée selon le format
                "Fichier temporaire (disque de l'oscilloscope)": {
                    "type": "str",
                    "default": DEFAULT_REMOTE_FILE,
                    "key": "remote_file",
                },
            },
        },
    }
