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
  PasPrete: PC-AMD joue<br/>tout va sur PC-NVIDIA (4 places)
  Travail: Mode travail<br/>2 serveurs llama.cpp, 7 places
  Fusion: Fusion<br/>gros modèle sur les 2 cartes
  PasPrete --> Travail: 10 min sans jeu / preter
  Travail --> PasPrete: jeu détecté / reprendre
  PasPrete --> Fusion: preter avec fusion oui
  Fusion --> PasPrete: jeu détecté / reprendre
```

## Le mode travail (depuis le 18/12)
C'est le mode normal quand PC-AMD est prêté.
- PC-NVIDIA fait tourner llama.cpp (CUDA) avec qwen3.5 9B et **4 places** en parallèle, dont une gardée pour la voix (`pour-pc-nvidia/lancer-moteur.py`, tâche `Basalte_IA`).
- PC-AMD fait tourner le même modèle avec llama.cpp (Vulkan) et **3 places**. Le relais l'atteint par un tunnel SSH (port 18081), rien n'est ouvert de plus sur le réseau.
- Le relais remplit les places libres des deux cartes. Un même agent revient toujours sur la même carte quand elle est libre : sa consigne (âme et outils, environ 37 000 caractères) y reste en cache et n'est pas relue à chaque tour.
- Les agents demandent un modèle par son rôle : `ruche-chef` (Nestor, Athéna) ou `ruche-equipe` (les autres). Le relais traduit ces noms vers les cartes disponibles (`modeles_ruche`).
- Mesuré le 18/12 : 6 demandes à la fois, 3 par PC, 97 jetons/s au total.
- Après 2 plantages de PC-AMD en 24 h, le mode travail est coupé tout seul (`cluster.py moteur oui` pour le remettre).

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

## Ce qui freine encore
Hermes envoie au modèle 20 000 à 48 000 jetons par tour (âme, outils, historique). Le cache par agent et le script `alleger-agents.py` de la Ruche ([basalte-lab](https://github.com/sfrayan/basalte-lab)) réduisent ce coût, mais c'est encore lui qui fixe le temps de réponse.
