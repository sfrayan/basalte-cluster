"""Basalte Cluster, prototype v0.

Un seul programme, sans dépendance (Python 3.10+, bibliothèque standard) :
  - il surveille les serveurs Ollama de PC-NVIDIA et de PC-AMD
    (en ligne, modèles chargés, mémoire vive, mémoire de la carte) ;
  - il sert de relais devant Ollama : les programmes lui parlent comme à Ollama,
    il choisit le serveur, et passe seul à l'autre si l'un ne répond pas ;
  - il sert une page de contrôle (état + bascule « PC-AMD prêté / pas prêté »).

Commandes :
  python cluster.py                 démarre le contrôleur (page + relais)
  python cluster.py etat            affiche l'état une fois et quitte
  python cluster.py preter          prête PC-AMD à l'IA (démarre son Ollama)
  python cluster.py reprendre       reprend PC-AMD (arrête son Ollama)
  python cluster.py pin             choisit le code des actions depuis le réseau
  python cluster.py jeu             dit si un jeu tourne sur ce PC
  python cluster.py auto            mode automatique (PC-AMD) : reprend la carte quand on joue,
                                    la reprête après 10 min sans jeu ; options --une-fois, --a-blanc
  python cluster.py auto oui|non    active ou met en pause le mode automatique

Réglages : cluster.json, à côté de ce fichier.
"""

from __future__ import annotations

import base64
import collections
import ctypes
import getpass
import hashlib
import hmac
import http.client
import http.server
import ipaddress
import json
import zlib
import os
import secrets
import socketserver
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent
FICHIER_REGLAGES = Path(os.environ.get("CLUSTER_REGLAGES") or DOSSIER / "cluster.json")
FICHIER_ETAT = Path(os.environ.get("CLUSTER_ETAT") or DOSSIER / "etat.json")
DOSSIER_JOURNAUX = DOSSIER / "journaux"

# Ces routes modifient les modèles installés : jamais à travers le relais.
ROUTES_INTERDITES = {"/api/pull", "/api/push", "/api/delete", "/api/create", "/api/copy", "/api/blobs"}
# Ces routes portent un « model » dans leur corps : le relais choisit le serveur d'après lui.
ROUTES_AVEC_MODELE = {
    "/api/generate", "/api/chat", "/api/embed", "/api/embeddings", "/api/show",
    "/v1/chat/completions", "/v1/completions", "/v1/embeddings",
}
ENTETES_A_NE_PAS_TRANSMETTRE = {
    "connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
    "trailers", "transfer-encoding", "upgrade", "content-length", "host",
}
CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_PROCESS_GROUP = 0x00000200


# ---------------------------------------------------------------- réglages

def lire_json(chemin: Path, defaut):
    try:
        return json.loads(chemin.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return defaut


def ecrire_json(chemin: Path, donnees) -> None:
    tmp = chemin.with_suffix(".tmp")
    tmp.write_text(json.dumps(donnees, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, chemin)


def reglages() -> dict:
    r = lire_json(FICHIER_REGLAGES, None)
    if r is None:
        sys.exit("cluster.json introuvable : copie cluster.exemple.json en cluster.json puis relance.")
    return r


_verrou_etat = threading.Lock()


def lire_etat() -> dict:
    return lire_json(FICHIER_ETAT, {"mode": "pas_prete", "depuis": None, "par": None, "pid_ollama_amd": None})


def changer_etat(**champs) -> dict:
    with _verrou_etat:
        e = lire_etat()
        e.update(champs)
        ecrire_json(FICHIER_ETAT, e)
        return e


# ---------------------------------------------------------------- appels à Ollama

def decouper_url(url: str):
    u = urllib.parse.urlsplit(url)
    return u.hostname, u.port or 80


def appel_json(url: str, chemin: str, delai: float = 2.0):
    hote, port = decouper_url(url)
    c = http.client.HTTPConnection(hote, port, timeout=delai)
    try:
        c.request("GET", chemin)
        r = c.getresponse()
        corps = r.read()
        if r.status != 200:
            raise OSError(f"HTTP {r.status}")
        return json.loads(corps or b"null")
    finally:
        c.close()


# ---------------------------------------------------------------- relevés des machines

PS_RAM = ("$o=Get-CimInstance Win32_OperatingSystem;"
          "$r=@{ram_libre_mo=[int]($o.FreePhysicalMemory/1024);ram_totale_mo=[int]($o.TotalVisibleMemorySize/1024)};")
PS_GPU = {
    "nvidia": ("$g=(nvidia-smi --query-gpu=memory.used,memory.total,temperature.gpu,utilization.gpu "
               "--format=csv,noheader,nounits) -split ',';"
               "$r.vram_utilisee_mo=[int]$g[0];$r.vram_totale_mo=[int]$g[1];"
               "$r.temp_gpu=[double]$g[2];$r.charge_gpu=[int]$g[3];"),
    # Compteurs de Windows : marchent pour toutes les cartes, sans logiciel du fabricant.
    "amd": ("$u=(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUAdapterMemory|"
            "Measure-Object DedicatedUsage -Maximum).Maximum;$r.vram_utilisee_mo=[int]($u/1MB);"
            "$e=(Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine|"
            "Where-Object Name -like '*engtype_3D*'|Measure-Object UtilizationPercentage -Sum).Sum;"
            "$r.charge_gpu=[math]::Min(100,[int]$e);"),
}


PS_AGENTS = ("$p=Get-CimInstance Win32_Process -Filter \"Name='python.exe' or Name='pythonw.exe'\";"
             "$r.hermes=@($p|Where-Object {$_.CommandLine -match 'gateway run'}).Count;"
             "$r.salle=@($p|Where-Object {$_.CommandLine -match 'salle\\.py'}).Count;")


def script_releve(gpu: str, agents: bool = False) -> str:
    return PS_RAM + PS_GPU.get(gpu, "") + (PS_AGENTS if agents else "") + "$r|ConvertTo-Json -Compress"


def commande_powershell(script: str) -> list[str]:
    code = base64.b64encode(script.encode("utf-16-le")).decode()
    return ["powershell", "-NoProfile", "-NonInteractive", "-EncodedCommand", code]


def relever_machine(serveur: dict) -> dict:
    """Mémoire vive et carte graphique, sur place ou par SSH. Lecture seule."""
    releve = serveur.get("releve", "aucun")
    if releve == "aucun":
        return {}
    cmd = commande_powershell(script_releve(serveur.get("gpu", ""), serveur.get("agents", False)))
    if releve.startswith("ssh:"):
        alias = releve[4:]
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", alias] + cmd
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=25, creationflags=CREATE_NO_WINDOW)
    lignes = [l for l in r.stdout.splitlines() if l.strip().startswith("{")]
    if not lignes:
        raise OSError((r.stderr or "pas de réponse").strip().splitlines()[-1][:200])
    d = json.loads(lignes[-1])
    if "vram_totale_mo" not in d and serveur.get("vram_totale_mo"):
        d["vram_totale_mo"] = serveur["vram_totale_mo"]
    return d


# ---------------------------------------------------------------- file d'attente à priorités

class FileAttente:
    """Une place par serveur (Ollama y traite une demande à la fois). Les demandes attendent ici,
    et la meilleure priorité passe en premier (0 = la voix ; à égalité, la plus ancienne)."""

    def __init__(self, conf: dict):
        self.places = {c: s.get("places", 1) for c, s in conf["serveurs"].items()}
        self.reserve_voix = {}
        for c, m in conf.get("moteurs", {}).items():
            self.places[c] = m.get("places", 1)
            self.reserve_voix[c] = m.get("reserve_voix", 0)
        self.occupe = collections.Counter()
        self.attente: dict[tuple[int, int], list[str]] = {}
        self.cond = threading.Condition()
        self.numero = 0

    def obtenir(self, priorite: int, candidats: list[str], delai: float) -> str | None:
        with self.cond:
            self.numero += 1
            ticket = (priorite, self.numero)
            self.attente[ticket] = candidats
            fin = time.time() + delai
            try:
                while True:
                    for c in candidats:
                        devant = any(t < ticket and c in cs for t, cs in self.attente.items())
                        limite = self.places.get(c, 1) - (self.reserve_voix.get(c, 0) if priorite > 0 else 0)
                        if self.occupe[c] < max(1, limite) and not devant:
                            self.occupe[c] += 1
                            return c
                    reste = fin - time.time()
                    if reste <= 0:
                        return None
                    self.cond.wait(min(reste, 5))
            finally:
                del self.attente[ticket]
                self.cond.notify_all()

    def liberer(self, c: str) -> None:
        with self.cond:
            self.occupe[c] -= 1
            self.cond.notify_all()

    def en_attente(self) -> list[int]:
        with self.cond:
            return sorted(p for p, _ in self.attente)


# ---------------------------------------------------------------- surveillance

class Surveillance:
    """Interroge chaque serveur en arrière-plan et garde le dernier état connu."""

    def __init__(self, conf: dict):
        self.conf = conf
        self.verrou = threading.Lock()
        self.etats = {cle: {"en_ligne": False, "erreur": "pas encore interrogé"} for cle in conf["serveurs"]}
        self.machines = {cle: {} for cle in conf["serveurs"]}
        self.journal = collections.deque(maxlen=40)
        self.file = FileAttente(conf)
        # Autres applis du réseau affichées sur la page (Job Hunter…) : allumée ou éteinte, rien de plus.
        self.liens = [{"nom": l["nom"], "url": l["url"], "allume": None} for l in conf.get("liens", [])]
        self.auto = {}             # état du mode automatique envoyé par chaque PC prêtable
        self.alertes = {}          # alertes en cours : clé -> {"message", "depuis", "envoyee"}
        self.stats = self._charger_stats()
        self.demarre_a = time.time()
        self.fusion = {"en_ligne": None, "vu_a": None, "panne_depuis": None}
        self.moteurs = {c: {"en_ligne": None, "erreur": None, "en_cours": 0, "servies": 0, "vu_a": None}
                        for c in conf.get("moteurs", {})}

    def moteur_debut(self, c) -> None:
        with self.verrou:
            if c in self.moteurs:
                self.moteurs[c]["en_cours"] += 1

    def moteur_fin(self, c) -> None:
        with self.verrou:
            if c in self.moteurs:
                self.moteurs[c]["en_cours"] = max(0, self.moteurs[c]["en_cours"] - 1)
                self.moteurs[c]["servies"] += 1

    def marquer_moteur(self, c, ok: bool, erreur: str = "") -> None:
        with self.verrou:
            if c in self.moteurs:
                self.moteurs[c].update(en_ligne=ok, erreur=None if ok else erreur, vu_a=time.time())

    def moteur_ok(self, c) -> bool:
        with self.verrou:
            return self.moteurs.get(c, {}).get("en_ligne") is not False

    def _boucle_moteurs(self) -> None:
        while True:
            for c, m in self.conf["moteurs"].items():
                try:
                    r = appel_json(m["url"], "/health", 4)
                    self.marquer_moteur(c, r.get("status") == "ok", str(r.get("status")))
                except Exception as err:
                    self.marquer_moteur(c, False, str(err) or type(err).__name__)
            time.sleep(10)

    def fusion_vue(self, ok: bool) -> None:
        with self.verrou:
            self.fusion["en_ligne"] = ok
            self.fusion["vu_a"] = time.time()
            if ok:
                self.fusion["panne_depuis"] = None
            elif not self.fusion["panne_depuis"]:
                self.fusion["panne_depuis"] = time.time()

    def _boucle_fusion(self) -> None:
        """Si la fusion est active mais que le gros modèle ne répond plus (PC-AMD éteint, tunnel coupé…),
        on l'arrête ici au bout de 90 s : la carte de PC-NVIDIA est libérée et qwen4 reprend tout."""
        fz = self.conf["fusion"]
        while True:
            if lire_etat().get("fusion") == "active":
                try:
                    ok = (processus_vivant(lire_etat().get("fusion_pid_rpc"))
                          and appel_json(fz["url"], "/health", 5).get("status") == "ok")
                except Exception:
                    ok = False
                self.fusion_vue(ok)
                if not ok and time.time() - (self.fusion["panne_depuis"] or time.time()) > fz.get("panne_max_s", 90):
                    msg = fusion_fin(self.conf, "gros modele injoignable")
                    self.noter(evenement="Fusion en panne : " + msg)
                    if self.conf.get("alertes"):
                        self._envoyer("La fusion des deux cartes ne répondait plus : arrêtée, qwen4 de PC-NVIDIA reprend tout.")
            time.sleep(5)

    def demarrer(self) -> None:
        if self.conf.get("moteurs"):
            threading.Thread(target=self._boucle_moteurs, daemon=True).start()
        if self.conf.get("fusion"):
            threading.Thread(target=self._boucle_fusion, daemon=True).start()
        if self.conf.get("alertes"):
            threading.Thread(target=self._boucle_alertes, daemon=True).start()
        if self.liens:
            threading.Thread(target=self._boucle_liens, daemon=True).start()
        for cle in self.conf["serveurs"]:
            threading.Thread(target=self._boucle_ollama, args=(cle,), daemon=True).start()
            threading.Thread(target=self._boucle_machine, args=(cle,), daemon=True).start()

    def interroger(self, cle: str) -> dict:
        s = self.conf["serveurs"][cle]
        debut = time.perf_counter()
        try:
            version = appel_json(s["url"], "/api/version")["version"]
            latence = round((time.perf_counter() - debut) * 1000, 1)
            charges = appel_json(s["url"], "/api/ps").get("models", [])
            installes = appel_json(s["url"], "/api/tags", 5).get("models", [])
            e = {
                "en_ligne": True, "version": version, "latence_ms": latence,
                "charges": [{"nom": m["name"], "taille_mo": m["size"] // 2**20,
                             "vram_mo": m.get("size_vram", 0) // 2**20,
                             "contexte": m.get("context_length"), "expire": m.get("expires_at")}
                            for m in charges],
                "installes": sorted(m["name"] for m in installes),
            }
        except Exception as err:  # serveur éteint, arrêté, ou réseau coupé
            e = {"en_ligne": False, "erreur": "ne répond pas" if isinstance(err, (TimeoutError, ConnectionError)) else (str(err) or type(err).__name__)}
        e["vu_a"] = time.time()
        with self.verrou:
            self.etats[cle] = e
        return e

    def marquer_hors_ligne(self, cle: str, raison: str) -> None:
        with self.verrou:
            self.etats[cle] = {"en_ligne": False, "erreur": raison, "vu_a": time.time()}

    def _boucle_ollama(self, cle: str) -> None:
        while True:
            self.interroger(cle)
            time.sleep(self.conf.get("intervalle_s", 5))

    def _boucle_machine(self, cle: str) -> None:
        s = self.conf["serveurs"][cle]
        pause = s.get("intervalle_releve_s") or (20 if s.get("releve", "").startswith("ssh:") else 10)
        while s.get("releve", "aucun") != "aucun":
            try:
                d = relever_machine(s)
            except Exception as err:
                d = {"erreur": str(err)}
            d["vu_a"] = time.time()
            with self.verrou:
                self.machines[cle] = d
            time.sleep(pause)

    def _boucle_liens(self) -> None:
        while True:
            for i, l in enumerate(self.conf.get("liens", [])):
                hote, port = decouper_url(l["url"])
                c = http.client.HTTPConnection(hote, port, timeout=3)
                try:
                    c.request("GET", l.get("test", "/"))
                    allume = c.getresponse().status == 200
                except Exception:
                    allume = False
                finally:
                    c.close()
                with self.verrou:
                    self.liens[i].update(allume=allume, vu_a=time.time())
            time.sleep(30)

    def noter(self, **ligne) -> None:
        ligne["heure"] = time.strftime("%H:%M:%S")
        with self.verrou:
            self.journal.appendleft(ligne)
            if ligne.get("route"):
                self._compter(ligne)
        if ligne.get("route") or ligne.get("evenement"):
            # Historique gardé sur disque, un fichier par mois.
            try:
                DOSSIER_JOURNAUX.mkdir(exist_ok=True)
                with open(DOSSIER_JOURNAUX / time.strftime("demandes-%Y-%m.jsonl"), "a", encoding="utf-8") as f:
                    f.write(json.dumps(dict(ligne, jour=time.strftime("%Y-%m-%d")), ensure_ascii=False) + "\n")
            except OSError:
                pass

    # -- historique du jour
    def _charger_stats(self) -> dict:
        stats = {"jour": time.strftime("%Y-%m-%d"), "serveurs": {}}
        try:
            with open(DOSSIER_JOURNAUX / time.strftime("demandes-%Y-%m.jsonl"), encoding="utf-8") as f:
                for l in f:
                    try:
                        d = json.loads(l)
                    except ValueError:
                        continue
                    if d.get("jour") == stats["jour"] and d.get("route"):
                        self._compter(d, stats)
        except OSError:
            pass
        return stats

    def _compter(self, ligne: dict, stats: dict | None = None) -> None:
        stats = stats if stats is not None else self.stats
        if stats["jour"] != time.strftime("%Y-%m-%d"):
            stats.update(jour=time.strftime("%Y-%m-%d"), serveurs={})
        if ligne.get("duree_s") is None:
            return
        n = stats["serveurs"].setdefault(ligne.get("serveur", "?"), {"demandes": 0, "attente_tot": 0.0, "attente_max": 0.0,
                                                                     "duree_tot": 0.0, "voix": 0, "debordements": 0})
        att = float(ligne.get("attente_s") or 0)
        n["demandes"] += 1
        n["attente_tot"] += att
        n["attente_max"] = max(n["attente_max"], att)
        n["duree_tot"] += float(ligne.get("duree_s") or 0)
        n["voix"] += ligne.get("priorite") == 0
        n["debordements"] += "débordement" in str(ligne.get("resultat", ""))

    # -- relevé envoyé par un autre PC (PC-AMD : le contrôleur ne peut pas le lire d'ici)
    def recevoir_releve(self, cle: str, donnees: dict) -> None:
        machine = donnees.get("machine") or {}
        machine["vu_a"] = time.time()
        with self.verrou:
            self.machines[cle] = machine
            self.auto[cle] = dict(donnees.get("auto") or {}, vu_a=time.time())

    # -- alertes Discord
    def _boucle_alertes(self) -> None:
        a = self.conf["alertes"]
        time.sleep(a.get("attente_au_demarrage_s", 120))   # laisser le temps aux premiers relevés
        while True:
            try:
                self._verifier_alertes(a)
            except Exception as err:
                print("alertes :", err, flush=True)
            time.sleep(30)

    def _verifier_alertes(self, a: dict) -> None:
        maintenant = time.time()
        mode = lire_etat().get("mode")
        fusion = lire_etat().get("fusion")
        actives = {}
        with self.verrou:
            for cle, s in self.conf["serveurs"].items():
                e, m = self.etats[cle], self.machines[cle]
                # Pendant la fusion, l'Ollama de PC-AMD est arrêté exprès : sa carte sert au gros modèle.
                if (not s.get("pretable") or (mode == "prete" and not fusion)) and not e.get("en_ligne"):
                    actives[f"hors_ligne_{cle}"] = (f"{s['nom']} : l'IA ne répond plus ({e.get('erreur', '?')}).", 120)
                if m.get("temp_gpu") is not None and m["temp_gpu"] >= a.get("temp_max", 85):
                    actives[f"chaud_{cle}"] = (f"{s['nom']} : carte graphique à {round(m['temp_gpu'])} °C.", 60)
                if m.get("ram_libre_mo") is not None and m["ram_libre_mo"] < a.get("ram_min_mo", 300):
                    actives[f"ram_{cle}"] = (f"{s['nom']} : presque plus de mémoire vive ({m['ram_libre_mo']} Mo libres).", 300)
                if s.get("agents") and m.get("hermes") == 0:
                    actives[f"hermes_{cle}"] = (f"{s['nom']} : les agents Hermes sont arrêtés (passerelle absente).", 180)
                if s.get("agents") and m.get("salle") == 0:
                    actives[f"salle_{cle}"] = (f"{s['nom']} : la Salle (réunions vocales) est arrêtée.", 180)
                sauv = self.auto.get(cle, {}).get("sauvegarde")
                if cle in self.auto and (not sauv or maintenant - sauv > 3 * 86400) and maintenant - self.demarre_a > 3 * 86400:
                    actives[f"sauvegarde_{cle}"] = ("Pas de sauvegarde réussie depuis 3 jours : "
                                                    + str(self.auto[cle].get("sauvegarde_bilan") or "?"), 0)
                if s.get("pretable") and cle in self.auto and maintenant - self.auto[cle].get("vu_a", 0) > 600:
                    actives[f"auto_{cle}"] = (f"{s['nom']} : plus de nouvelles du mode automatique depuis 10 min (PC éteint ?).", 0)
            for c in list(self.alertes):
                if c not in actives:
                    al = self.alertes.pop(c)
                    if al["envoyee"]:
                        self._envoyer(f"✅ Rétabli : {al['message']}")
            for c, (msg, delai) in actives.items():
                al = self.alertes.setdefault(c, {"message": msg, "depuis": maintenant, "envoyee": False})
                al["message"] = msg
                if not al["envoyee"] and maintenant - al["depuis"] >= delai:
                    al["envoyee"] = True
                    self._envoyer(f"⚠️ {msg}")

    def _envoyer(self, texte: str) -> None:
        """Message dans le salon Discord des alertes ; ne lève jamais d'erreur."""
        self.journal.appendleft({"heure": time.strftime("%H:%M:%S"), "evenement": "Alerte : " + texte})
        threading.Thread(target=envoyer_discord, args=(self.conf, texte), daemon=True).start()

    def instantane(self) -> dict:
        etat = lire_etat()
        with self.verrou:
            return {
                "mode": etat["mode"], "mode_depuis": etat.get("depuis"), "mode_par": etat.get("par"),
                "serveurs": {
                    cle: {"nom": s["nom"], "role": s.get("role", ""), "pretable": s.get("pretable", False),
                          "releve": s.get("releve", "aucun"), "agents": s.get("agents", False),
                          **self.etats[cle], "machine": self.machines[cle], "requetes_en_cours": self.file.occupe[cle]}
                    for cle, s in self.conf["serveurs"].items()
                },
                "journal": list(self.journal),
                "liens": [dict(l) for l in self.liens],
                "moteurs": {c: dict(v, nom=self.conf["moteurs"][c].get("nom"), modele=self.conf["moteurs"][c].get("modele"),
                                    places=self.conf["moteurs"][c].get("places", 1), pretable=self.conf["moteurs"][c].get("pretable", False))
                            for c, v in self.moteurs.items()},
                "ruche": self.conf.get("modeles_ruche", {}),
                "fusion": dict(self.fusion, etat=etat.get("fusion"), depuis=etat.get("fusion_depuis"),
                               nom=self.conf.get("fusion", {}).get("nom"), en_cours=self.file.occupe["fusion"])
                          if self.conf.get("fusion") else None,
                "auto": {c: dict(v) for c, v in self.auto.items()},
                "alertes": [dict(v, cle=c) for c, v in self.alertes.items() if v["envoyee"]],
                "aujourdhui": json.loads(json.dumps(self.stats)),
                "en_attente": self.file.en_attente(),
                "heure": time.time(),
            }


def envoyer_discord(conf: dict, texte: str) -> bool:
    """Poste un message avec le bot de Hermes (son jeton est lu dans le .env de Hermes, jamais recopié)."""
    a = conf.get("alertes") or {}
    try:
        jeton = None
        for l in open(os.path.expandvars(a["fichier_jeton"]), encoding="utf-8", errors="replace"):
            if l.startswith(a.get("cle_jeton", "DISCORD_BOT_TOKEN") + "="):
                jeton = l.split("=", 1)[1].strip().strip('"')
        if not jeton:
            raise ValueError("jeton introuvable")
        req = urllib.request.Request(
            f"https://discord.com/api/v10/channels/{a['salon']}/messages",
            data=json.dumps({"content": "**Cluster** · " + texte[:1800], "allowed_mentions": {"parse": []}}).encode(),
            headers={"Authorization": "Bot " + jeton, "Content-Type": "application/json",
                     "User-Agent": "BasalteCluster (local, 0)"}, method="POST")
        with urllib.request.urlopen(req, timeout=15) as r:
            return r.status < 300
    except Exception as err:
        print("Discord :", type(err).__name__, str(err)[:200], flush=True)
        return False


# ---------------------------------------------------------------- choix du serveur

def choisir(conf: dict, surv: Surveillance, modele: str | None,
            generation: bool = False) -> list[tuple[str, str | None, str]]:
    """Liste ordonnée de (serveur, modèle à demander, raison). Le relais essaie dans l'ordre.

    Règles du prototype :
      1. Si PC-AMD est prêté, une demande pour un modèle installé sur PC-AMD y va.
      2. Sinon tout va au serveur principal (PC-NVIDIA).
      3. Si le serveur choisi ne répond pas, on passe à l'autre ; si le modèle n'y est pas,
         on y demande le modèle de secours.
      4. Débordement (fait par la file d'attente) : si PC-AMD est prêté et libre alors que
         PC-NVIDIA traite déjà une demande, la suivante part sur PC-AMD (en modèle de secours).
      5. Un serveur qui a un « modele_impose » (PC-NVIDIA : qwen4) ne reçoit que lui pour
         écrire : sinon Ollama déchargerait qwen4 (24 Go) pour charger l'autre, et Hermes
         attendrait le rechargement.
    Un serveur « prêtable » n'est jamais utilisé quand il n'est pas prêté.
    """
    mode = lire_etat()["mode"]
    utilisables = [c for c, s in conf["serveurs"].items() if not s.get("pretable") or mode == "prete"]
    principal = conf["serveur_principal"]
    with surv.verrou:
        etats = {c: dict(surv.etats[c]) for c in utilisables}

    def installe(c, m):
        return m and any(m == x or m + ":latest" == x for x in etats[c].get("installes", []))

    ordre = sorted(utilisables, key=lambda c: c != principal)
    if modele:
        pretes = [c for c in utilisables if conf["serveurs"][c].get("pretable")
                  and etats[c].get("en_ligne") and installe(c, modele)]
        if pretes:
            ordre = pretes + [c for c in ordre if c not in pretes]
    # Les serveurs vus hors ligne passent en dernier (on les retente quand même : ils ont pu revenir).
    ordre.sort(key=lambda c: not etats[c].get("en_ligne"))

    plan = []
    for rang, c in enumerate(ordre):
        raison = "choix normal" if rang == 0 else "secours"
        m = modele
        if modele and etats[c].get("en_ligne") and not installe(c, modele):
            secours = conf.get("modele_secours")
            if secours and installe(c, secours):
                m, raison = secours, f"{raison}, modèle de secours"
        impose = conf["serveurs"][c].get("modele_impose")
        if generation and impose and m and m != impose and m + ":latest" != impose:
            m, raison = impose, f"{raison}, remplacé par {impose} pour ne pas le décharger"
        plan.append((c, m, raison))
    return plan


# ---------------------------------------------------------------- PC-AMD : prêter / reprendre

def priorite_de(conf: dict, chemin: str, entetes) -> int:
    """0 = la plus urgente. En-tête X-Priorite si le programme le donne, sinon selon la route
    (la Salle parle par /api/chat : c'est la voix)."""
    try:
        return max(0, min(9, int(entetes.get("X-Priorite"))))
    except (TypeError, ValueError):
        return conf.get("priorites", {}).get(chemin, conf.get("priorite_par_defaut", 5))


def ollama_local(conf: dict) -> dict | None:
    """Le serveur prêtable de cette machine, s'il est pilotable d'ici."""
    for cle, s in conf["serveurs"].items():
        if s.get("pretable") and s.get("pilotable_ici"):
            return {"cle": cle, **s}
    return None


def preter(conf: dict, par: str) -> str:
    s = ollama_local(conf)
    msg = "PC-AMD prêté à l'IA."
    if not s:
        # Le contrôleur ne peut pas démarrer l'IA de PC-AMD d'ici : elle doit déjà tourner.
        for p in conf["serveurs"].values():
            if p.get("pretable"):
                try:
                    appel_json(p["url"], "/api/version")
                except Exception:
                    raise ValueError("L'IA de PC-AMD est arrêtée : lance preter-amd.cmd sur PC-AMD.")
    elif s.get("moteur", {}).get("actif") and not lire_etat().get("moteur_coupe"):
        # Mode travail : la carte de PC-AMD sert ses propres agents (llama.cpp, plusieurs réponses à la fois),
        # en même temps que celle de PC-NVIDIA. Le relais de PC-NVIDIA l'atteint par un tunnel SSH.
        pid = lire_etat().get("pid_ollama_amd")
        if pid:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=CREATE_NO_WINDOW)
            changer_etat(pid_ollama_amd=None)
        try:
            msg += " " + demarrer_moteur_amd(conf, s)
            changer_etat(mode="prete", depuis=time.time(), par=par)
            return msg + prevenir_controleur(conf, "prete", par)
        except Exception as err:
            msg += f" Serveur llama.cpp impossible ({err}) : on prête Ollama seul."
            return preter_ollama(conf, s, msg, par)
    elif fusion_voulue(s):
        # Mode fusion : la carte de PC-AMD sert au gros modèle, pas à Ollama.
        pid = lire_etat().get("pid_ollama_amd")
        if pid:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, creationflags=CREATE_NO_WINDOW)
            changer_etat(pid_ollama_amd=None)
        try:
            msg += " " + demarrer_fusion(conf, s)
            changer_etat(mode="prete", depuis=time.time(), par=par)
            return msg + prevenir_controleur(conf, "prete", par)
        except Exception as err:
            msg += f" Fusion impossible ({err}) : on prête Ollama seul."
            return preter_ollama(conf, s, msg, par)
    else:
        return preter_ollama(conf, s, msg, par)
    changer_etat(mode="prete", depuis=time.time(), par=par)
    return msg + prevenir_controleur(conf, "prete", par)


def preter_ollama(conf: dict, s: dict, msg: str, par: str) -> str:
    if True:
        try:
            appel_json(s["url"], "/api/version")
            msg += " Son Ollama tournait déjà."
        except Exception:
            exe = os.path.expandvars(s["ollama_exe"])
            env = dict(os.environ, **{k: str(v) for k, v in s.get("env_ollama", {}).items()})
            hote, port = decouper_url(s["url"])
            env["OLLAMA_HOST"] = s.get("ecoute_ollama") or f"{hote}:{port}"
            DOSSIER_JOURNAUX.mkdir(exist_ok=True)
            log = open(DOSSIER_JOURNAUX / "ollama-amd.log", "ab")
            p = subprocess.Popen([exe, "serve"], env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL,
                                 creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP)
            changer_etat(pid_ollama_amd=p.pid)
            for _ in range(30):
                time.sleep(0.5)
                try:
                    appel_json(s["url"], "/api/version")
                    break
                except Exception:
                    pass
            else:
                return "Ollama de PC-AMD lancé, mais il ne répond pas encore : voir journaux\\ollama-amd.log."
            msg += " Son Ollama est démarré."
    changer_etat(mode="prete", depuis=time.time(), par=par)
    return msg + prevenir_controleur(conf, "prete", par)


def prevenir_controleur(conf: dict, mode: str, par: str = "") -> str:
    """Quand le contrôleur tourne sur une autre machine (PC-NVIDIA), lui dire le mode par SSH."""
    d = conf.get("controleur_distant")
    if not d:
        return ""
    # Ce texte s'affiche sur la page (« raccourci sur … ») : sans accent ni guillemet, il passe tel quel par SSH.
    qui = "PC-AMD" + (", " + par if par.startswith("auto") else "")
    qui = "".join(ch for ch in qui if ch.isascii() and ch not in '"\'`$')
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", d["ssh"],
           f'& "{d["python"]}" "{d["script"]}" mode {mode} "{qui}"']
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, creationflags=CREATE_NO_WINDOW)
        if r.returncode == 0:
            return " Le contrôleur de PC-NVIDIA est prévenu."
        return " ATTENTION : le contrôleur de PC-NVIDIA n'a pas pu être prévenu."
    except Exception:
        return " ATTENTION : le contrôleur de PC-NVIDIA n'a pas pu être prévenu."


def reprendre(conf: dict, par: str) -> str:
    s = ollama_local(conf)
    if s and (lire_etat().get("fusion_pid_llama") or lire_etat().get("fusion_pid_tunnel")):
        if s.get("moteur", {}).get("actif"):
            changer_etat(mode="pas_prete", depuis=time.time(), par=par)
            prevenir_controleur(conf, "pas_prete", par)   # le relais arrête d'envoyer avant qu'on coupe
            e = lire_etat()
            for cle in ("fusion_pid_llama", "fusion_pid_tunnel"):
                if e.get(cle):
                    subprocess.run(["taskkill", "/PID", str(e[cle]), "/T", "/F"], capture_output=True, creationflags=CREATE_NO_WINDOW)
            changer_etat(fusion_pid_llama=None, fusion_pid_tunnel=None)
        else:
            arreter_fusion(conf, s, par)
    changer_etat(mode="pas_prete", depuis=time.time(), par=par)
    # Le contrôleur distant arrête d'envoyer des demandes avant qu'on coupe Ollama.
    msg = "PC-AMD repris : plus aucune demande ne lui est envoyée." + prevenir_controleur(conf, "pas_prete", par)
    pid = lire_etat().get("pid_ollama_amd")
    if ollama_local(conf) and pid:
        # On n'arrête que l'Ollama que ce programme a lancé, jamais un autre.
        r = subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True,
                           creationflags=CREATE_NO_WINDOW)
        changer_etat(pid_ollama_amd=None)
        if r.returncode == 0:
            msg += " Son Ollama est arrêté, la carte est libre."
    return msg


# ---------------------------------------------------------------- fusion des deux cartes (llama.cpp RPC)
#
# PC-AMD fait tourner llama-server (le gros qwen4 55B) en se servant aussi de la carte de PC-NVIDIA
# par le réseau (ggml-rpc-server sur PC-NVIDIA). PC-NVIDIA atteint ce llama-server par un tunnel SSH
# ouvert depuis PC-AMD (127.0.0.1:18080 sur PC-NVIDIA). Pendant la fusion, qwen4 n'est plus chargé
# sur PC-NVIDIA : le relais envoie TOUTES les demandes d'IA au gros modèle, et jamais à Ollama.
# États (etat.json de PC-NVIDIA, clé « fusion ») : None, "demarrage", "active", "arret".

def processus_vivant(pid) -> bool:
    if not pid:
        return False
    r = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/NH"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW)
    # Après un redémarrage, le même numéro peut appartenir à un autre programme : on vérifie aussi le nom.
    sortie = r.stdout.lower()
    return str(int(pid)) in sortie and any(n in sortie for n in ("llama-server", "ggml-rpc-server", "ssh.exe"))


def lancer_detache(args: list[str], dossier: str, log: Path | None = None) -> int:
    """Lance un programme qui survit à la session SSH qui l'a lancé."""
    if log:
        log.parent.mkdir(exist_ok=True)
        f = open(log, "ab")
    else:
        f = subprocess.DEVNULL
    # 0x8 = DETACHED_PROCESS, 0x01000000 = CREATE_BREAKAWAY_FROM_JOB (refusé dans certains cas : on s'en passe)
    for extra in (0x00000008 | 0x01000000, 0x00000008):
        try:
            return subprocess.Popen(args, cwd=dossier, stdout=f, stderr=f, stdin=subprocess.DEVNULL,
                                    creationflags=CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP | extra).pid
        except PermissionError:
            continue
    raise PermissionError("impossible de lancer " + args[0])


def fusion_debut(conf: dict) -> str:
    """Sur PC-NVIDIA : retient les nouvelles demandes, attend la fin de celles en cours, décharge qwen4
    et lance ggml-rpc-server. Le relais attend l'état « active » pour envoyer au gros modèle.
    En cas d'échec, l'état est toujours remis à zéro : sinon le relais retiendrait les demandes."""
    changer_etat(fusion="demarrage", fusion_depuis=time.time())
    try:
        return _fusion_debut(conf)
    except BaseException:
        subprocess.run(["taskkill", "/IM", "ggml-rpc-server.exe", "/F"], capture_output=True, creationflags=CREATE_NO_WINDOW)
        changer_etat(fusion=None, fusion_pid_rpc=None, fusion_fin_raison="echec du demarrage")
        raise


def _fusion_debut(conf: dict) -> str:
    fz = conf["fusion"]
    page = f"http://127.0.0.1:{conf['ecoute']['port']}"
    for _ in range(600):   # les demandes en cours finissent sur qwen4 (10 min au plus)
        try:
            e = appel_json(page, "/cluster/etat", 5)
            if sum(v.get("requetes_en_cours", 0) for v in e["serveurs"].values()) == 0:
                break
        except Exception:
            break
        time.sleep(1)
    principal = conf["serveurs"][conf["serveur_principal"]]
    hote, port = decouper_url(principal["url"])
    for m in appel_json(principal["url"], "/api/ps", 30).get("models", []):
        c = http.client.HTTPConnection(hote, port, timeout=60)
        try:
            c.request("POST", "/api/generate", json.dumps({"model": m["name"], "keep_alive": 0}),
                      {"Content-Type": "application/json"})
            c.getresponse().read()
        finally:
            c.close()
    for _ in range(60):
        if not appel_json(principal["url"], "/api/ps", 30).get("models"):
            break
        time.sleep(1)
    else:
        changer_etat(fusion=None)
        raise RuntimeError("qwen4 ne se décharge pas de PC-NVIDIA : fusion annulée")
    subprocess.run(["taskkill", "/IM", "ggml-rpc-server.exe", "/F"], capture_output=True, creationflags=CREATE_NO_WINDOW)
    exe = os.path.expandvars(fz["rpc_exe"])
    pid = lancer_detache([exe] + fz.get("rpc_args", ["-H", "0.0.0.0", "-p", "50052", "-c"]),
                         str(Path(exe).parent), DOSSIER_JOURNAUX / "rpc-server.log")
    changer_etat(fusion_pid_rpc=pid)
    time.sleep(3)
    if not processus_vivant(pid):
        changer_etat(fusion=None)
        raise RuntimeError("ggml-rpc-server ne démarre pas : voir journaux\\rpc-server.log")
    return f"PC-NVIDIA prêt pour la fusion (qwen4 déchargé, rpc-server {pid})."


def fusion_fin(conf: dict, pourquoi: str = "") -> str:
    """Sur PC-NVIDIA : arrête ggml-rpc-server ; les demandes repartent vers qwen4 (rechargé à la demande)."""
    changer_etat(fusion="arret")
    page = f"http://127.0.0.1:{conf['ecoute']['port']}"
    for _ in range(60):
        try:
            if not (appel_json(page, "/cluster/etat", 5).get("fusion") or {}).get("en_cours"):
                break
        except Exception:
            break
        time.sleep(1)
    subprocess.run(["taskkill", "/IM", "ggml-rpc-server.exe", "/F"], capture_output=True, creationflags=CREATE_NO_WINDOW)
    changer_etat(fusion=None, fusion_pid_rpc=None, fusion_depuis=time.time(), fusion_fin_raison=pourquoi)
    return "Fusion arrêtée sur PC-NVIDIA : retour à qwen4 seul."


def ssh_controleur(conf: dict, *args: str, delai: int = 60) -> subprocess.CompletedProcess:
    d = conf["controleur_distant"]
    return subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", d["ssh"],
                           f'& "{d["python"]}" "{d["script"]}" ' + " ".join(args)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=delai, creationflags=CREATE_NO_WINDOW)


def fusion_locale_ok(fz: dict) -> bool:
    try:
        return appel_json(f"http://127.0.0.1:{fz.get('port', 8080)}", "/health", 3).get("status") == "ok"
    except Exception:
        return False


def demarrer_fusion(conf: dict, s: dict) -> str:
    """Sur PC-AMD : prépare PC-NVIDIA, lance llama-server et le tunnel, puis active la fusion."""
    fz = s["fusion"]
    r = ssh_controleur(conf, "fusion", "debut", delai=700)
    if r.returncode != 0:
        raise RuntimeError("PC-NVIDIA refuse : " + (r.stdout + r.stderr).strip()[-200:])
    try:
        exe = os.path.expandvars(fz["exe"])
        args = [exe, "-m", fz["modele"], "--rpc", fz["rpc"], "--host", "127.0.0.1", "--port", str(fz.get("port", 8080)),
                "--alias", fz.get("alias", "qwen4-55b-fusion")] + fz.get("args", [])
        pid = lancer_detache(args, str(Path(exe).parent), DOSSIER_JOURNAUX / "llama-server.log")
        changer_etat(fusion_pid_llama=pid)
        for _ in range(fz.get("chargement_max_s", 600) // 2):
            if fusion_locale_ok(fz):
                break
            if not processus_vivant(pid):
                raise RuntimeError("llama-server s'est arrêté : voir journaux\\llama-server.log")
            time.sleep(2)
        else:
            raise RuntimeError("llama-server ne répond pas après le chargement")
        ouvrir_tunnel(conf, fz)
        r = ssh_controleur(conf, "fusion", "active")
        if r.returncode != 0:
            raise RuntimeError("activation refusée par PC-NVIDIA")
        return "Fusion des deux cartes active (gros qwen4 55B)."
    except Exception:
        arreter_fusion(conf, s, "échec du démarrage")
        raise


def ouvrir_tunnel(conf: dict, fz: dict) -> None:
    ancien = lire_etat().get("fusion_pid_tunnel")
    if ancien and processus_vivant(ancien):
        subprocess.run(["taskkill", "/PID", str(ancien), "/F"], capture_output=True, creationflags=CREATE_NO_WINDOW)
    pid = lancer_detache(["ssh", "-N", "-o", "BatchMode=yes", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
                          "-o", "ExitOnForwardFailure=yes", "-R",
                          f"{fz.get('port_tunnel', 18080)}:127.0.0.1:{fz.get('port', 8080)}",
                          conf["controleur_distant"]["ssh"]], str(DOSSIER), DOSSIER_JOURNAUX / "tunnel.log")
    changer_etat(fusion_pid_tunnel=pid)
    time.sleep(4)


def arreter_fusion(conf: dict, s: dict, pourquoi: str = "") -> str:
    """Sur PC-AMD : prévient PC-NVIDIA (qui retient les demandes puis repasse sur qwen4) et libère la carte."""
    try:
        raison = "".join(ch for ch in pourquoi if ch.isascii() and ch.isalnum() or ch in " ,:-")
        ssh_controleur(conf, "fusion", "fin", f'"{raison}"' if raison else "", delai=60)
    except Exception:
        pass
    e = lire_etat()
    for cle in ("fusion_pid_llama", "fusion_pid_tunnel"):
        if e.get(cle):
            subprocess.run(["taskkill", "/PID", str(e[cle]), "/T", "/F"], capture_output=True, creationflags=CREATE_NO_WINDOW)
    changer_etat(fusion_pid_llama=None, fusion_pid_tunnel=None)
    return "Fusion arrêtée, la carte de PC-AMD est libre."


def demarrer_moteur_amd(conf: dict, s: dict) -> str:
    mt = s["moteur"]
    e = lire_etat()
    for cle in ("fusion_pid_llama", "fusion_pid_tunnel"):
        if e.get(cle) and processus_vivant(e[cle]):
            subprocess.run(["taskkill", "/PID", str(e[cle]), "/T", "/F"], capture_output=True, creationflags=CREATE_NO_WINDOW)
    exe = os.path.expandvars(mt["exe"])
    pid = lancer_detache([exe, "-m", mt["modele"], "--host", "127.0.0.1", "--port", str(mt.get("port", 8081))] + mt.get("args", []),
                         str(Path(exe).parent), DOSSIER_JOURNAUX / "moteur-amd.log")
    changer_etat(fusion_pid_llama=pid)
    for _ in range(mt.get("chargement_max_s", 300) // 2):
        if fusion_locale_ok(mt):
            break
        if not processus_vivant(pid):
            raise RuntimeError("llama-server s'est arrêté : voir journaux\\moteur-amd.log")
        time.sleep(2)
    else:
        raise RuntimeError("llama-server ne répond pas")
    ouvrir_tunnel(conf, mt)
    return "Son serveur llama.cpp sert les agents en même temps que PC-NVIDIA."


def fusion_voulue(s: dict | None) -> bool:
    return bool(s and s.get("fusion", {}).get("actif") and lire_etat().get("fusion_voulue", True))


def moteurs_pour(conf: dict, modele: str | None) -> list[str]:
    """Moteurs llama.cpp qui servent ce nom de modèle, dans l'ordre de préférence, parmi ceux utilisables
    (un moteur « prêtable » seulement quand PC-AMD est prêté)."""
    noms = conf.get("modeles_ruche", {})
    m = (modele or "").removesuffix(":latest")
    liste = noms.get(m) or noms.get(conf.get("alias_ruche", {}).get(m, "")) or noms.get(conf.get("ruche_par_defaut", ""))
    if not liste:
        return []
    mode = lire_etat().get("mode")
    return [c for c in liste if c in conf["moteurs"] and (not conf["moteurs"][c].get("pretable") or mode == "prete")]


def ollama_vers_openai(chemin: str, d: dict, modele: str) -> dict:
    """Une demande Ollama (/api/chat ou /api/generate) traduite pour llama-server (/v1/chat/completions)."""
    o = d.get("options") or {}
    if chemin == "/api/generate":
        messages = ([{"role": "system", "content": d["system"]}] if d.get("system") else []) + \
                   [{"role": "user", "content": d.get("prompt", "")}]
    else:
        messages = []
        for m in d.get("messages", []):
            m = dict(m)
            m.pop("images", None)
            m.pop("thinking", None)
            if m.get("tool_calls"):
                m["tool_calls"] = [{"id": t.get("id") or f"appel{i}", "type": "function",
                                    "function": {"name": t["function"]["name"],
                                                 "arguments": t["function"]["arguments"]
                                                 if isinstance(t["function"].get("arguments"), str)
                                                 else json.dumps(t["function"].get("arguments") or {})}}
                                   for i, t in enumerate(m["tool_calls"])]
            messages.append(m)
    oa = {"model": modele, "messages": messages, "stream": d.get("stream", True)}
    if oa["stream"]:
        oa["stream_options"] = {"include_usage": True}
    for ko, kn in (("temperature", "temperature"), ("top_p", "top_p"), ("top_k", "top_k"), ("seed", "seed"),
                   ("presence_penalty", "presence_penalty"), ("frequency_penalty", "frequency_penalty"),
                   ("repeat_penalty", "repeat_penalty"), ("stop", "stop"), ("min_p", "min_p")):
        if ko in o:
            oa[kn] = o[ko]
    if o.get("num_predict", -1) and o.get("num_predict", -1) > 0:
        oa["max_tokens"] = o["num_predict"]
    if d.get("tools"):
        oa["tools"] = d["tools"]
    if d.get("format") == "json":
        oa["response_format"] = {"type": "json_object"}
    elif isinstance(d.get("format"), dict):
        oa["response_format"] = {"type": "json_schema", "json_schema": {"name": "reponse", "schema": d["format"]}}
    if d.get("think") is False:
        oa["chat_template_kwargs"] = {"enable_thinking": False}
    return oa


def appels_outils(liste) -> list:
    return [{"function": {"name": t.get("name", ""), "arguments": _json_ou_vide(t.get("arguments"))}} for t in liste]


def _json_ou_vide(texte):
    try:
        v = json.loads(texte or "{}")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


# ---------------------------------------------------------------- mode automatique (sur PC-AMD)

# Ce qui tourne en permanence et touche la carte sans être un jeu.
PAS_DES_JEUX = {
    "dwm", "system", "idle", "explorer", "ollama", "ollama app", "llama-server", "discord", "brave", "chrome",
    "msedge", "firefox", "opera", "claude", "code", "steamwebhelper", "steam", "epicgameslauncher",
    "epicwebhelper", "radeonsoftware", "amdrsserv", "amdow", "cncmd", "obs64", "snippingtool",
    "phoneexperiencehost", "searchhost", "startmenuexperiencehost", "shellexperiencehost", "textinputhost",
    "applicationframehost", "widgets", "msedgewebview2", "nvidia overlay", "rustdesk", "spotify",
    "lockapp", "systemsettings", "taskmgr", "powershell", "windowsterminal", "python", "pythonw",
}
# Dossiers où vivent les jeux installés par les lanceurs.
DOSSIERS_DE_JEUX = ["\\steamapps\\common\\", "\\epic games\\", "\\riot games\\", "\\ubisoft game launcher\\games\\",
                    "\\ea games\\", "\\gog galaxy\\games\\", "\\battle.net\\", "\\xboxgames\\"]

PS_JEUX = (
    "$u=@{};Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUEngine|"
    "Where-Object {$_.Name -like '*engtype_3D*' -and $_.UtilizationPercentage -gt 0}|ForEach-Object{"
    "if($_.Name -match '^pid_(\\d+)_'){$u[[int]$matches[1]]+=$_.UtilizationPercentage}};"
    "$m=@{};Get-CimInstance Win32_PerfFormattedData_GPUPerformanceCounters_GPUProcessMemory|"
    "Where-Object {$_.DedicatedUsage -gt 100MB}|ForEach-Object{"
    "if($_.Name -match '^pid_(\\d+)_'){$m[[int]$matches[1]]+=[int]($_.DedicatedUsage/1MB)}};"
    "$ids=@($u.Keys)+@($m.Keys)|Sort-Object -Unique;"
    "$l=foreach($p in Get-Process -Id $ids -ErrorAction SilentlyContinue){"
    "[pscustomobject]@{pid=$p.Id;nom=$p.ProcessName;chemin=$p.Path;charge=[int]$u[$p.Id];vram=[int]$m[$p.Id]}};"
    "$c=foreach($p in Get-Process -ErrorAction SilentlyContinue){if($p.Path){"
    "[pscustomobject]@{pid=$p.Id;nom=$p.ProcessName;chemin=$p.Path;charge=-1;vram=-1}}};"
    "@{gpu=@($l);tous=@($c)}|ConvertTo-Json -Compress -Depth 4"
)


def detecter_jeu(reglage: dict) -> str | None:
    """Le nom du jeu en cours sur ce PC, ou None. Lecture seule.
    Un jeu = un programme rangé dans un dossier de jeux (Steam, Epic…) ou nommé dans « jeux »,
    ou un programme inconnu qui fait vraiment travailler la carte."""
    r = subprocess.run(commande_powershell(PS_JEUX), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=60, creationflags=CREATE_NO_WINDOW)
    lignes = [l for l in r.stdout.splitlines() if l.strip().startswith("{")]
    if not lignes:
        raise OSError((r.stderr or "pas de réponse").strip().splitlines()[-1][:200])
    d = json.loads(lignes[-1])
    ignores = PAS_DES_JEUX | {n.lower() for n in reglage.get("pas_des_jeux", [])}
    nommes = {n.lower().removesuffix(".exe") for n in reglage.get("jeux", [])}
    dossiers = DOSSIERS_DE_JEUX + [x.lower() for x in reglage.get("dossiers_de_jeux", [])]
    seuil_charge = reglage.get("seuil_charge_pct", 25)
    seuil_vram = reglage.get("seuil_vram_mo", 2000)
    for p in d.get("tous") or []:
        nom, chemin = (p.get("nom") or "").lower(), (p.get("chemin") or "").lower()
        if nom in nommes:
            return p["nom"]
        if nom not in ignores and any(x in chemin for x in dossiers):
            return p["nom"]
    for p in d.get("gpu") or []:
        nom = (p.get("nom") or "").lower()
        if nom in ignores:
            continue
        # Les autres programmes (applis du Store et Game Pass compris) : seulement s'ils chargent vraiment la carte.
        if p.get("charge", 0) >= seuil_charge or p.get("vram", 0) >= seuil_vram:
            return p["nom"]
    return None


def etat_distant(conf: dict) -> dict | None:
    """L'état tenu par le contrôleur de PC-NVIDIA (la page), lu sur le réseau local."""
    url = conf.get("controleur_distant", {}).get("page")
    if not url:
        return None
    try:
        return appel_json(url, "/cluster/etat", delai=5)
    except Exception:
        return None


# ---------------------------------------------------------------- sauvegardes (lancées depuis PC-AMD)

# Sur PC-NVIDIA : Hermes (réglages, mémoires, sessions, agents), la Salle et le kit du cluster,
# sans ce qui se retélécharge (programmes, modèles, caches).
PS_SAUVEGARDE_NVIDIA = (
    "$f=Join-Path $env:TEMP 'basalte-sauvegarde.tgz';Remove-Item $f -ErrorAction SilentlyContinue;"
    "tar -czf $f "
    "--exclude=hermes/hermes-agent --exclude=hermes/installs --exclude=hermes/tools --exclude=hermes/cache "
    "--exclude=hermes/logs --exclude=hermes/image_cache --exclude=hermes/audio_cache --exclude=hermes/runtime "
    "--exclude=hermes/checkpoints --exclude=*/cache --exclude=salle/venv --exclude=salle/modeles "
    "--exclude=__pycache__ --exclude=kit-cluster/journaux "
    "-C $env:LOCALAPPDATA hermes -C $env:USERPROFILE salle kit-cluster 2>&1|Select-Object -Last 3;"
    "if(Test-Path $f){'TAILLE '+(Get-Item $f).Length}"
)


def sauvegarder(conf: dict) -> str:
    """Copie de sécurité de PC-NVIDIA et de PC-AMD sur le disque D: de PC-AMD. Garde les 14 dernières."""
    reg = conf.get("sauvegardes", {})
    dossier = Path(os.path.expandvars(reg.get("dossier", r"D:\Sauvegardes\Basalte")))
    dossier.mkdir(parents=True, exist_ok=True)
    horo = time.strftime("%Y%m%d-%H%M")
    bilan = []
    d = conf.get("controleur_distant")
    if d:
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", d["ssh"]] + commande_powershell(PS_SAUVEGARDE_NVIDIA),
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800,
                           creationflags=CREATE_NO_WINDOW)
        if "TAILLE" not in r.stdout:
            bilan.append("PC-NVIDIA : ÉCHEC " + (r.stdout + r.stderr).strip()[-200:])
        else:
            cible = dossier / f"pc-nvidia-{horo}.tgz"
            r2 = subprocess.run(["scp", "-q", "-o", "BatchMode=yes", f"{d['ssh']}:AppData/Local/Temp/basalte-sauvegarde.tgz",
                                 str(cible)], capture_output=True, text=True, timeout=1800, creationflags=CREATE_NO_WINDOW)
            if r2.returncode == 0 and cible.exists():
                bilan.append(f"PC-NVIDIA : {cible.stat().st_size // 2**20} Mo")
            else:
                bilan.append("PC-NVIDIA : ÉCHEC de la copie " + r2.stderr.strip()[-200:])
    # PC-AMD : les données de Job Hunter et le dossier du cluster (sans ses journaux).
    cible = dossier / f"pc-amd-{horo}.tgz"
    maison = Path.home()
    r = subprocess.run(["tar", "-czf", str(cible), "--exclude=journaux", "--exclude=__pycache__",
                        "-C", str(maison), ".jobhunter", "-C", str(DOSSIER.parent), DOSSIER.name],
                       capture_output=True, text=True, timeout=1800, creationflags=CREATE_NO_WINDOW)
    bilan.append(f"PC-AMD : {cible.stat().st_size // 2**20} Mo" if cible.exists() else "PC-AMD : ÉCHEC " + r.stderr[-200:])
    for prefixe in ("pc-nvidia-", "pc-amd-"):
        anciennes = sorted(dossier.glob(prefixe + "*.tgz"))[:-reg.get("garder", 14)]
        for f in anciennes:
            f.unlink(missing_ok=True)
    ok = not any("ÉCHEC" in b for b in bilan)
    changer_etat(derniere_sauvegarde=time.time() if ok else lire_etat().get("derniere_sauvegarde"),
                 sauvegarde_bilan=" ; ".join(bilan), sauvegarde_essai=time.time())
    return ("Sauvegarde faite dans " if ok else "Sauvegarde incomplète dans ") + f"{dossier} : " + " ; ".join(bilan)


def envoyer_releve(conf: dict, s: dict, auto: dict) -> None:
    """PC-AMD -> contrôleur de PC-NVIDIA : mémoire, carte et état du mode auto, pour la page."""
    url = conf.get("controleur_distant", {}).get("page")
    if not url:
        return
    try:
        machine = relever_machine(dict(s, releve="local"))
    except Exception as err:
        machine = {"erreur": str(err)[:120]}
    hote, port = decouper_url(url)
    c = http.client.HTTPConnection(hote, port, timeout=5)
    try:
        c.request("POST", "/cluster/releve", json.dumps({"machine": machine, "auto": auto}),
                  {"Content-Type": "application/json"})
        c.getresponse().read()
    except Exception:
        pass
    finally:
        c.close()


def boucle_auto(conf: dict, une_fois: bool = False, a_blanc: bool = False) -> None:
    """Sur PC-AMD : reprend la carte dès qu'un jeu tourne, la reprête quand on a fini de jouer.
    Un choix fait à la main (raccourci ou page) est respecté tant que la situation ne change pas :
    s'il a été fait pendant une partie, il tient jusqu'à la fin de la partie, et inversement."""
    s = ollama_local(conf)
    if not s:
        sys.exit("Le mode automatique se lance sur PC-AMD (le serveur prêtable pilotable d'ici).")
    reg = s.get("auto", {})
    intervalle = reg.get("intervalle_s", 20)
    attente_pret = reg.get("minutes_sans_jeu_avant_pret", 10) * 60
    machine = os.environ.get("COMPUTERNAME", "PC-AMD")

    def journal(msg: str) -> None:
        print(time.strftime("%d/%m %H:%M:%S"), msg, flush=True)

    e = lire_etat()
    vu_depuis = e.get("depuis") or 0          # dernier changement de mode connu
    vu_distant = 0.0
    dernier_jeu = 0.0 if e.get("mode") == "prete" else time.time()
    manuel = e.get("auto_manuel")            # None, ou {"jeu": bool} : situation au moment du choix manuel
    silences = 0                             # relevés de suite sans réponse du contrôleur de PC-NVIDIA
    journal(f"Mode automatique démarré (mode actuel : {e.get('mode')}, à blanc : {a_blanc}).")
    # La fusion tournait quand ce programme s'est arrêté sans la couper : PC-AMD a planté ou s'est éteint.
    if e.get("fusion_pid_llama") and not processus_vivant(e["fusion_pid_llama"]) and not a_blanc:
        plantages = [t for t in e.get("fusion_plantages", []) if time.time() - t < 24 * 3600] + [time.time()]
        changer_etat(fusion_pid_llama=None, fusion_pid_tunnel=None, fusion_plantages=plantages)
        journal(f"PC-AMD s'est arrêté pendant la fusion ({len(plantages)} fois en 24 h).")
        if len(plantages) >= 2:
            changer_etat(fusion_voulue=False, moteur_coupe=True)
            journal("Deux arrêts en 24 h : fusion désactivée, PC-AMD prêtera son Ollama seul (fusion-oui.cmd pour la remettre).")
    while True:
        try:
            actif = lire_etat().get("auto_actif", True) is not False
            try:
                jeu = detecter_jeu(reg)
            except Exception as err:
                journal(f"Détection impossible : {err}")
                jeu, actif = None, False   # sans détection fiable, on ne change rien
            et = lire_etat()
            if (not une_fois and not jeu and conf.get("sauvegardes", {}).get("auto", True)
                    and time.time() - (et.get("sauvegarde_essai") or 0) > 24 * 3600
                    and not getattr(boucle_auto, "sauvegarde_en_cours", False)):
                def _sauver():
                    boucle_auto.sauvegarde_en_cours = True
                    try:
                        journal(sauvegarder(conf))
                    except Exception as err:
                        changer_etat(sauvegarde_essai=time.time(), sauvegarde_bilan=f"ÉCHEC {err}")
                        journal(f"Sauvegarde impossible : {err}")
                    finally:
                        boucle_auto.sauvegarde_en_cours = False
                threading.Thread(target=_sauver, daemon=True).start()
            if not une_fois:
                envoyer_releve(conf, s, {"actif": actif, "jeu": jeu, "manuel": manuel is not None,
                                         "sauvegarde": et.get("derniere_sauvegarde"),
                                         "sauvegarde_bilan": et.get("sauvegarde_bilan"),
                                         "pret_dans_s": None if jeu or lire_etat().get("mode") == "prete"
                                         else max(0, round(attente_pret - (time.time() - dernier_jeu)))})
            if not actif:
                time.sleep(intervalle)
                continue
            maintenant = time.time()
            if jeu:
                dernier_jeu = maintenant
            e = lire_etat()
            mode = e.get("mode")

            # 1. Un choix fait à la main ici (raccourci) ?
            if (e.get("depuis") or 0) > vu_depuis and not str(e.get("par", "")).startswith("auto"):
                manuel = {"jeu": bool(jeu)}
                changer_etat(auto_manuel=manuel)
                journal(f"Choix manuel vu ({mode}, par {e.get('par')}) : respecté tant que la situation ne change pas.")
            vu_depuis = e.get("depuis") or 0

            # 2. Un choix fait sur la page de PC-NVIDIA ? On l'applique ici pour de vrai.
            d = etat_distant(conf)
            # Chien de garde : si le contrôleur de PC-NVIDIA (le relais de Hermes) ne répond plus
            # depuis environ une minute, on relance sa tâche planifiée (elle ignore un 2e lancement).
            silences = 0 if d else silences + 1
            if silences and silences % 3 == 0 and conf.get("controleur_distant", {}).get("tache") and not a_blanc:
                cd = conf["controleur_distant"]
                r = subprocess.run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5", cd["ssh"],
                                    f'schtasks /Run /TN {cd["tache"]}'], capture_output=True, text=True,
                                   encoding="utf-8", errors="replace", timeout=30, creationflags=CREATE_NO_WINDOW)
                journal("Le contrôleur de PC-NVIDIA ne répond plus : relance de sa tâche "
                        + ("demandée." if r.returncode == 0 else "impossible (PC-NVIDIA éteint ?)."))
            if d:
                d_depuis = d.get("mode_depuis") or 0
                if not vu_distant:
                    vu_distant = d_depuis           # au démarrage : on ne rejoue pas un vieux choix
                elif d_depuis > vu_distant:
                    vu_distant = d_depuis
                    if (str(d.get("mode_par", "")).startswith("page") and d.get("mode") != mode
                            and d_depuis > (e.get("depuis") or 0)):
                        journal(f"Choix fait sur la page : {d.get('mode')}.")
                        if not a_blanc:
                            f = reprendre if d.get("mode") == "pas_prete" else preter
                            journal(f(conf, f"page, applique sur {machine}"))
                        manuel = {"jeu": bool(jeu)}
                        changer_etat(auto_manuel=manuel)
                        vu_depuis = lire_etat().get("depuis") or 0
                        mode = d.get("mode")

            # 2 bis. PC-AMD est prêté : vérifier que son IA tourne vraiment (après un plantage ou un
            # redémarrage, l'état dit « prêté » mais plus rien ne tourne). Une tentative toutes les 10 min au plus.
            if mode == "prete" and not jeu and not a_blanc and not une_fois:
                et = lire_etat()
                if s.get("moteur", {}).get("actif") and not et.get("moteur_coupe"):
                    vivant = processus_vivant(et.get("fusion_pid_llama")) and fusion_locale_ok(s["moteur"])
                elif fusion_voulue(s):
                    vivant = processus_vivant(et.get("fusion_pid_llama")) and fusion_locale_ok(s["fusion"])
                else:
                    try:
                        appel_json(s["url"], "/api/version")
                        vivant = True
                    except Exception:
                        vivant = False
                if not vivant and maintenant - (et.get("fusion_essai") or 0) > 10 * 60:
                    changer_etat(fusion_essai=maintenant)
                    journal("PC-AMD est prêté mais son IA ne tourne pas : on la relance.")
                    journal(preter(conf, "auto, relance apres arret"))
                    vu_depuis = lire_etat().get("depuis") or 0

            # 3. Le choix manuel tient tant que la situation n'a pas changé.
            if manuel is not None:
                if manuel.get("jeu") == bool(jeu):
                    if une_fois:
                        return journal(f"Jeu : {jeu or 'aucun'} ; choix manuel respecté, rien à faire.")
                    time.sleep(intervalle)
                    continue
                journal("La situation a changé depuis le choix manuel : le mode automatique reprend la main.")
                manuel = None
                changer_etat(auto_manuel=None)

            # 4. La règle automatique.
            if jeu and mode == "prete":
                journal(f"Jeu détecté ({jeu}) : on reprend PC-AMD.")
                if not a_blanc:
                    journal(reprendre(conf, f"auto, jeu {jeu}"))
                    vu_depuis = lire_etat().get("depuis") or 0
            elif not jeu and mode != "prete" and maintenant - dernier_jeu >= attente_pret:
                journal(f"Plus de jeu depuis {round((maintenant - dernier_jeu) / 60)} min : on prête PC-AMD.")
                if not a_blanc:
                    journal(preter(conf, "auto, pas de jeu"))
                    vu_depuis = lire_etat().get("depuis") or 0
            elif une_fois:
                reste = max(0, attente_pret - (maintenant - dernier_jeu))
                journal(f"Jeu : {jeu or 'aucun'} ; mode {mode} ; rien à faire"
                        + (f" (prêt dans {round(reste / 60)} min sans jeu)" if not jeu and mode != "prete" else "") + ".")
        except Exception as err:
            journal(f"Erreur : {err}")
        if une_fois:
            return
        time.sleep(intervalle)


# ---------------------------------------------------------------- code des actions

def hacher_pin(pin: str, sel: str | None = None) -> str:
    sel = sel or secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(sel), 200_000).hex()
    return f"{sel}${h}"


def verifier_pin(pin: str, stocke: str | None) -> bool:
    if not stocke or not pin:
        return False
    sel, _ = stocke.split("$", 1)
    return hmac.compare_digest(hacher_pin(pin, sel), stocke)


# ---------------------------------------------------------------- serveur web

class Serveur(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def fabriquer_gestionnaire(conf: dict, surv: Surveillance):
    page = (DOSSIER / "page.html").read_bytes()
    echecs = {"n": 0, "bloque_jusqua": 0.0}

    class Gestionnaire(http.server.BaseHTTPRequestHandler):
        server_version = "BasalteCluster/0"

        def log_message(self, fmt, *args):  # pas de bruit dans la console
            pass

        # -- utilitaires
        def client_local(self) -> bool:
            return ipaddress.ip_address(self.client_address[0]).is_loopback

        def client_relais(self) -> bool:
            """Le relais (l'IA elle-même) : cette machine et les PC listés seulement, pas le portable."""
            return self.client_local() or self.client_address[0] in conf.get("clients_relais", [])

        def client_autorise(self) -> bool:
            ip = ipaddress.ip_address(self.client_address[0])
            return ip.is_loopback or ip.is_private

        def repondre(self, code: int, corps: bytes, type_="application/json; charset=utf-8", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", type_)
            self.send_header("Content-Length", str(len(corps)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(corps)

        def json(self, code: int, donnees) -> None:
            self.repondre(code, json.dumps(donnees, ensure_ascii=False).encode())

        def lire_corps(self) -> bytes:
            n = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(n) if n else b""

        # -- aiguillage
        def traiter(self):
            if not self.client_autorise():
                return self.json(403, {"erreur": "réservé au réseau local"})
            chemin = urllib.parse.urlsplit(self.path).path
            navigateur = "text/html" in (self.headers.get("Accept") or "")
            if (chemin == "/" and navigateur or chemin == "/cluster") and self.command in ("GET", "HEAD"):
                return self.repondre(200, page, "text/html; charset=utf-8")
            if chemin == "/favicon.ico":
                return self.repondre(204, b"")
            if chemin == "/cluster/etat" and self.command == "GET":
                return self.json(200, surv.instantane())
            if chemin == "/cluster/mode" and self.command == "POST":
                return self.changer_mode()
            if chemin == "/cluster/releve" and self.command == "POST":
                cle = conf.get("releves_distants", {}).get(self.client_address[0])
                if not cle:
                    return self.json(403, {"erreur": "relevé refusé : machine inconnue"})
                try:
                    surv.recevoir_releve(cle, json.loads(self.lire_corps() or b"{}"))
                except ValueError:
                    return self.json(400, {"erreur": "relevé illisible"})
                return self.json(200, {"ok": True})
            if chemin == "/":
                # Ollama répond « Ollama is running » sur / : certains clients le testent.
                return self.repondre(200, b"Ollama is running", "text/plain")
            if not self.client_relais():
                return self.json(403, {"error": "le relais d'IA n'est ouvert qu'aux PC du cluster"})
            return self.relayer(chemin)

        do_GET = do_POST = do_DELETE = do_HEAD = traiter

        def changer_mode(self):
            try:
                demande = json.loads(self.lire_corps() or b"{}")
            except ValueError:
                return self.json(400, {"erreur": "demande illisible"})
            if not self.client_local():
                if time.time() < echecs["bloque_jusqua"]:
                    return self.json(429, {"erreur": "trop d'essais : réessaie dans quelques minutes"})
                pin_hash = reglages().get("pin_hash")
                if not pin_hash:
                    return self.json(403, {"erreur": "aucun code choisi : lance choisir-code.cmd sur PC-AMD"})
                if not verifier_pin(str(demande.get("pin", "")), pin_hash):
                    echecs["n"] += 1
                    if echecs["n"] >= 5:
                        echecs.update(n=0, bloque_jusqua=time.time() + 300)
                    return self.json(403, {"erreur": "code faux"})
                echecs["n"] = 0
            par = "page (" + self.client_address[0] + ")"
            if demande.get("mode") == "prete":
                try:
                    msg = preter(conf, par)
                except ValueError as err:
                    return self.json(409, {"erreur": str(err)})
            elif demande.get("mode") == "pas_prete":
                msg = reprendre(conf, par)
            else:
                return self.json(400, {"erreur": "mode inconnu"})
            for cle in conf["serveurs"]:
                surv.interroger(cle)
            surv.noter(evenement=msg)
            return self.json(200, {"message": msg})

        # -- relais vers le gros modèle partagé (fusion des deux cartes)
        def relayer_fusion(self, chemin: str, donnees: dict, modele: str, prio: int, cibles: list[str] | None = None):
            attente_debut = time.time()
            cle = surv.file.obtenir(prio, cibles or ["fusion"], conf.get("delai_reponse_s", 1800))
            if cle is None:
                return self.json(503, {"error": "trop d'attente dans la file du cluster"})
            fz = conf["moteurs"][cle] if cibles else conf["fusion"]
            attendu = round(time.time() - attente_debut, 1)
            debut = time.time()
            nom = fz.get("nom", "Fusion des 2 cartes")
            resultat = f"moteur {fz.get('modele')}" if cibles else "fusion des deux cartes"
            surv.moteur_debut(cle)
            try:
                if chemin.startswith("/v1/"):
                    envoi = dict(donnees, model=fz.get("modele", "qwen4-55b-fusion"))
                    if cibles and fz.get("sans_reflexion") and "chat_template_kwargs" not in envoi:
                        envoi["chat_template_kwargs"] = {"enable_thinking": False}
                else:
                    envoi = ollama_vers_openai(chemin, donnees, fz.get("modele", "qwen4-55b-fusion"))
                    if cibles and fz.get("sans_reflexion") and "chat_template_kwargs" not in envoi:
                        envoi["chat_template_kwargs"] = {"enable_thinking": False}
                hote, port = decouper_url(fz["url"])
                conn = http.client.HTTPConnection(hote, port, timeout=conf.get("delai_reponse_s", 1800))
                corps = json.dumps(envoi).encode()
                try:
                    conn.request("POST", "/v1/chat/completions", body=corps,
                                 headers={"Content-Type": "application/json", "Content-Length": str(len(corps))})
                    rep = conn.getresponse()
                except OSError as err:
                    conn.close()
                    if cibles:
                        surv.marquer_moteur(cle, False, str(err))
                        resultat = f"injoignable : {err}"
                        autres = [c for c in cibles if c != cle and surv.moteur_ok(c)]
                        if autres:   # l'autre carte prend la demande
                            surv.file.liberer(cle)
                            surv.moteur_fin(cle)
                            cle = None
                            return self.relayer_fusion(chemin, donnees, modele, prio, autres)
                        return self.json(503, {"error": "aucune carte ne répond, réessaie dans un instant"})
                    surv.fusion_vue(False)
                    resultat = f"fusion injoignable : {err}"
                    return self.json(503, {"error": "le gros modèle (fusion) ne répond pas, réessaie dans un instant"})
                try:
                    if chemin.startswith("/v1/") or rep.status != 200:
                        self.send_response(rep.status)
                        for k, v in rep.getheaders():
                            if k.lower() not in ENTETES_A_NE_PAS_TRANSMETTRE:
                                self.send_header(k, v)
                        self.send_header("X-Cluster-Serveur", nom)
                        self.send_header("Connection", "close")
                        self.end_headers()
                        while True:
                            bloc = rep.read1(65536)
                            if not bloc:
                                break
                            self.wfile.write(bloc)
                            self.wfile.flush()
                        if rep.status != 200:
                            resultat = f"fusion : erreur {rep.status}"
                    else:
                        self.traduire_reponse(chemin, rep, envoi["stream"], modele)
                except OSError:
                    pass
                finally:
                    conn.close()
                    self.close_connection = True
            finally:
                if cle is not None:
                    surv.file.liberer(cle if cibles else "fusion")
                    surv.moteur_fin(cle)
                    surv.noter(route=chemin, modele=fz.get("modele"), serveur=nom, resultat=resultat,
                               priorite=prio, attente_s=attendu, duree_s=round(time.time() - debut, 1))

        def traduire_reponse(self, chemin: str, rep, flux: bool, modele: str):
            """Réponse de llama-server (OpenAI) renvoyée au format d'Ollama."""
            cle_texte = "response" if chemin == "/api/generate" else "message"
            quand = lambda: time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())

            def morceau(texte: str, fini: bool, outils=None, usage=None, raison="stop") -> dict:
                d = {"model": modele, "created_at": quand(), "done": fini}
                if cle_texte == "response":
                    d["response"] = texte
                else:
                    d["message"] = {"role": "assistant", "content": texte}
                    if outils:
                        d["message"]["tool_calls"] = outils
                if fini:
                    u = usage or {}
                    raison = "length" if raison == "length" else "stop"   # Ollama ne connaît que ces deux-là
                    d.update(done_reason=raison, prompt_eval_count=u.get("prompt_tokens", 0),
                             eval_count=u.get("completion_tokens", 0), total_duration=0, eval_duration=0)
                return d

            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson" if flux else "application/json; charset=utf-8")
            self.send_header("X-Cluster-Serveur", "relais")
            self.send_header("Connection", "close")
            self.end_headers()
            if not flux:
                r = json.loads(rep.read() or b"{}")
                ch = (r.get("choices") or [{}])[0]
                msg = ch.get("message") or {}
                outils = appels_outils([t.get("function", {}) for t in msg.get("tool_calls") or []])
                self.wfile.write(json.dumps(morceau(msg.get("content") or "", True, outils, r.get("usage"),
                                                    ch.get("finish_reason") or "stop"), ensure_ascii=False).encode())
                return
            outils, usage, raison = {}, None, "stop"
            tampon = b""
            while True:
                bloc = rep.read1(65536)
                if not bloc:
                    break
                tampon += bloc
                while b"\n" in tampon:
                    ligne, tampon = tampon.split(b"\n", 1)
                    ligne = ligne.strip()
                    if not ligne.startswith(b"data:"):
                        continue
                    charge = ligne[5:].strip()
                    if charge == b"[DONE]":
                        continue
                    try:
                        c = json.loads(charge)
                    except ValueError:
                        continue
                    usage = c.get("usage") or usage
                    for ch in c.get("choices") or []:
                        delta = ch.get("delta") or {}
                        for t in delta.get("tool_calls") or []:
                            o = outils.setdefault(t.get("index", 0), {"name": "", "arguments": ""})
                            f = t.get("function") or {}
                            o["name"] += f.get("name") or ""
                            o["arguments"] += f.get("arguments") or ""
                        if ch.get("finish_reason"):
                            raison = ch["finish_reason"]
                        if delta.get("content"):
                            self.wfile.write(json.dumps(morceau(delta["content"], False), ensure_ascii=False).encode() + b"\n")
                            self.wfile.flush()
            fin = morceau("", True, appels_outils([outils[i] for i in sorted(outils)]) if outils else None, usage, raison)
            self.wfile.write(json.dumps(fin, ensure_ascii=False).encode() + b"\n")
            self.wfile.flush()

        # -- relais vers Ollama
        def relayer(self, chemin: str):
            if chemin in ROUTES_INTERDITES or chemin.startswith("/api/blobs"):
                return self.json(403, {"error": "interdit à travers le relais du cluster : fais-le sur la machine elle-même"})
            corps = self.lire_corps()
            modele, donnees = None, None
            if chemin in ROUTES_AVEC_MODELE:
                for codage in ("utf-8", "cp1252"):
                    try:
                        donnees = json.loads(corps.decode(codage))
                        modele = donnees.get("model") or donnees.get("name")
                        break
                    except (ValueError, AttributeError):
                        donnees = None
                if not modele:
                    # Sans modèle lisible, on ne devine pas : envoyer à l'aveugle peut faire
                    # décharger qwen4 sur PC-NVIDIA.
                    return self.json(400, {"error": "demande illisible ou sans « model »"})
            generation = chemin in ROUTES_AVEC_MODELE and "embed" not in chemin and chemin != "/api/show"
            if generation and conf.get("fusion"):
                # Pendant une bascule, on retient la demande : qwen4 est en train d'être déchargé ou rechargé.
                fin = time.time() + conf["fusion"].get("attente_bascule_s", 900)
                while lire_etat().get("fusion") in ("demarrage", "arret") and time.time() < fin:
                    time.sleep(1)
                if lire_etat().get("fusion") == "active":
                    if chemin in ("/api/chat", "/api/generate", "/v1/chat/completions") and donnees is not None:
                        return self.relayer_fusion(chemin, donnees, modele, priorite_de(conf, chemin, self.headers))
                    return self.json(503, {"error": "pendant la fusion des deux cartes, cette route n'est pas servie"})
            if (generation and conf.get("moteurs") and donnees is not None
                    and chemin in ("/api/chat", "/api/generate", "/v1/chat/completions")):
                cibles = moteurs_pour(conf, modele)
                if len(cibles) > 1:
                    # Un même agent revient toujours sur la même carte quand elle est libre : sa consigne
                    # (âme + outils, ~37 000 caractères) y reste en cache et n'est pas relue à chaque tour.
                    msgs = donnees.get("messages") or [{"content": donnees.get("system") or donnees.get("prompt", "")}]
                    debut_consigne = str(msgs[0].get("content", ""))[:4000]
                    rang = zlib.crc32(debut_consigne.encode("utf-8", "replace")) % len(cibles)
                    cibles = cibles[rang:] + cibles[:rang]
                if cibles:
                    return self.relayer_fusion(chemin, donnees, modele, priorite_de(conf, chemin, self.headers), cibles)
            plan = choisir(conf, surv, modele, generation)
            if not plan:
                return self.json(503, {"error": "aucun serveur d'IA utilisable"})
            entetes = {k: v for k, v in self.headers.items() if k.lower() not in ENTETES_A_NE_PAS_TRANSMETTRE}
            entetes.pop("X-Priorite", None)
            prio = priorite_de(conf, chemin, self.headers)
            dernier_souci = ""
            restants = list(plan)
            while restants:
                if generation:
                    # Débordement : tous les serveurs du plan sont candidats ; sinon le premier seulement.
                    candidats = [c for c, _, _ in restants] if conf.get("debordement") else [restants[0][0]]
                    with surv.verrou:  # un serveur vu hors ligne n'est candidat que s'il n'y a rien d'autre
                        en_ligne = [c for c in candidats if surv.etats[c].get("en_ligne")]
                    candidats = en_ligne or candidats
                    attente_debut = time.time()
                    cle = surv.file.obtenir(prio, candidats, conf.get("delai_reponse_s", 1800))
                    if cle is None:
                        return self.json(503, {"error": "trop d'attente dans la file du cluster"})
                    attendu = round(time.time() - attente_debut, 1)
                else:
                    cle, attendu = restants[0][0], 0
                _, m, raison = next(x for x in restants if x[0] == cle)
                if generation and cle != restants[0][0]:
                    raison = f"débordement : {conf['serveurs'][restants[0][0]]['nom']} occupé" + (
                        ", modèle de secours" if "secours" in raison else "")
                restants = [x for x in restants if x[0] != cle]
                try:
                    s = conf["serveurs"][cle]
                    envoi = corps
                    if donnees is not None and m and m != modele:
                        nouveau = dict(donnees, model=m)
                        if generation and m == conf.get("modele_secours") and conf.get("secours_sans_reflexion", True):
                            # Le 9B « réfléchit » longtemps avant de répondre : on le lui évite,
                            # sauf si le programme a demandé lui-même un réglage.
                            if chemin.startswith("/v1/"):
                                nouveau.setdefault("reasoning_effort", "none")
                            else:
                                nouveau.setdefault("think", False)
                        envoi = json.dumps(nouveau).encode()
                    hote, port = decouper_url(s["url"])
                    conn = http.client.HTTPConnection(hote, port, timeout=conf.get("delai_reponse_s", 1800))
                    debut = time.time()
                    try:
                        conn.request(self.command, self.path, body=envoi or None,
                                     headers=dict(entetes, **({"Content-Length": str(len(envoi))} if envoi else {})))
                        rep = conn.getresponse()
                    except OSError as err:
                        conn.close()
                        dernier_souci = f"{s['nom']} : {err or type(err).__name__}"
                        if not isinstance(err, TimeoutError):
                            surv.marquer_hors_ligne(cle, str(err) or type(err).__name__)
                        surv.noter(route=chemin, modele=modele, serveur=s["nom"], resultat="ne répond pas, on passe au suivant")
                        continue
                    try:
                        self.send_response(rep.status)
                        for k, v in rep.getheaders():
                            if k.lower() not in ENTETES_A_NE_PAS_TRANSMETTRE:
                                self.send_header(k, v)
                        self.send_header("X-Cluster-Serveur", s["nom"])
                        if m:
                            self.send_header("X-Cluster-Modele", m)
                        self.send_header("Connection", "close")
                        self.end_headers()
                        # Réponse renvoyée au fil de l'eau (les réponses d'Ollama arrivent mot à mot).
                        while True:
                            bloc = rep.read1(65536)
                            if not bloc:
                                break
                            self.wfile.write(bloc)
                            self.wfile.flush()
                    except OSError:
                        pass  # le client a raccroché
                    finally:
                        conn.close()
                        self.close_connection = True
                        if generation:
                            surv.noter(route=chemin, modele=m or modele, serveur=s["nom"], resultat=raison,
                                       priorite=prio, attente_s=attendu, duree_s=round(time.time() - debut, 1))
                    return
                finally:
                    if generation:
                        surv.file.liberer(cle)
            return self.json(503, {"error": "aucun serveur d'IA ne répond", "detail": dernier_souci})

    return Gestionnaire


# ---------------------------------------------------------------- commandes

def afficher_etat(conf: dict) -> None:
    surv = Surveillance(conf)
    print(f"Mode : {'PC-AMD prêté à l IA' if lire_etat()['mode'] == 'prete' else 'PC-AMD pas prêté'}")
    for cle, s in conf["serveurs"].items():
        e = surv.interroger(cle)
        if e["en_ligne"]:
            charges = ", ".join(f"{m['nom']} ({m['vram_mo']} Mo sur la carte)" for m in e["charges"]) or "aucun"
            print(f"- {s['nom']} : en ligne, Ollama {e['version']}, {e['latence_ms']} ms, modèles chargés : {charges}")
        else:
            print(f"- {s['nom']} : HORS LIGNE ({e['erreur']})")
        try:
            m = relever_machine(s)
            if m:
                print(f"    mémoire vive libre {m['ram_libre_mo']} / {m['ram_totale_mo']} Mo ; "
                      f"carte {m.get('vram_utilisee_mo', '?')} / {m.get('vram_totale_mo', '?')} Mo utilisés")
        except Exception as err:
            print(f"    relevé machine impossible : {err}")


def main() -> None:
    if sys.stdout is None:  # lancé par pythonw (tâche planifiée) : la sortie va au journal
        DOSSIER_JOURNAUX.mkdir(exist_ok=True)
        sys.stdout = sys.stderr = open(DOSSIER_JOURNAUX / ("auto.log" if sys.argv[1:2] == ["auto"] else "controleur.log"),
                                        "a", encoding="utf-8", buffering=1)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    conf = reglages()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "serveur"
    if cmd == "etat":
        return afficher_etat(conf)
    if cmd == "preter":
        return print(preter(conf, "commande sur " + os.environ.get("COMPUTERNAME", "?")))
    if cmd == "mode" and len(sys.argv) > 2 and sys.argv[2] in ("prete", "pas_prete"):
        # Utilisé par PC-AMD (par SSH) : change seulement l'aiguillage, sans toucher à aucun Ollama.
        qui = sys.argv[3] if len(sys.argv) > 3 else "?"
        changer_etat(mode=sys.argv[2], depuis=time.time(), par=f"raccourci sur {qui}")
        return print("Mode :", sys.argv[2])
    if cmd == "pin-hash" and len(sys.argv) > 2 and "$" in sys.argv[2]:
        conf["pin_hash"] = sys.argv[2]
        ecrire_json(FICHIER_REGLAGES, conf)
        return print("Code enregistré.")
    if cmd == "code-distant":
        # Sur PC-AMD : le code est tapé ici, seule son empreinte part vers PC-NVIDIA.
        d = conf["controleur_distant"]
        pin = getpass.getpass("Code pour la page du cluster (4 chiffres ou plus) : ")
        if len(pin) < 4 or pin != getpass.getpass("Encore une fois : "):
            sys.exit("Codes différents ou trop courts : rien n'a changé.")
        r = subprocess.run(["ssh", "-o", "BatchMode=yes", d["ssh"],
                            f'& "{d["python"]}" "{d["script"]}" pin-hash \'{hacher_pin(pin)}\''],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
        return print("Code enregistré sur PC-NVIDIA." if r.returncode == 0 else "Échec : " + r.stderr[-300:])
    if cmd == "reprendre":
        return print(reprendre(conf, "commande sur " + os.environ.get("COMPUTERNAME", "?")))
    if cmd == "pin":
        pin = getpass.getpass("Nouveau code (4 chiffres ou plus) : ")
        if len(pin) < 4 or pin != getpass.getpass("Encore une fois : "):
            sys.exit("Codes différents ou trop courts : rien n'a changé.")
        conf["pin_hash"] = hacher_pin(pin)
        ecrire_json(FICHIER_REGLAGES, conf)
        return print("Code enregistré (seule son empreinte est gardée).")
    if cmd == "moteur" and len(sys.argv) > 2:   # sur PC-AMD : servir les agents avec llama.cpp quand prêté, ou non
        changer_etat(moteur_coupe=sys.argv[2] != "oui")
        return print("Mode travail activé pour le prochain prêt." if sys.argv[2] == "oui" else "Mode travail coupé : PC-AMD prêtera Ollama seul.")
    if cmd == "retenir" and len(sys.argv) > 2:
        # Retient les nouvelles demandes d'IA au relais (le temps de changer de modèle), ou les relâche.
        changer_etat(fusion="demarrage" if sys.argv[2] == "oui" else None, fusion_depuis=time.time())
        return print("Demandes retenues au relais." if sys.argv[2] == "oui" else "Demandes relâchées.")
    if cmd == "fusion" and len(sys.argv) > 2:
        action = sys.argv[2]
        if action == "debut":
            return print(fusion_debut(conf))
        if action == "active":
            changer_etat(fusion="active", fusion_depuis=time.time())
            return print("Fusion active : le relais envoie tout au gros modèle.")
        if action == "fin":
            return print(fusion_fin(conf, " ".join(sys.argv[3:])))
        if action in ("oui", "non"):   # sur PC-AMD : utiliser la fusion quand PC-AMD est prêté, ou pas
            changer_etat(fusion_voulue=action == "oui")
            return print("Fusion " + ("voulue : elle démarrera au prochain prêt." if action == "oui"
                                      else "désactivée : PC-AMD prêtera Ollama seul au prochain prêt."))
    if cmd == "sauvegarde":
        return print(sauvegarder(conf))
    if cmd == "alerte-test":
        return print("Envoyé." if envoyer_discord(conf, "message de test : les alertes du cluster marchent.") else "Échec (voir ci-dessus).")
    if cmd == "jeu":
        return print("Jeu en cours :", detecter_jeu((ollama_local(conf) or {}).get("auto", {})) or "aucun")
    if cmd == "auto":
        if len(sys.argv) > 2 and sys.argv[2] in ("oui", "non"):
            changer_etat(auto_actif=sys.argv[2] == "oui", auto_manuel=None)
            return print("Mode automatique", "activé." if sys.argv[2] == "oui" else "en pause.")
        return boucle_auto(conf, une_fois="--une-fois" in sys.argv, a_blanc="--a-blanc" in sys.argv)
    if cmd != "serveur":
        sys.exit(__doc__)

    surv = Surveillance(conf)
    surv.demarrer()
    hote, port = conf["ecoute"]["hote"], conf["ecoute"]["port"]
    httpd = Serveur((hote, port), fabriquer_gestionnaire(conf, surv))
    adresse = "localhost" if hote in ("127.0.0.1", "localhost") else hote
    print(f"Contrôleur du cluster en marche : page http://{adresse}:{port}/  (relais Ollama sur le même port)")
    print("Ctrl+C pour arrêter. Arrêter le contrôleur n'arrête ni Ollama ni Hermes.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("Arrêté.")


if __name__ == "__main__":
    main()
