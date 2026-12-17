# Dépannage du contrôleur

| Ce que tu vois | La cause | Ce qu'il faut faire |
|---|---|---|
| Plus aucun agent ne répond | Le contrôleur est arrêté | Le chien de garde le relance en une minute ; sinon `schtasks /Run /TN Basalte_Cluster` ou `brancher.ps1 -Vers direct` |
| La page dit « aucun code choisi » | Pas de code | `raccourcis\choisir-code.cmd` sur le second PC |
| Le second PC reste « pas prêté » | Son Ollama ne démarre pas, ou le mode auto voit un jeu | `raccourcis\jeu-detecte.cmd` dit ce qu'il voit ; ajoute le programme à `pas_des_jeux` |
| La fusion ne démarre pas | Modèle introuvable, port 50052 fermé, ou `ggml-rpc-server` arrêté | Lire `journaux\llama-server.log` et `rpc-server.log` ; le second PC prête alors son Ollama seul |
| Hermes ne lance plus de carte après une fusion | `ggml-rpc-server` resté en mémoire | L'arrêter, puis relancer la passerelle de Hermes au calme |
| Le second PC s'éteint net sous charge | Alimentation ou carte à la limite | `fusion-non.cmd`, `mode-auto-non.cmd`, baisser la limite de puissance de la carte, puis essai surveillé de 15 min |
| Les agents attendent plusieurs minutes | Une seule carte, une demande à la fois | Prêter le second PC ; regarder « Attente moyenne » sur la page |
