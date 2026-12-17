![Basalte Cluster](assets/banniere.png)

<p align="center">![Licence MIT](https://img.shields.io/badge/licence-MIT-386BFF) ![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-00D9FF) ![Python](https://img.shields.io/badge/Python-3.11%2B-925CFF) ![Ollama](https://img.shields.io/badge/Ollama-compatible-111B2B) ![llama.cpp](https://img.shields.io/badge/llama.cpp-RPC-925CFF)</p>

<p align="center"><b>Deux PC, deux cartes graphiques, une seule IA : le contrôleur répartit les demandes, rend la carte au joueur dès qu'une partie commence, et peut fusionner les deux cartes pour un modèle trois fois plus rapide.</b></p>

---

## Sommaire
- [Ce que c'est](#ce-que-cest)
- [La page de contrôle](#la-page-de-contrôle)
- [Comment ça marche](#comment-ça-marche)
- [Les chiffres](#les-chiffres)
- [Ce qu'il y a dans le dépôt](#ce-quil-y-a-dans-le-dépôt)
- [Démarrage rapide](#démarrage-rapide)
- [Les raccourcis](#les-raccourcis)
- [Documentation](#documentation)

## Ce que c'est

Un seul programme Python (`cluster.py`, bibliothèque standard uniquement) qui se place **devant Ollama** :

- 🔀 **Relais** : Hermes, la Salle et Job Hunter lui parlent comme à Ollama ou à OpenAI ; il choisit la carte qui répond.
- 🥇 **File à priorités** : la voix passe avant tout, les tâches de fond attendent.
- 🎮 **Mode jeu automatique** : un jeu se lance sur le second PC, sa carte est rendue aussitôt ; 10 minutes sans jeu, elle repart à l'IA.
- 🧩 **Fusion des deux cartes** : un gros modèle (55 milliards de paramètres) réparti sur les deux PC par llama.cpp RPC.
- 🛟 **Secours** : si une machine tombe, les demandes partent sur l'autre ; un chien de garde relance le contrôleur.
- 📟 **Page de contrôle et alertes Discord** : état des machines, demandes du jour, bouton prêter / reprendre.
- 💾 **Sauvegarde quotidienne** des deux PC.

## La page de contrôle

![La page de contrôle](assets/page-de-controle.png)

## Comment ça marche

```mermaid
flowchart LR
  H[Hermes · 9 agents] --> R
  S[Salle vocale] -- priorité 0 --> R
  J[Job Hunter] --> R
  subgraph NV[PC-NVIDIA]
    R[Relais :11500<br/>file à priorités]
    O1[(Ollama<br/>RTX 3060)]
    RPC[ggml-rpc-server]
  end
  subgraph AMD[PC-AMD]
    A[Mode auto<br/>détecte les jeux]
    O2[(Ollama<br/>RX 6700 XT)]
    L[llama-server<br/>gros modèle]
  end
  R --> O1
  R -- prêté --> O2
  R -- fusion --> L
  L <-->|RPC| RPC
  A -- prêter / reprendre --> R
```

Les trois situations (pas prêté, prêté, fusion) et le passage de l'une à l'autre : [docs/fonctionnement.md](docs/fonctionnement.md).

## Les chiffres

| Configuration | Vitesse d'écriture |
|---|---|
| qwen3.5 9B sur la RX 6700 XT | 18,7 jetons/s |
| qwen4 55B (IQ3) sur une seule carte | 22 jetons/s |
| **qwen4 55B sur les deux cartes (fusion)** | **62 jetons/s** au banc d'essai, 35 en vrai avec 64K de contexte |
| Retour d'un relais tué | 95 s, tout seul |

## Ce qu'il y a dans le dépôt

```
basalte-cluster/
├── controleur/
│   ├── cluster.py                le contrôleur : relais, file, page, mode auto, fusion, alertes, sauvegardes
│   ├── page.html                 la page de contrôle
│   ├── cluster.exemple.json      réglages d'exemple (second PC)
│   ├── ouvrir-port-amd.ps1       n'ouvre l'Ollama du second PC qu'au PC principal
│   ├── raccourcis/               un double-clic par action (prêter, reprendre, état, fusion…)
│   └── pour-pc-nvidia/
│       ├── cluster.json          réglages d'exemple (PC principal)
│       ├── brancher.ps1          branche Hermes et la Salle sur le relais (ou en direct)
│       ├── relancer-passerelle-au-calme.ps1
│       ├── lancer-moteur.py      lance un serveur llama.cpp et le relance s'il s'arrête
│       └── moteur.json           ses réglages
├── docs/                         la documentation
└── assets/                       les images du README
```

## Démarrage rapide

```powershell
cd controleur
Copy-Item cluster.exemple.json cluster.json   # puis mets tes adresses
python cluster.py etat                         # état des deux machines
python cluster.py                              # lance le relais et la page sur :11500
```

L'installation complète sur les deux PC : [docs/installation.md](docs/installation.md).

## Les raccourcis

| Fichier | Ce qu'il fait |
|---|---|
| `preter-amd.cmd` / `reprendre-amd.cmd` | Donner la carte du second PC à l'IA, ou la reprendre |
| `mode-auto-oui.cmd` / `mode-auto-non.cmd` | Mode jeu automatique en marche ou en pause |
| `jeu-detecte.cmd` | Dit ce que le mode auto voit en ce moment |
| `fusion-oui.cmd` / `fusion-non.cmd` | Utiliser la fusion au prochain prêt, ou non |
| `etat.cmd` | L'état des deux machines |
| `choisir-code.cmd` | Choisir le code de la page (seule l'empreinte est gardée) |
| `controleur.cmd` | Lancer le contrôleur à la main |

## Documentation

| Page | Contenu |
|---|---|
| [Installation](docs/installation.md) | Le PC principal, le second PC, vérifier |
| [Fonctionnement](docs/fonctionnement.md) | Relais, file à priorités, mode jeu, fusion, garde-fous |
| [Réglages](docs/reglages.md) | Toutes les clés de `cluster.json` |
| [Dépannage](docs/depannage.md) | Les pannes déjà vues et leur remède |
| [Journal de bord](docs/journal-de-bord.md) | Le carnet détaillé : essais, mesures, décisions |

> Les adresses dans les fichiers sont des exemples : `192.168.1.10` = le PC de l'IA (PC-NVIDIA), `192.168.1.20` = le second PC (PC-AMD). Aucun token, code, identifiant Discord ni donnée personnelle n'est dans ce dépôt.

## Les autres parties de Basalte

| | Dépôt | Ce que c'est |
|---|---|---|
| 🗺️ | [basalte](https://github.com/sfrayan/basalte) | La carte du projet : architecture, matériel, historique |
| 🐝 | [basalte-lab](https://github.com/sfrayan/basalte-lab) | La Ruche : 9 agents Hermes sur Discord |
| 🎙️ | [basalte-salle](https://github.com/sfrayan/basalte-salle) | Les réunions vocales avec les agents |
| ⚡ | [basalte-cluster](https://github.com/sfrayan/basalte-cluster) | Le contrôleur d'IA à deux PC |
| 🛠️ | [basalte-atelier](https://github.com/sfrayan/basalte-atelier) | Le poste de travail pour suivre et piloter les agents |
| 🧰 | [basalte-outils](https://github.com/sfrayan/basalte-outils) | Installation, accès, sauvegarde, déploiement |
| 💼 | [jobhunter](https://github.com/sfrayan/jobhunter) | Job Hunter, l'appli de recherche d'emploi (projet à part) |

## Licence

[MIT](LICENSE)
