"""Publie sur Instagram les Reels prévus dans planning.json (lancé par GitHub Actions).

Rien de secret ici : les jetons viennent des « Secrets » du dépôt (IG_TOKEN_MINOU, IG_TOKEN_TOUTOU).
Une vidéo publiée laisse un petit fichier dans etat/, ce qui évite les doublons.
"""
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

IG = "https://graph.facebook.com/v24.0"
GH = os.environ.get("GITHUB_API_URL", "https://api.github.com") + "/repos/" + os.environ.get("GITHUB_REPOSITORY", "")
AVANCE = timedelta(minutes=35)      # on prépare la vidéo jusqu'à 35 min avant l'heure


class Erreur(Exception):
    pass


def maintenant():
    return datetime.now(timezone.utc)


def requete(methode, url, jeton, corps=None, params=None, delai=120):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    h = {"Authorization": f"Bearer {jeton}", "Content-Type": "application/json", "User-Agent": "publier-insta"}
    req = urllib.request.Request(url, method=methode, headers=h,
                                 data=json.dumps(corps).encode() if corps is not None else None)
    try:
        with urllib.request.urlopen(req, timeout=delai) as r:
            brut = r.read()
    except urllib.error.HTTPError as e:
        err = Erreur(f"HTTP {e.code} : {e.read().decode('utf-8', 'replace')[:600]}")
        err.code = e.code
        raise err from None
    except OSError as e:
        raise Erreur(f"Réseau : {e}") from None
    return json.loads(brut) if brut.strip() else {}


def gh(methode, chemin, corps=None):
    return requete(methode, f"{GH}/contents/{chemin}", os.environ["GITHUB_TOKEN"], corps)


def lire(chemin, defaut=None):
    try:
        return json.loads(base64.b64decode(gh("GET", chemin)["content"]))
    except Erreur as e:
        if getattr(e, "code", None) == 404:
            return defaut
        raise


def jeton_de(page):
    nom = "IG_TOKEN_" + page.upper()
    j = (os.environ.get(nom) or "").strip()
    if not j:
        raise Erreur(f"Le secret {nom} manque dans les réglages du dépôt.")
    return j


def titre(texte):
    return " ".join((texte or "").strip().splitlines()[0].split()) if (texte or "").strip() else ""


def deja_en_ligne(v, jeton):
    """Même titre parmi les derniers posts : déjà publiée (à la main, ou juste avant une coupure)."""
    posts = requete("GET", f"{IG}/{v['compte']}/media", jeton,
                    params={"fields": "id,caption,permalink", "limit": 25}).get("data", [])
    return next((p for p in posts if titre(p.get("caption")) == titre(v["legende"])), None)


def noter(v, post):
    gh("PUT", f"etat/{v['id']}.json", {"message": f"publiée : {v['id']}", "content": base64.b64encode(json.dumps(
        {"id": post.get("id"), "lien": post.get("permalink"), "date": maintenant().isoformat(timespec="seconds")}
    ).encode()).decode()})


def retirer(v):
    try:
        gh("DELETE", v["fichier"], {"message": "nettoyage", "sha": gh("GET", v["fichier"])["sha"]})
    except Erreur as e:
        print(f"  vidéo non retirée du dépôt : {e}")


def publier(v):
    jeton, quand = jeton_de(v["page"]), datetime.fromisoformat(v["quand"])
    print(f"{v['page']} : {titre(v['legende'])}")
    post = deja_en_ligne(v, jeton)
    if post:
        print("  déjà en ligne, je passe.")
    else:
        cid = requete("POST", f"{IG}/{v['compte']}/media", jeton, {
            "media_type": "REELS", "video_url": v["url"], "caption": v["legende"], "share_to_feed": True})["id"]
        for _ in range(60):
            st = requete("GET", f"{IG}/{cid}", jeton, params={"fields": "status_code,status"})
            if st.get("status_code") == "FINISHED":
                break
            if st.get("status_code") in ("ERROR", "EXPIRED"):
                raise Erreur(f"Instagram a refusé la vidéo : {st.get('status')}")
            time.sleep(10)
        else:
            raise Erreur("Instagram traite encore la vidéo après 10 min.")
        attente = (quand - maintenant()).total_seconds()
        if attente > 0:
            print(f"  prête, j'attends {int(attente // 60)} min.")
            time.sleep(attente)
            post = deja_en_ligne(v, jeton)      # publiée à la main entre-temps ?
        if not post:
            mid = requete("POST", f"{IG}/{v['compte']}/media_publish", jeton, {"creation_id": cid})["id"]
            post = {"id": mid}
            try:
                post = requete("GET", f"{IG}/{mid}", jeton, params={"fields": "id,permalink"})
            except Erreur:
                pass
        print(f"  en ligne : {post.get('permalink') or post.get('id')}")
    noter(v, post)
    retirer(v)


def a_faire():
    faits = {f["name"][:-5] for f in (lister("etat") or [])}
    vus, choix = set(), []
    for v in sorted(lire("planning.json", {"videos": []})["videos"], key=lambda v: datetime.fromisoformat(v["quand"])):
        if v["id"] in faits or v["page"] in vus:
            continue
        if datetime.fromisoformat(v["quand"]) <= maintenant() + AVANCE:
            vus.add(v["page"])                  # une seule vidéo par page et par passage
            choix.append(v)
    return choix


def lister(dossier):
    try:
        return gh("GET", dossier)
    except Erreur as e:
        if getattr(e, "code", None) == 404:
            return []
        raise


def verifier():
    """Bouton « Run workflow » : contrôle les jetons et le planning, sans rien publier."""
    videos, ok = lire("planning.json", {"videos": []})["videos"], True
    faits = {f["name"][:-5] for f in lister("etat")}
    for page in sorted({v["page"] for v in videos}):
        les = [v for v in videos if v["page"] == page and v["id"] not in faits]
        try:
            compte = next(v["compte"] for v in videos if v["page"] == page)
            nom = requete("GET", f"{IG}/{compte}", jeton_de(page), params={"fields": "username"})["username"]
            print(f"{page} : jeton OK (@{nom}), {len(les)} vidéos en attente")
            for v in les:
                req = urllib.request.Request(v["url"], method="HEAD")
                try:
                    with urllib.request.urlopen(req, timeout=30) as r:
                        etat = "vidéo OK" if r.status == 200 else f"HTTP {r.status}"
                except OSError as e:
                    etat, ok = f"VIDÉO INTROUVABLE ({e})", False
                print(f"  {v['quand']}  {v['id']}  {etat}")
        except Erreur as e:
            print(f"{page} : PROBLÈME – {e}")
            ok = False
    if not videos:
        print("Le planning est vide : lance « python3 publier.py programmer » sur le Mac.")
        ok = False
    return ok


def main():
    if "--verifier" in sys.argv:
        sys.exit(0 if verifier() else 1)
    ok = True
    for v in a_faire():
        try:
            publier(v)
        except Erreur as e:
            print(f"  ÉCHEC – {e}")
            ok = False
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
