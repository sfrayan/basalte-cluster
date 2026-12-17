# Basalte Cluster : le contrôleur d'IA à deux PC

Un seul petit programme Python (`cluster.py`, rien à installer) qui fait travailler deux PC ensemble pour l'IA locale : un PC avec une carte NVIDIA toujours allumé, et un PC de jeu avec une carte AMD qui prête sa carte quand il est libre.

## Ce qu'il fait

- **Relais** : Hermes, la Salle et Job Hunter parlent au relais (port 11500) au lieu de parler à Ollama. Il envoie chaque demande au bon serveur et passe tout seul à l'autre si le premier ne répond pas.
- **File à priorités** : chaque carte graphique traite une demande à la fois. Les autres attendent dans le relais et la plus importante passe en premier : la voix (`/api/chat`) = 0, le reste = 5, ou l'en-tête `X-Priorite` (0 à 9).
- **Débordement** : quand le PC principal est occupé et que le second est prêté et libre, la demande suivante part sur le second au lieu d'attendre.
- **Fusion des deux cartes** : avec [llama.cpp](https://github.com/ggml-org/llama.cpp) en RPC, un gros modèle (qwen4 55B iq3) est réparti sur la RTX 3060 et la RX 6700 XT. Mesuré : **62 jetons par seconde**, contre 22 sur une seule carte.
- **Mode jeu automatique** : un jeu détecté sur le second PC le reprend tout de suite ; 10 minutes sans jeu, il est reprêté. Un choix manuel tient jusqu'à ce que la situation change.
- **Page de contrôle** : `http://ADRESSE-DU-PC:11500/` montre l'état des deux PC (mémoire, carte, température, modèles chargés), les agents Hermes et la Salle, les statistiques du jour et l'historique des demandes. Les boutons demandent un code.
- **Garde-fous** : alertes sur Discord (température, mémoire, panne), sauvegarde quotidienne, chien de garde qui relance le contrôleur, fusion coupée après 2 plantages en 24 h.

## Comment ça marche

```mermaid
flowchart LR
  H[Hermes : 9 agents] --> R
  S[Salle vocale] --> R
  J[Job Hunter] --> R
  R{{Relais :11500<br/>file à priorités}}
  R -->|toujours| N[(Ollama PC-NVIDIA<br/>qwen4)]
  R -->|prêté + libre| A[(Ollama PC-AMD<br/>qwen3.5:9b)]
  R -->|fusion active| L[llama-server PC-AMD<br/>qwen4 55B]
  L <-->|RPC :50052| G[ggml-rpc-server<br/>PC-NVIDIA]
  P[Page de contrôle] --- R
  AU[Mode auto PC-AMD<br/>détecte les jeux] -->|prêter / reprendre| R
```

| Situation | Ce qui se passe |
|---|---|
| PC-AMD pas prêté (il joue) | Tout va sur PC-NVIDIA, une demande à la fois |
| PC-AMD prêté, fusion coupée | Débordement : la 2e demande part sur PC-AMD |
| PC-AMD prêté, fusion active | Tout part sur le modèle réparti sur les deux cartes |
| Un PC tombe | Bascule sur l'autre en 90 s au plus |

## Règles du relais

- Le PC principal ne reçoit que son modèle : une demande d'un autre modèle y est remplacée, sinon Ollama déchargerait le modèle principal et tout le monde attendrait.
- Le relais refuse de télécharger, supprimer ou créer des modèles, et refuse une demande sans modèle lisible.
- Seul le PC principal peut utiliser le relais (`clients_relais` pour en ajouter). Depuis le réseau, la page se lit librement, mais les boutons demandent le code. 5 essais faux = 5 minutes de blocage.
- Chaque réponse porte `X-Cluster-Serveur` et `X-Cluster-Modele`, pour savoir qui a répondu.

## Ce qu'il y a dedans

- `cluster.py` : tout le programme (relais, relevés, page, mode auto, fusion, alertes, sauvegarde). `page.html` : la page.
- `cluster.exemple.json` : les réglages du second PC. Copie-le en `cluster.json` et mets tes adresses et tes chemins.
- `pour-pc-nvidia/` : les réglages du PC principal, `brancher.ps1` (relie Hermes au relais, ou revient en direct), `relancer-passerelle-au-calme.ps1`.
- Les raccourcis `.cmd` : `preter-amd`, `reprendre-amd`, `mode-auto-oui/non`, `fusion-oui/non`, `choisir-code`, `etat`, `controleur`.
- `ouvrir-port-amd.ps1` : n'ouvre l'Ollama du second PC qu'au PC principal.
- `LISEZMOI.md` : le journal détaillé, étape par étape, avec les mesures.

## Pour l'essayer

Il te faut Python 3.11 ou plus et Ollama sur chaque PC. Pour la fusion, il faut llama.cpp (Vulkan sur la carte AMD, CUDA sur la NVIDIA).

1. Copie `cluster.exemple.json` en `cluster.json` et mets tes adresses.
2. Lance `controleur.cmd`, puis ouvre `http://localhost:11500/`.
3. Choisis ton code avec `choisir-code.cmd` (seule son empreinte est gardée).
4. Pour Hermes : `pour-pc-nvidia\brancher.ps1`, puis relance sa passerelle.

## Limites connues

- Si le contrôleur s'arrête, plus personne n'a d'IA : le chien de garde le relance, et `brancher.ps1 -Vers direct` remet Hermes sur Ollama.
- Sous longue charge, le PC-AMD de test s'est éteint net deux fois (alimentation ou pilote). Avant de le reprêter : baisser la limite de puissance de la carte et faire un essai surveillé.
- Hermes ne distingue pas encore le fondateur, les cartes et les tâches planifiées : tout passe en priorité 5.

Les adresses dans les fichiers sont des exemples : `192.168.1.10` = le PC de l'IA (PC-NVIDIA), `192.168.1.20` = le second PC (PC-AMD). Remplace-les par les tiennes. Aucun code, aucun token et aucun identifiant Discord ne sont dans le dépôt.

## Les autres parties de Basalte

| Dépôt | Ce que c'est |
|---|---|
| [basalte](https://github.com/sfrayan/basalte) | La carte de tout le projet : schéma, historique, par où commencer |
| [basalte-lab](https://github.com/sfrayan/basalte-lab) | La Ruche : 9 agents Hermes, chacun son bot Discord |
| [basalte-salle](https://github.com/sfrayan/basalte-salle) | La Salle : réunions vocales avec les agents sur Discord |
| [basalte-cluster](https://github.com/sfrayan/basalte-cluster) | Le contrôleur d'IA : relais, page de contrôle, secours, mode jeu, fusion des 2 cartes |
| [basalte-atelier](https://github.com/sfrayan/basalte-atelier) | L'Atelier : le poste de travail pour suivre et piloter les agents |
| [basalte-outils](https://github.com/sfrayan/basalte-outils) | Les outils autour : accès à distance, installation, sauvegarde, déploiement |
| [jobhunter](https://github.com/sfrayan/jobhunter) | Job Hunter : l'appli de recherche d'emploi, projet à part |

## Licence

MIT
