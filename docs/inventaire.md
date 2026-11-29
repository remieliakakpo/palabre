# Inventaire : les fonctionnalités de la vidéo et leur place dans la plateforme

La vidéo n'avait pas de son exploitable : cet inventaire vient des images (une toutes les 4 secondes).
Les fonctions sont les mêmes ; le nom, le logo, les couleurs et les textes sont les nôtres.

| Vu dans la vidéo | Dans la plateforme | Où |
|---|---|---|
| Extension Chrome qui transcrit Meet, Zoom, Teams | Extension Chrome/Edge : son de l'onglet + micro, sous-titres Meet/Teams pour les noms | `extension/`, Paramètres → Extension et robot |
| Transcription en direct | Page de la réunion mise à jour toutes les ~15 s | `/enregistrer`, onglet Transcription |
| Robot qui rejoint la réunion | « Envoyer le robot » (Recall.ai) | menu Nouvelle réunion |
| Import d'un enregistrement | Audio, vidéo, ou transcription .txt/.vtt/.srt | menu Nouvelle réunion |
| Liste des réunions, vue chronologie / résumés | Mes réunions, deux vues, résumé express en un clic | `/reunions` |
| Étiquettes automatiques « 1:1 », « Réunion longue » | Ajoutées automatiquement, plus étiquettes libres | liste et page réunion |
| Onglet rapport / résumé | Rapport : essentiel, décisions, actions, points en suspens + **version audio** (voix femme/homme) | `/reunions/{id}` |
| Onglet chats IA, invites rapides | 11 invites rapides (express, détaillé, citations, actions, décisions, puces, tâches, courriel, diapositives, questions, CRM) + question libre, réunions liées incluses | onglet Chats IA |
| « Aidez-moi à créer une invite » | Assistant qui rédige l'invite à partir d'un besoin | onglet Chats IA |
| Transcription avec recherche et outils par ligne | Recherche, signet, action, question, décision, idée, important, commentaire, correction, suppression, renommer un intervenant | onglet Transcription |
| Onglet flux de travail | Flux actifs, lancement manuel, historique | onglet Flux |
| Notes et commentaires | Notes privées enregistrées seules, commentaires avec @mention | onglet Notes |
| Réunions liées | Mêmes participants ou même titre | onglet Réunions liées |
| En-tête : espace, exporter, courriel, copier le lien, partager, renommer, archiver | Tout, plus « m'envoyer sur WhatsApp » | page réunion |
| Export | Word, PDF (impression), texte, Markdown, sous-titres .srt, JSON | menu Exporter |
| Partager vers Drive, OneDrive, Dropbox, Notion, Slack | Slack direct ; les autres via un scénario Make/Zapier/n8n | menu Partager, Intégrations |
| Colonne de droite : privée, partage, étiquettes, espace, série, donut du temps de parole | Tout | page réunion |
| Recherche globale avec filtres et tri | Titres, transcriptions, rapports, participants ; filtres date, plateforme, étiquette, participant ; 5 tris | `/recherche` |
| Partagé avec moi | Oui | `/partages` |
| Espaces (membres, autorisations, rangement auto) | Oui, avec règle de rangement automatique | `/espaces` |
| Bibliothèque d'invites : les miennes, équipe, explorer | Oui | `/invites` |
| Chat IA sur plusieurs réunions | Oui | `/chat` |
| Archive | Oui | `/archive` |
| Tableau de rapports + export CSV | Temps total, moyenne, par plateforme, filtres, CSV | `/rapports` |
| Modèles de flux de travail et intégrations | 17 modèles (courriel, WhatsApp, Slack, stand-up, Drive, OneDrive, Dropbox, Notion, Linear, HubSpot, Pipedrive, coaching, recrutement, 1:1, ordre du jour…) | `/flux` |
| Outils IA | Audio en texte, vidéo en texte, dictaphone, sous-titres, travail sur un texte | `/outils` |
| Réunions gratuites par parrainage | +5 réunions et +1 crédit par invitation acceptée, lien unique, partage WhatsApp | `/parrainage` |
| Widget d'aide (accueil, messages, aide, nouveautés) | Oui, avec FAQ et messages à l'équipe | bulle en bas à droite |
| Enquête de satisfaction (NPS) | Après 3 réunions | automatique |
| Fenêtre « passer au forfait supérieur », mensuel/annuel | Oui, prix en monnaie locale, Mobile Money ou carte | `/tarifs` |
| Page tarifs avec tableau comparatif et FAQ | Oui | `/tarifs` |
| Paramètres (profil, équipe, facturation…) | Profil, extension et robot, intégrations, équipe, facturation, données | `/parametres` |

## Ajouts pour l'Afrique
- Bot WhatsApp : une note vocale transférée devient une réunion, le rapport écrit et lu revient sur WhatsApp.
- Rapport lu à voix haute dans chaque réunion.
- Paiement Mobile Money (PawaPay, CinetPay) et carte (Flutterwave, Paystack), prix dans 20 pays et leur monnaie.
- Enregistreur web qui reprend après une coupure réseau.

## Limites connues
- Notion, Google Drive, OneDrive, Dropbox, HubSpot, Pipedrive et Linear passent par un webhook Make/Zapier/n8n, pas par une connexion directe.
- Les prix et taux de change sont indicatifs, à valider.
- La lecture des sous-titres Meet/Teams dépend de leur interface et pourra demander des retouches ; le son reste transcrit dans tous les cas.
- Zoom dans l'application de bureau : passer par le robot ou l'enregistreur.
- Interface en swahili et wolof : à traduire (le mécanisme est prêt).
