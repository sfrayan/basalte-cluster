![Basalte Cluster](assets/banniere.png)

<p align="center"><img alt="Licence MIT" src="https://img.shields.io/badge/licence-MIT-386BFF"> <img alt="Windows" src="https://img.shields.io/badge/Windows-10%20%7C%2011-00D9FF"> <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-925CFF"> <img alt="Ollama" src="https://img.shields.io/badge/Ollama-compatible-111B2B"> <img alt="llama.cpp" src="https://img.shields.io/badge/llama.cpp-RPC-925CFF"></p>

<p align="center"><b>Deux PC, deux cartes graphiques, une seule IA : les deux cartes répondent aux agents en même temps, la carte du joueur lui est rendue dès qu'une partie commence, et on peut aussi les fusionner pour un modèle plus gros.</b></p>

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

Un seul programme Python (`cluster.py`, bibliothèque standard uniquement) qui se place **devant les moteurs d'IA** (llama.cpp et Ollama) :

- 🤝 **Mode travail** : chaque PC fait tourner son propre serveur llama.cpp avec plusieurs places à la fois (4 sur PC-NVIDIA, 3 sur PC-AMD). Jusqu'à 6 ou 7 agents sont servis **en même temps**, et chaque agent revient toujours sur la même carte, où sa consigne reste en mémoire.
- 🔀 **Relais** : Hermes, la Salle et Job Hunter lui parlent comme à Ollama ou à OpenAI ; il choisit la carte qui répond.
- 🥇 **File à priorités** : la voix passe avant tout, les tâches de fond attendent.
- 🎮 **Mode jeu automatique** : un jeu se lance sur le second PC, sa carte est rendue aussitôt ; 10 minutes sans jeu, elle repart à l'IA.
- 🧩 **Fusion des deux cartes** (au choix) : un gros modèle (55 milliards de paramètres) réparti sur les deux PC par llama.cpp RPC.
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
    R[Relais :11500<br/>file à priorités<br/>même agent = même carte]
    M1[(llama.cpp<br/>RTX 3060 · 4 places)]
  end
  subgraph AMD[PC-AMD]
    A[Mode auto<br/>détecte les jeux]
    M2[(llama.cpp<br/>RX 6700 XT · 3 places)]
  end
  R --> M1
  R -- tunnel SSH, quand il est prêté --> M2
  A -- prêter / reprendre --> R
```

Les situations (pas prêté, mode travail, fusion) et le passage de l'une à l'autre : [docs/fonctionnement.md](docs/fonctionnement.md).

## Les chiffres

| Configuration | Vitesse d'écriture |
|---|---|
| **Mode travail : 6 demandes à la fois, 3 par PC (qwen3.5 9B)** | **97 jetons/s au total** |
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
│       ├── lancer-moteur.py      lance le serveur llama.cpp de PC-NVIDIA (tâche Basalte_IA) et le relance s'il s'arrête
│       └── moteur.json           ses réglages (modèle, 4 places, contexte)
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
| `python cluster.py moteur oui` / `non` | Sur PC-AMD : servir les agents avec llama.cpp quand il est prêté (mode travail), ou prêter Ollama seul |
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
