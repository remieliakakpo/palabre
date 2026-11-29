"""Traductions de l'interface. Le français est la langue source ; ajouter une langue = ajouter un fichier i18n_xx.json.

Swahili (sw) et wolof (wo) : prévus, il suffit d'ajouter i18n_sw.json / i18n_wo.json (mêmes clés que i18n_en.json).
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
LANGS = {"fr": "Français", "en": "English"}
for extra, label in (("sw", "Kiswahili"), ("wo", "Wolof")):
    if (HERE / f"i18n_{extra}.json").exists():
        LANGS[extra] = label


@lru_cache(maxsize=None)
def _table(lang: str) -> dict:
    path = HERE / f"i18n_{lang}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def translator(lang: str):
    table = _table(lang) if lang != "fr" else {}

    def _(text: str, **kw) -> str:
        out = table.get(text, text)
        return out.format(**kw) if kw else out
    return _
