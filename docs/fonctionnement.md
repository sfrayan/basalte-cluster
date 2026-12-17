# Comment marche le contrôleur

## Un relais devant Ollama
Tous les programmes qui ont besoin d'IA (Hermes, la Salle, Job Hunter) parlent au relais sur le port 11500, avec la même API qu'Ollama (`/api/chat`, `/api/generate`) ou qu'OpenAI (`/v1/chat/completions`). Le relais décide où envoyer chaque demande, et chaque réponse dit qui a répondu (`X-Cluster-Serveur`, `X-Cluster-Modele`).

## La file à priorités
Une carte graphique traite une demande à la fois. Les suivantes attendent **dans le relais**, pas dans Ollama, et la plus importante passe en premier :

| Priorité | Qui |
|---|---|
| 0 | La voix (`/api/chat`, la Salle) |
| 5 | Tout le reste (agents, tâches, Job Hunter) |
| 0 à 9 | Au choix avec l'en-tête `X-Priorite` |

## Les situations

```mermaid
stateDiagram-v2
  [*] --> PasPrete
  PasPrete: PC-AMD joue<br/>tout va sur PC-NVIDIA
  Prete: PC-AMD prêté<br/>débordement vers son Ollama
  Fusion: Fusion<br/>gros modèle sur les 2 cartes
  PasPrete --> Prete: 10 min sans jeu / preter
  Prete --> Fusion: fusion oui (40 s à 2 min)
  Fusion --> PasPrete: jeu détecté / reprendre
  Prete --> PasPrete: jeu détecté / reprendre
  Fusion --> Prete: panne (90 s) ou échec
```

## Le mode jeu automatique
Sur PC-AMD, `cluster.py auto` regarde toutes les 20 s :
- un programme installé par Steam, Epic, Riot, Ubisoft, EA, GOG, Battle.net ou Xbox, ou un programme inconnu qui prend plus de 25 % de la carte ou 2 Go de sa mémoire : **reprise immédiate**, la carte est rendue au jeu ;
- 10 minutes sans jeu : **reprêt**.
Un choix fait à la main tient tant que la situation ne change pas.

## La fusion des deux cartes
Avec llama.cpp en RPC, le PC principal prête sa carte au second (`ggml-rpc-server`, port 50052), et le second fait tourner un gros modèle (qwen4 55B en IQ3) réparti sur les deux. Le relais traduit les demandes et les envoie par un tunnel SSH. Pendant la fusion, le modèle habituel est déchargé du PC principal. Détail et mesures : `journal-de-bord.md`.

## Les garde-fous
- Le PC principal ne reçoit que son modèle : une demande d'un autre modèle y est remplacée, sinon Ollama déchargerait le modèle principal (24 Go en mémoire) et tout le monde attendrait.
- Le relais refuse de télécharger, supprimer ou créer des modèles.
- Seuls les PC listés dans `clients_relais` peuvent utiliser le relais. La page est lisible du réseau local, mais les boutons demandent le code (5 essais faux = 5 minutes de blocage).
- Alertes Discord : IA hors ligne plus de 2 min, carte à 85 °C, moins de 300 Mo de mémoire libre, Hermes ou la Salle arrêtés, pas de sauvegarde depuis 3 jours. Un message « Rétabli » suit.
- Chien de garde : si le contrôleur ne répond plus pendant une minute, le second PC relance sa tâche par SSH.
- Fusion coupée après 2 plantages en 24 h.

## En cours
Le chantier suivant fait travailler les deux cartes **en même temps** plutôt que l'une après l'autre : un serveur llama.cpp par carte, avec plusieurs places en parallèle (`pour-pc-nvidia/lancer-moteur.py` et `moteur.json`), pour que plusieurs agents soient servis à la fois.
