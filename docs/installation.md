# Installer le contrôleur

## Ce qu'il faut
- Python 3.11 ou plus sur chaque PC (rien d'autre à installer : tout est dans la bibliothèque standard).
- Ollama sur chaque PC. Pour la fusion : [llama.cpp](https://github.com/ggml-org/llama.cpp) (CUDA sur la carte NVIDIA, Vulkan sur la carte AMD) et un modèle GGUF.
- Une connexion SSH par clé du second PC vers le PC principal (voir [basalte-outils](https://github.com/sfrayan/basalte-outils)).

## Sur le PC principal (PC-NVIDIA)
1. Copie `controleur/` dans `C:\Users\<toi>\kit-cluster`.
2. Copie `pour-pc-nvidia/cluster.json` en `cluster.json` à côté de `cluster.py`, et mets tes adresses (`clients_relais`, `releves_distants`, `liens`, et l'ID du salon dans `alertes.salon`).
3. Crée une tâche planifiée qui lance `pythonw cluster.py` à l'ouverture de session, et qui le relance s'il s'arrête.
4. Ouvre le port 11500 au réseau local seulement (pare-feu Windows, profil « LocalSubnet »).
5. Branche Hermes et la Salle sur le relais : `pour-pc-nvidia\brancher.ps1` (retour : `brancher.ps1 -Vers direct`), puis relance la passerelle au calme (`relancer-passerelle-au-calme.ps1`).

## Sur le second PC (PC-AMD)
1. Copie `controleur/` dans un dossier à toi.
2. Copie `cluster.exemple.json` en `cluster.json` et règle l'adresse du PC principal, le chemin d'Ollama, le dossier des modèles et la partie `fusion`.
3. Lance `ouvrir-port-amd.ps1` en administrateur : seul le PC principal pourra joindre l'Ollama de ce PC.
4. Choisis le code de la page avec `raccourcis\choisir-code.cmd` : il est tapé ici, seule son empreinte part vers le PC principal.
5. Mets `raccourcis\mode-auto-oui.cmd` dans le dossier Démarrage si tu veux le mode jeu automatique.

## Vérifier
- `raccourcis\etat.cmd` affiche les deux PC.
- `http://ADRESSE-DU-PC-PRINCIPAL:11500/` montre la page.
- Prête le second PC avec `raccourcis\preter-amd.cmd` : sa carte apparaît « prêtée » sur la page.
