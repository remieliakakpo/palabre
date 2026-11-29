# Extension navigateur (Chrome, Edge, Brave)

Transcrit en direct Google Meet, Zoom (version navigateur) et Microsoft Teams, sans robot dans la réunion.

## Installer
1. Décompressez `extension.zip` (téléchargeable dans Paramètres → Extension et robot).
2. Ouvrez `chrome://extensions`, activez le « Mode développeur », puis « Charger l'extension non empaquetée » et choisissez le dossier.
3. Cliquez sur l'icône de l'extension et collez votre code de connexion (`https://adresse|code`).

## Utiliser
Dans l'onglet de la réunion, ouvrez l'extension puis « Démarrer la transcription ». Le texte arrive toutes les 15 secondes environ
sur la page de la réunion. Avec Meet et Teams, activez les sous-titres de la réunion : l'extension les lit pour connaître le nom
de chaque intervenant. « Terminer » lance le rapport écrit et sa version audio.

## Fichiers
- `popup.*` : connexion, démarrage, arrêt.
- `background.js` : crée la réunion (`/api/direct/demarrer`), envoie les morceaux et les sous-titres, renvoie après une coupure réseau.
- `offscreen.*` : capture du son de l'onglet et du micro, découpage en morceaux autonomes.
- `captions.js` : lecture des sous-titres Meet et Teams. Les sélecteurs dépendent de l'interface de ces services.

Pour publier sur le Chrome Web Store, changez le nom dans `manifest.json` et `_locales`, puis envoyez le zip depuis la console développeur.
