# Les réglages (`cluster.json`)

## Communs
| Clé | Rôle |
|---|---|
| `ecoute.hote`, `ecoute.port` | Où écoute le contrôleur (`127.0.0.1` = la machine seule, `0.0.0.0` = le réseau local) |
| `serveur_principal` | Le serveur à utiliser d'abord (`nvidia`) |
| `modele_secours` | Le modèle demandé à l'autre serveur quand le modèle voulu n'y est pas |
| `intervalle_s` | Toutes les combien de secondes les serveurs sont relevés |
| `delai_reponse_s` | Le temps maximum accordé à une réponse |
| `pin_hash` | L'empreinte du code de la page (écrite par `choisir-code.cmd`, jamais le code) |
| `debordement` | Envoyer la 2e demande sur le second PC quand le premier est occupé |
| `secours_sans_reflexion` | Couper la « réflexion » du modèle de secours, pour répondre plus vite |
| `clients_relais` | Les adresses qui ont le droit d'utiliser le relais |
| `priorites`, `priorite_par_defaut` | La priorité de chaque chemin d'API |
| `liens` | Les tuiles de la page (Job Hunter…) |
| `releves_distants` | Qui a le droit d'envoyer son relevé (le second PC) |

## Par serveur (`serveurs.nvidia`, `serveurs.amd`)
| Clé | Rôle |
|---|---|
| `url` | L'adresse de son Ollama |
| `releve` | Comment le relever : `local`, `ssh:<hôte>` ou `aucun` |
| `modele_impose` | Le seul modèle accepté sur ce serveur |
| `pretable`, `pilotable_ici` | Ce serveur peut-il être prêté, et piloté depuis cette machine ? |
| `ollama_exe`, `env_ollama`, `ecoute_ollama` | Comment démarrer son Ollama (dossier des modèles, cache, contexte…) |
| `auto.*` | Le mode jeu : minutes sans jeu avant prêt, seuils de charge et de mémoire, listes `jeux` et `pas_des_jeux` |
| `fusion.*` | La fusion : `llama-server`, le modèle GGUF, l'adresse RPC, le port, les arguments |

## Autres
| Clé | Rôle |
|---|---|
| `alertes` | Le salon Discord, où lire le jeton du bot (`.env` de Hermes), les seuils |
| `fusion` (PC principal) | L'adresse du tunnel, le `ggml-rpc-server`, les délais de panne et de bascule |
| `controleur_distant` | Comment joindre le contrôleur du PC principal en SSH |
| `sauvegardes` | Le dossier, le nombre gardé, et si le mode auto les fait |
