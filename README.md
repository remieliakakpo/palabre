# Palabre : la plateforme de réunions (nom provisoire)

Transcription de réunions Google Meet, Zoom, Teams, sur place ou par note vocale WhatsApp, rapport écrit et lu à voix haute,
IA sur les réunions, espaces d'équipe, flux de travail, rapports, paiement Mobile Money et carte. Interface en français et en anglais.

Le nom « Palabre » et le logo sont provisoires : changez `BRAND_NAME` dans `.env`, et `web/static/logo.svg`.

## Essayer en cinq minutes (sans aucune clé)
```bash
sudo apt install ffmpeg            # ou brew install ffmpeg
pip install -r requirements.txt
cp .env.example .env               # puis mettez MOCK_PROVIDERS=1
uvicorn web.main:app --port 8000
```
Ouvrez http://localhost:8000, créez un compte et importez n'importe quel audio. En simulation, la transcription, l'IA, la voix,
le robot de réunion et les paiements renvoient des résultats d'exemple.

## Mettre en ligne
1. Un serveur avec Docker (ou Python 3.11+ et ffmpeg) et un nom de domaine en HTTPS.
2. `cp .env.example .env`, remplissez les clés, `MOCK_PROVIDERS=0`, `BASE_URL=https://votre-domaine`, un `SECRET_KEY` long.
3. `docker build -t palabre . && docker run -d -p 8000:8000 --env-file .env -v palabre-data:/data palabre`
4. Déclarez les webhooks : WhatsApp `BASE_URL/webhooks/whatsapp`, Recall.ai `BASE_URL/webhooks/recall`,
   paiements `BASE_URL/webhooks/paiement/<pawapay|cinetpay|flutterwave|paystack>`.

## Clés à obtenir
| Service | Rôle | Variable |
|---|---|---|
| Anthropic (Claude) | rapports, résumés, chat IA | `ANTHROPIC_API_KEY` |
| OpenAI ou Deepgram | transcription avec les intervenants | `OPENAI_API_KEY` / `DEEPGRAM_API_KEY` |
| ElevenLabs (ou OpenAI) | voix naturelle du rapport | `ELEVENLABS_API_KEY` + identifiants de voix |
| Meta WhatsApp Cloud API | bot WhatsApp | `WHATSAPP_*` |
| Recall.ai | robot qui rejoint Zoom, Meet, Teams | `RECALL_API_KEY` |
| SMTP (Brevo, Mailgun…) | courriels | `SMTP_*` |
| PawaPay, CinetPay | Mobile Money | `PAWAPAY_API_TOKEN`, `CINETPAY_*` |
| Flutterwave, Paystack | carte (et Mobile Money) | `FLUTTERWAVE_SECRET_KEY`, `PAYSTACK_SECRET_KEY` |

Chaque service est facultatif : ce qui n'a pas de clé reste en simulation ou est masqué. L'état s'affiche sur `/sante`.

## Organisation du code
- `web/` : l'application (FastAPI + gabarits Jinja). `routes_pages.py` pour les pages, `routes_api.py` pour l'API
  utilisée par les pages et l'extension, `routes_hooks.py` pour WhatsApp, les paiements et le robot.
  `engine.py` transcrit et prépare les rapports, `ai.py` l'IA, `automations.py` les flux de travail, `billing.py` forfaits et paiements.
- `bot_whatsapp/` : le bot WhatsApp existant (découpage audio, transcription, rapport, voix), réutilisé tel quel.
- `extension/` : l'extension Chrome/Edge (aussi servie en zip sur `/static/extension.zip`).
- `docs/inventaire.md` : chaque fonctionnalité de la vidéo et où elle se trouve.
- `tests/` : `python3 -m pytest -q tests` (tout passe en simulation).

## Traductions
Les textes sont écrits en français dans le code ; `web/i18n_en.json` donne l'anglais. Pour le swahili ou le wolof, copiez ce
fichier en `web/i18n_sw.json` ou `web/i18n_wo.json` et traduisez les valeurs : la langue apparaît alors dans le menu.

## Données et vie privée
Les audios sont supprimés après transcription, les transcriptions ne servent pas à entraîner de modèles, un utilisateur peut
exporter ou supprimer ses réunions et son compte. Prévenez toujours les participants avant d'enregistrer.

## Mise en ligne depuis GitHub (Render)

GitHub garde le code et lance les tests à chaque modification (onglet « Actions »).
GitHub Pages ne peut pas faire tourner cette plateforme (elle a besoin d'un serveur Python),
c'est donc Render qui l'héberge, relié au dépôt :

1. Créez un compte sur https://render.com avec votre compte GitHub.
2. Cliquez sur **New > Blueprint**, choisissez ce dépôt, puis **Apply**.
3. Dans l'onglet **Environment** du service, mettez `BASE_URL` à l'adresse donnée par Render
   (par exemple `https://palabre.onrender.com`) et ajoutez vos clés quand vous les avez.
   Tant que `MOCK_PROVIDERS=1`, tout marche en simulation ; passez-le à `0` avec les vraies clés.
4. Chaque modification poussée sur la branche `main` remet le site à jour tout seul.

Le forfait « starter » (environ 7 $/mois) est nécessaire pour garder les données (disque `/data`).
