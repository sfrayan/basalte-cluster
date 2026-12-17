"""Lance le serveur d'IA llama.cpp de cette carte, sans fenêtre, et le relance s'il s'arrête.
Réglages : moteur.json à côté de ce fichier. Tâche planifiée : Basalte_IA."""
import json, subprocess, sys, time
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
conf = json.loads((DOSSIER / "moteur.json").read_text(encoding="utf-8"))
(DOSSIER / "journaux").mkdir(exist_ok=True)
while True:
    with open(DOSSIER / "journaux" / "moteur.log", "ab") as log:
        log.write(f"\n=== démarrage {time.strftime('%d/%m %H:%M:%S')}\n".encode())
        p = subprocess.Popen([conf["exe"], "-m", conf["modele"]] + conf["args"], cwd=str(Path(conf["exe"]).parent),
                             stdout=log, stderr=log, stdin=subprocess.DEVNULL, creationflags=0x08000000)
        p.wait()
    time.sleep(5)   # petite pause avant de relancer, pour ne pas boucler si le modèle refuse de charger
