# Basalte AI Cluster : prototype v0

Écrit le 17/12/2026, d'après `../audit/AUDIT-TROIS-MACHINES.md` (sections 4 à 6). Ce dossier est hors du dépôt public Job Hunter (`pc-nvidia/` est ignoré par git).

## Où il tourne (depuis le 17/12, étape 1)

- **Le contrôleur tourne sur PC-NVIDIA**, dans `C:\Users\AI\kit-cluster` (27 Mo de mémoire). Il écoute sur PC-NVIDIA seulement : `http://127.0.0.1:11500`. Journal : `kit-cluster\journaux\controleur.log`. Il se relance seul à l'ouverture de session de PC-NVIDIA (tâche planifiée « Basalte_Cluster », pythonw, sans fenêtre). Pour l'arrêter : Stop-ScheduledTask Basalte_Cluster.
- **PC-AMD garde ses raccourcis** `preter-amd.cmd` et `reprendre-amd.cmd` : ils démarrent ou arrêtent son Ollama, et préviennent le contrôleur de PC-NVIDIA par SSH. Prêté, l'Ollama de PC-AMD écoute sur le réseau.
- **Pare-feu de PC-AMD** (fait le 17/12) : deux règles « ollama.exe » créées par Windows laissaient tout le réseau joindre Ollama. `ouvrir-port-amd.ps1` (à lancer en administrateur) les désactive et n'autorise que PC-NVIDIA.
- Réglages de PC-NVIDIA : `pour-pc-nvidia\cluster.json` (copié là-bas en `cluster.json`).

## Étapes 2 et 3 (17/12)

- **Page sur le portable** : `http://192.168.1.10:11500/` (adresse de PC-NVIDIA). Le contrôleur écoute sur le réseau ; une règle de pare-feu de PC-NVIDIA (« Basalte - page du cluster (reseau local) ») n'ouvre le port 11500 qu'au réseau local. Depuis une autre machine, la page se lit librement, le bouton demande le code, et **le relais d'IA est refusé** (seul PC-NVIDIA lui-même peut l'utiliser ; liste `clients_relais` pour en ajouter).
- **Le code** se choisit sur PC-AMD avec `choisir-code.cmd` : il est tapé là, seule son empreinte part vers PC-NVIDIA.
- **Prêter depuis la page** ne démarre pas l'IA de PC-AMD (le contrôleur ne peut pas la lancer d'ici) : il faut que `preter-amd.cmd` ait été lancé. « Reprendre » depuis la page arrête l'envoi des demandes ; pour libérer la carte, `reprendre-amd.cmd` sur PC-AMD.
- **Hermes et la Salle passent par le relais** (`127.0.0.1:11500` au lieu de `11434`) : 9 `config.yaml` de Hermes et `salle\salle.py`, sauvegardés en `*.avant-cluster-AAAAMMJJ-HHMM`. Pour revenir en direct : `kit-cluster\brancher.ps1 -Vers direct`, puis relancer la Salle et la passerelle.
- **Débordement** : quand PC-AMD est prêté et libre et que PC-NVIDIA traite déjà une demande, la suivante part sur PC-AMD (`qwen3.5:9b`, sans « réflexion ») au lieu d'attendre. Testé avec un faux PC-NVIDIA occupé : réponse en 0,2 s. Quand PC-AMD n'est pas prêté, rien ne change : tout attend son tour sur PC-NVIDIA.
- **File à priorités (R-06, étape 2)** : le relais tient une place par serveur (Ollama n'en traite qu'une à la fois). Les demandes attendent dans le relais, et la meilleure priorité passe en premier : la voix (`/api/chat`, la Salle) = 0, le reste = 5. Un programme peut donner la sienne avec l'en-tête `X-Priorite` (0 à 9). Testé : une demande vocale arrivée derrière deux demandes d'agents passe devant elles. Limite : Hermes ne distingue pas encore le fondateur, les cartes et les tâches planifiées (tout est à 5).
- **Point faible** : si le contrôleur s'arrête, Hermes et la Salle n'ont plus d'IA. La tâche planifiée le relance s'il plante (3 essais) ; `brancher.ps1 -Vers direct` est le retour en arrière.

## Ce que c'est

Un seul petit programme, `cluster.py` (Python, sans rien à installer), qui fait trois choses :

1. **Il surveille** les deux serveurs d'IA : en ligne ou non, version d'Ollama, temps de réponse, modèles chargés, mémoire vive libre, mémoire de la carte graphique, température (PC-NVIDIA). PC-NVIDIA est relevé par SSH, en lecture seule.
2. **Il sert de relais** : un programme qui parle à `http://localhost:11500` au lieu d'Ollama est envoyé au bon serveur.
3. **Il sert une page de contrôle** : `http://localhost:11500/cluster` (ou `/` depuis un navigateur), avec un bouton « Prêter PC-AMD » / « Reprendre PC-AMD ».

## Les deux modes

| Mode | Ce qui se passe |
|---|---|
| **PC-AMD pas prêté** (par défaut) | Son Ollama est arrêté, la carte est libre pour jouer. Tout va à PC-NVIDIA |
| **PC-AMD prêté** | Son Ollama tourne (modèles sur `D:\IA\modeles-ollama`). Les demandes pour `qwen3.5:9b` y vont ; `qwen4-uncensored` reste sur PC-NVIDIA |

## Règles du relais

- Si le serveur choisi ne répond pas, le relais passe **tout seul** à l'autre. Si le modèle demandé n'y est pas, il y demande le modèle de secours (`qwen3.5:9b`).
- PC-AMD n'est **jamais** utilisé quand il n'est pas prêté.
- PC-NVIDIA ne reçoit que `qwen4-uncensored` pour écrire : une demande d'un autre modèle y est remplacée par qwen4. Sinon Ollama déchargerait qwen4 (24 Go) pour charger l'autre, et Hermes attendrait.
- Le relais refuse de télécharger, supprimer ou créer des modèles (`/api/pull`, `/api/delete`…).
- Une demande sans modèle lisible est refusée plutôt qu'envoyée au hasard.
- Chaque réponse porte les en-têtes `X-Cluster-Serveur` et `X-Cluster-Modele` ; la page montre les dernières demandes et le pourquoi de chaque choix.

## Utilisation sur PC-AMD

| Fichier | Effet |
|---|---|
| `controleur.cmd` | Lance la page et le relais. Fermer la fenêtre les arrête (Ollama et Hermes continuent) |
| `preter-amd.cmd` | Démarre l'Ollama de PC-AMD et passe en mode « prêté » |
| `reprendre-amd.cmd` | Passe en mode « pas prêté » et arrête l'Ollama que le programme avait lancé (jamais un autre) |
| `etat.cmd` | Affiche l'état une fois, sans rien lancer |

Réglages : `cluster.json` (modèle : `cluster.exemple.json`). L'état du mode est dans `etat.json`, le journal d'Ollama de PC-AMD dans `journaux\`.

## Sécurité

- Le contrôleur n'écoute que **sur PC-AMD lui-même** (`127.0.0.1`). Rien n'est ouvert sur le réseau.
- S'il écoute un jour sur le réseau : il refuse toute adresse hors réseau local, la lecture est libre, et prêter/reprendre demande un **code** (`python cluster.py pin`, seule son empreinte est gardée ; 5 essais faux = 5 minutes de blocage). Depuis la machine du contrôleur, pas de code.

## Testé le 17/12

- État des deux serveurs, page, bascule par la page et par les raccourcis : OK. Après « Reprendre », l'Ollama de PC-AMD est arrêté et sa carte retombe à 1,2 Go.
- Relais vers PC-AMD : `qwen3.5:9b` répond en 0,2 s une fois chargé (12 s au premier appel, chargement compris), réponses mot à mot OK.
- Panne de PC-NVIDIA **simulée** (fausse adresse, PC-NVIDIA pas touché) : une demande `qwen4-uncensored` part seule sur PC-AMD en `qwen3.5:9b`, réponse en 4,6 s.
- Aucune demande de test n'a été envoyée à l'Ollama de PC-NVIDIA (seulement la version et la liste des modèles).

## Ce qui n'est pas fait (et pourquoi)

| Étape | Ce qu'il faut | Pourquoi ce n'est pas fait |
|---|---|---|
| Ouvrir la page depuis le portable | Le contrôleur écoute sur le réseau + une règle de pare-feu sur PC-AMD (port 11500, réseau local seulement) + un code | Ouvrir un port demande ton accord |
| Faire passer Hermes par le relais | Changer l'adresse d'Ollama dans Hermes | Seulement une fois le relais sur PC-NVIDIA : sinon Hermes dépendrait de PC-AMD |
| Priorités (voix > fondateur > cartes > tâches > Job Hunter) | La file à priorités de R-06 | Étape suivante, une fois le relais devant Hermes |
| Détection automatique du jeu | Charge de la carte, avec un délai | Volontairement plus tard (audit, section 4) |

## Mode automatique (PC-AMD)

`python cluster.py auto` tourne sur PC-AMD et surveille toutes les 20 secondes :

- **Tu lances un jeu** (un programme installé par Steam, Epic, Riot, Ubisoft, EA, GOG, Battle.net ou Xbox,
  ou un programme inconnu qui prend plus de 25 % de la carte ou plus de 2 Go de sa mémoire) :
  PC-AMD est repris aussitôt, son Ollama est coupé et la carte est libre.
- **Plus aucun jeu depuis 10 minutes** : PC-AMD est reprêté à l'IA.
- **Un choix fait à la main** (preter-amd.cmd, reprendre-amd.cmd ou le bouton de la page) est respecté
  tant que la situation ne change pas. Exemple : tu prêtes PC-AMD pendant une partie, il reste prêté
  jusqu'à la fin de la partie, puis le mode automatique reprend la main.
- Le bouton « Reprendre » de la page coupe maintenant vraiment l'IA de PC-AMD (le mode auto l'applique).

Raccourcis : `mode-auto-non.cmd` (pause), `mode-auto-oui.cmd` (reprise), `jeu-detecte.cmd` (dit ce qui est vu).
Réglages dans cluster.json, `serveurs.amd.auto` : `minutes_sans_jeu_avant_pret`, `seuil_charge_pct`,
`seuil_vram_mo`, `jeux` (noms de programmes à toujours compter comme jeux), `pas_des_jeux` (à ignorer).
Journal : `journaux\auto.log`.

## Page complète et alertes Discord (PC-NVIDIA)

- PC-AMD envoie son relevé (mémoire, carte, jeu en cours, mode auto, dernière sauvegarde) au contrôleur
  de PC-NVIDIA toutes les 20 s (`POST /cluster/releve`, accepté seulement de 192.168.1.20 : `releves_distants`).
- Sur PC-NVIDIA (`"agents": true`), le relevé compte aussi la passerelle Hermes et la Salle.
- « Aujourd'hui » : nombre de demandes, voix, débordements, attentes ; historique complet dans
  `journaux\demandes-AAAA-MM.jsonl`.
- Alertes (`alertes` dans cluster.json) postées par le bot de Hermes dans le salon du Gardien : IA hors ligne
  plus de 2 min, carte à 85 °C ou plus, moins de 300 Mo de mémoire vive pendant 5 min, Hermes ou la Salle
  arrêtés plus de 3 min, plus de nouvelles du mode auto depuis 10 min, pas de sauvegarde depuis 3 jours.
  Un message « Rétabli » suit quand c'est réglé. Le jeton est lu dans le .env de Hermes, jamais recopié.
  Test : `python cluster.py alerte-test` sur PC-NVIDIA.

## Job Hunter par le relais

`%USERPROFILE%\.jobhunter\reglages.env` (copie avant : `reglages.env.avant-cluster`) :
`JOBHUNTER_IA_URL=http://192.168.1.10:11500`, modèles `qwen4-uncensored:latest,qwen3.5:9b`, secours
Ollama de PC-AMD en direct. Le relais protège qwen4 (un autre modèle n'est jamais chargé sur PC-NVIDIA) et
déborde vers PC-AMD quand il est prêté. PC-AMD est dans `clients_relais` du contrôleur de PC-NVIDIA.

## Sauvegardes et pannes

- Une fois par jour (hors partie), le mode auto de PC-AMD sauvegarde dans `D:\Sauvegardes\Basalte` :
  `pc-nvidia-*.tgz` (Hermes sans programmes ni caches, la Salle sans venv ni modèles, kit-cluster) et
  `pc-amd-*.tgz` (`.jobhunter` et le dossier du cluster). 14 de chaque gardées. À la main : `python cluster.py sauvegarde`.
- Chien de garde : si le contrôleur de PC-NVIDIA ne répond plus pendant ~1 min, le mode auto de PC-AMD
  relance sa tâche `Basalte_Cluster` par SSH.
- Tests faits le 17/12 : relais tué → revenu seul en 95 s ; IA de PC-AMD plantée en plein prêt → les demandes
  partent vers PC-NVIDIA, puis reviennent à PC-AMD après `preter`.
- Point faible connu : si PC-NVIDIA lui-même s'éteint, Hermes et la Salle s'arrêtent avec lui (ils y tournent).
  Pour revenir sans relais : `brancher.ps1 -Vers direct` sur PC-NVIDIA.

## Essai de fusion des deux cartes (llama.cpp RPC), 17/12

- llama.cpp b13414 officiel : `D:\IA\llama.cpp\b13414-vulkan` (PC-AMD), `C:\Users\AI\llama.cpp\b13414-cuda` (PC-NVIDIA).
- Modèle : batiai/qwen4-35b:iq3 (55,5 B, MoE, 23,7 Go), copié en `D:\IA\gguf\qwen4-35b-iq3.gguf`.
- Résultats (llama-bench, pp128 / tg32) :
  - PC-AMD seul, une partie des experts en mémoire vive (-ncmoe 22) : 106 / 22 mots par seconde.
  - Les deux cartes ensemble par le réseau (--rpc 192.168.1.10:50052, -ngl 99) : **253 / 62 mots par seconde**.
- Pour le refaire : sur PC-NVIDIA `C:\Users\AI\llama.cpp\liberer.ps1` (arrête Hermes, la Salle, le relais,
  décharge qwen4, lance ggml-rpc-server), activer la règle de pare-feu « Basalte - essai fusion llama.cpp RPC
  (PC-AMD seulement) » (désactivée après l'essai), sur PC-AMD `cluster.py auto non` + `reprendre`, puis
  `llama-server -m D:\IA\gguf\qwen4-35b-iq3.gguf --rpc 192.168.1.10:50052 -ngl 99`. Pour finir :
  `remettre.ps1` sur PC-NVIDIA, `preter` et `auto oui` sur PC-AMD.
- Limite : pendant la fusion, la carte de PC-NVIDIA n'a plus qwen4 ; Hermes et la Salle doivent être branchés
  sur ce llama-server (API compatible OpenAI) ou mis en pause.

## Fusion des deux cartes au quotidien (depuis le 17/12)

Quand PC-AMD est prêté, il ne prête plus son Ollama : il lance le gros qwen4 55B (IQ3) sur les deux cartes
(llama-server sur PC-AMD + ggml-rpc-server sur PC-NVIDIA). Le relais de PC-NVIDIA envoie alors TOUTES les
demandes d'IA (Hermes en /v1, la Salle et Job Hunter en /api/chat, traduites) à ce gros modèle, par un tunnel
SSH ouvert depuis PC-AMD (127.0.0.1:18080 sur PC-NVIDIA). qwen4 est déchargé de PC-NVIDIA pendant ce temps.

- Démarrage (≈ 40 s à 2 min) : les nouvelles demandes attendent, celles en cours finissent sur qwen4.
- Jeu détecté (ou `reprendre`) : PC-NVIDIA retient les demandes, laisse finir la réponse en cours (60 s au plus),
  arrête rpc-server ; PC-AMD arrête llama-server et le tunnel. Tout repart sur qwen4 de PC-NVIDIA seul.
- Panne (PC-AMD éteint, tunnel coupé, rpc-server mort) : le contrôleur de PC-NVIDIA arrête la fusion au bout de 90 s
  et prévient sur Discord. Le mode auto de PC-AMD la relance toutes les 15 min au plus si PC-AMD est toujours prêté.
- Si la fusion ne démarre pas, PC-AMD prête son Ollama comme avant.
- `fusion-oui.cmd` / `fusion-non.cmd` (ou `cluster.py fusion oui|non`) : utiliser la fusion au prochain prêt, ou non.
- Réglages : `serveurs.amd.fusion` (PC-AMD, contexte 64k comme Hermes, cache KV q8_0) et `fusion` (PC-NVIDIA).
- Pare-feu PC-NVIDIA : « Basalte - fusion des 2 cartes (PC-AMD seulement) », TCP 50052, depuis 192.168.1.20,
  programme ggml-rpc-server.exe uniquement.
- Journaux : `journaux\llama-server.log`, `tunnel.log` (PC-AMD), `journaux\rpc-server.log` (PC-NVIDIA).
- Mesuré : 35 mots/s en vrai par le relais avec 64k de contexte.
