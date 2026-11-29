"""Tests de bout en bout en mode simulation (aucune clé, aucun appel externe)."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    data = tmp_path_factory.mktemp("data")
    os.environ.update(MOCK_PROVIDERS="1", DATA_DIR=str(data), DATABASE_PATH=str(data / "db.sqlite3"),
                      WHATSAPP_VERIFY_TOKEN="verif", WHATSAPP_APP_SECRET="secret", WHATSAPP_PHONE_NUMBER_ID="123",
                      WHATSAPP_TOKEN="tok", BASE_URL="http://testserver")
    from fastapi.testclient import TestClient
    from web.main import app
    sample = data / "sample.ogg"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=300:duration=5",
                    "-c:a", "libopus", str(sample)], check=True)
    return {"app": app, "data": data, "sample": sample, "TestClient": TestClient}


def client(env, email="awa@test.ci", name="Awa Diallo", bonus=True):
    c = env["TestClient"](env["app"])
    r = c.post("/inscription", data={"name": name, "email": email, "password": "motdepasse1"}, follow_redirects=False)
    if r.status_code != 303:  # déjà inscrit
        c.post("/connexion", data={"email": email, "password": "motdepasse1"})
    from web import db
    db.ex("UPDATE users SET verified_at=1 WHERE email=? AND verified_at IS NULL", (email,))  # testé à part
    if bonus:  # les quotas sont testés à part
        db.ex("UPDATE users SET bonus_meetings=1000, bonus_credits=1000 WHERE email=?", (email,))
    return c


def wait_ready(c, mid, timeout=60):
    end = time.time() + timeout
    while time.time() < end:
        st = c.get(f"/api/reunions/{mid}/etat").json()
        if st["status"] in ("ready", "error"):
            return st
        time.sleep(0.3)
    raise AssertionError("traitement trop long")


def upload(c, env, title=""):
    with env["sample"].open("rb") as fh:
        r = c.post("/reunions/importer", files={"file": ("note.ogg", fh, "audio/ogg")},
                   data={"title": title, "language": "fr"}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return int(r.headers["location"].split("/")[2].split("?")[0])


def test_public_pages(env):
    c = env["TestClient"](env["app"])
    for path in ("/", "/tarifs", "/tarifs?pays=KEN", "/aide", "/connexion", "/inscription", "/sante"):
        assert c.get(path).status_code == 200, path
    assert c.get("/reunions", follow_redirects=False).status_code == 303  # connexion exigée


def test_upload_report_voice_and_pages(env):
    c = client(env)
    mid = upload(c, env)
    st = wait_ready(c, mid)
    assert st["status"] == "ready", st
    from web import db
    m = db.q1("SELECT * FROM meetings WHERE id=?", (mid,))
    assert json.loads(m["report_json"])["decisions"]
    assert Path(m["audio_path"]).exists()  # rapport lu à voix haute
    assert m["title"].startswith("Comité de direction")  # titre trouvé automatiquement
    for _ in range(50):  # l'audio d'origine est supprimé juste après les envois automatiques
        if not list((env["data"] / "uploads").glob(f"{mid}_*")):
            break
        time.sleep(0.1)
    assert not list((env["data"] / "uploads").glob(f"{mid}_*"))
    assert db.q("SELECT * FROM action_items WHERE meeting_id=?", (mid,))
    for tab in ("rapport", "ia", "transcription", "flux", "notes", "liees"):
        assert c.get(f"/reunions/{mid}?onglet={tab}").status_code == 200
    for path in ("/reunions", "/reunions?vue=resumes", "/recherche?q=Dakar", "/recherche", "/partages", "/archive",
                 "/actions", "/espaces", "/chat", "/invites", "/invites?onglet=explorer", "/invites?onglet=equipe",
                 "/flux", "/flux?modeles=1&integration=Slack", "/rapports", "/rapports?nb=4", "/outils",
                 "/parrainage", "/enregistrer", "/tarifs"):
        assert c.get(path).status_code == 200, path
    for tab in ("profil", "extension", "integrations", "equipe", "facturation", "donnees"):
        assert c.get(f"/parametres?onglet={tab}").status_code == 200
    assert "Dakar" in c.get("/recherche?q=Dakar").text
    assert c.get(f"/reunions/{mid}/audio").status_code == 200
    for fmt in ("txt", "md", "srt", "json", "doc"):
        r = c.get(f"/reunions/{mid}/export?format={fmt}")
        assert r.status_code == 200 and len(r.content) > 50, fmt
    csv = c.get("/rapports.csv")
    assert csv.status_code == 200 and "Intervenants" in csv.text


def test_ai_actions_transcript_and_sharing(env):
    c = client(env)
    mid = upload(c, env, "Point hebdo")
    wait_ready(c, mid)
    r = c.post(f"/api/reunions/{mid}/ia", json={"kind": "decisions"})
    assert r.status_code == 200 and "Décisions" in r.json()["content"]
    assert c.post(f"/api/reunions/{mid}/ia", json={"kind": "question", "question": "Qui relance ?"}).status_code == 200
    seg = c.get(f"/api/reunions/{mid}/etat").json()["segments"][0]
    assert c.patch(f"/api/segments/{seg['id']}", json={"mark": "action"}).status_code == 200
    assert c.patch(f"/api/segments/{seg['id']}", json={"comment": "à vérifier"}).status_code == 200
    assert c.post(f"/api/reunions/{mid}/intervenants", json={"old": seg["speaker"], "new": "Awa"}).status_code == 200
    assert c.post(f"/api/reunions/{mid}/etiquettes", json={"label": "Client"}).status_code == 200
    assert c.put(f"/api/reunions/{mid}/note", json={"body": "ma note"}).status_code == 200
    assert c.post(f"/api/reunions/{mid}/commentaires", json={"body": "@koffi@test.ci regarde"}).status_code == 200
    assert c.patch(f"/api/reunions/{mid}", json={"title": "Point hebdo commercial"}).status_code == 200
    r = c.post(f"/api/reunions/{mid}/partage", json={"emails": ["koffi@test.ci"], "mode": "link"})
    link = r.json()["link"]
    # lien public sans compte
    anon = env["TestClient"](env["app"])
    assert anon.get(link.replace("http://testserver", "")).status_code == 200
    # Koffi voit la réunion dans « Partagé avec moi », mais ne peut pas la supprimer
    k = client(env, "koffi@test.ci", "Koffi Mensah")
    assert "Point hebdo commercial" in k.get("/partages").text
    assert k.delete(f"/api/reunions/{mid}").status_code == 403
    assert k.get(f"/reunions/{mid}").status_code == 200
    # un inconnu ne voit rien
    z = client(env, "zoe@test.ci", "Zoé")
    assert z.get(f"/api/reunions/{mid}/etat").status_code == 404
    assert c.post(f"/api/reunions/{mid}/courriel", json={"to": ["moi"]}).status_code == 200
    assert c.patch(f"/api/reunions/{mid}", json={"archived": True}).status_code == 200
    assert "Point hebdo commercial" in c.get("/archive").text


def test_quota_free_plan(env):
    c = client(env, "quota@test.ci", "Quota", bonus=False)
    from web import db
    uid = db.q1("SELECT id FROM users WHERE email='quota@test.ci'")["id"]
    db.ex("INSERT OR REPLACE INTO usage (user_id, month, meetings, ai_credits) VALUES (?, ?, 10, 5)", (uid, db.month_key()))
    r = c.post("/api/direct/demarrer", json={"title": "x"})
    assert r.status_code == 402 and r.json()["upgrade"]


def test_live_recording_and_bot(env):
    c = client(env)
    r = c.post("/api/direct/demarrer", json={"title": "Réunion sur place"})
    mid = r.json()["id"]
    with env["sample"].open("rb") as fh:
        assert c.post(f"/api/direct/{mid}/morceau", files={"file": ("m.webm", fh, "audio/webm")},
                      data={"offset": "0"}).status_code == 200
    assert c.post(f"/api/direct/{mid}/sous-titres", json={"lines": [{"speaker": "Awa", "t": 20, "text": "On valide le budget."}]}).json()["added"] == 1
    time.sleep(1.5)
    assert len(c.get(f"/api/reunions/{mid}/etat").json()["segments"]) >= 2
    assert c.post(f"/api/direct/{mid}/terminer").status_code == 200
    assert wait_ready(c, mid)["status"] == "ready"
    r = c.post("/api/robot", json={"meeting_url": "https://meet.google.com/abc-defg-hij"})
    assert r.status_code == 200
    assert wait_ready(c, r.json()["id"])["status"] == "ready"


def test_spaces_chat_prompts_workflows(env):
    c = client(env)
    r = c.post("/espaces", data={"name": "Chantier Cocody", "icon": "🏗", "members": "koffi@test.ci", "auto_rule": "comité",
                                 "can_add": "on"}, follow_redirects=False)
    sid = int(r.headers["location"].split("/")[-1])
    wf = c.post("/flux", data={"name": "Courriel", "template": "mail_moi"}, follow_redirects=False)
    wid = int(wf.headers["location"].split("/")[-1])
    assert c.get(f"/flux/{wid}").status_code == 200
    mid = upload(c, env)
    wait_ready(c, mid)
    time.sleep(0.5)
    from web import db
    assert db.q1("SELECT 1 FROM space_meetings WHERE space_id=? AND meeting_id=?", (sid, mid))  # rangement auto
    assert db.q1("SELECT status FROM workflow_runs WHERE workflow_id=? AND meeting_id=?", (wid, mid))["status"] == "ok"
    assert c.get(f"/espaces/{sid}").status_code == 200
    k = client(env, "koffi@test.ci", "Koffi Mensah")
    assert k.get(f"/espaces/{sid}").status_code == 200  # membre invité
    chat = c.post("/api/chat", json={"meeting_ids": [mid]}).json()["id"]
    assert c.post(f"/api/chat/{chat}/messages", json={"body": "Qu'a-t-on décidé ?"}).status_code == 200
    assert c.get(f"/chat/{chat}").status_code == 200
    assert c.post("/invites", data={"title": "Budget", "prompt": "Liste les montants.", "group_name": "Finance"},
                  follow_redirects=False).status_code == 303
    pid = db.q1("SELECT id FROM prompts WHERE title='Budget'")["id"]
    assert c.post(f"/api/reunions/{mid}/ia", json={"kind": "custom", "prompt_id": pid}).status_code == 200
    assert c.post("/api/invites/ameliorer", json={"idea": "les risques"}).status_code == 200
    assert c.post("/api/outils/texte", json={"text": "Réunion. On décide. Koffi relance.", "task": "actions"}).status_code == 200


def test_payment_simulation_and_referral(env):
    c = client(env, "pay@test.ci", "Payeur", bonus=False)
    r = c.post("/paiement", data={"plan": "team", "period": "year", "country": "SEN", "provider": "pawapay", "seats": 3},
               follow_redirects=False)
    assert r.status_code == 303 and "/paiement/simulation" in r.headers["location"]
    ref = r.headers["location"].split("ref=")[1]
    assert c.get(f"/paiement/simulation?ref={ref}").status_code == 200
    c.post("/paiement/simulation", data={"ref": ref})
    from web import billing, db
    u = db.q1("SELECT * FROM users WHERE email='pay@test.ci'")
    assert billing.effective_plan(u) == "team" and u["team_id"]
    p = db.q1("SELECT * FROM payments WHERE reference=?", (ref,))
    assert p["currency"] == "XOF" and p["amount"] > 0 and p["status"] == "paid"
    # parrainage : +5 réunions au parrain
    code = u["referral_code"]
    n = env["TestClient"](env["app"])
    n.post("/inscription", data={"name": "Filleul", "email": "filleul@test.ci", "password": "motdepasse1", "ref": code})
    assert db.q1("SELECT bonus_meetings FROM users WHERE id=?", (u["id"],))["bonus_meetings"] == 5


def _signed(body: bytes) -> dict:
    return {"X-Hub-Signature-256": "sha256=" + hmac.new(b"secret", body, hashlib.sha256).hexdigest(),
            "Content-Type": "application/json"}


def test_whatsapp_linked_number_creates_meeting(env):
    c = client(env, "wa@test.ci", "Moussa Keita")
    c.post("/parametres/profil", data={"name": "Moussa Keita", "language": "fr", "voice": "male", "phone": "+225 0700000001"})
    from web import db, routes_hooks
    sent = []

    def handler(req: httpx.Request) -> httpx.Response:
        url = str(req.url)
        if req.method == "GET" and "lookaside" in url:
            return httpx.Response(200, content=env["sample"].read_bytes())
        if req.method == "GET" and url.endswith("/MEDIA9"):
            return httpx.Response(200, json={"url": "https://lookaside.example/MEDIA9"})
        if url.endswith("/123/media"):
            return httpx.Response(200, json={"id": "UP"})
        if url.endswith("/123/messages"):
            sent.append(json.loads(req.content))
            return httpx.Response(200, json={})
        return httpx.Response(404)
    routes_hooks.wa.http = httpx.Client(transport=httpx.MockTransport(handler))
    t = env["TestClient"](env["app"])
    assert t.get("/webhook", params={"hub.mode": "subscribe", "hub.verify_token": "verif", "hub.challenge": "42"}).text == "42"
    body = json.dumps({"entry": [{"changes": [{"value": {"messages": [
        {"from": "2250700000001", "id": "wamid.X1", "type": "voice", "voice": {"id": "MEDIA9", "mime_type": "audio/ogg"}}]}}]}]}).encode()
    assert t.post("/webhook", content=body, headers=_signed(body)).status_code == 200
    m = db.q1("SELECT * FROM meetings WHERE platform='whatsapp' AND user_id=(SELECT id FROM users WHERE email='wa@test.ci')")
    assert m and m["status"] == "ready"
    # le prototype de bot reste en place pour les numéros inconnus
    body = json.dumps({"entry": [{"changes": [{"value": {"messages": [
        {"from": "2219999", "id": "wamid.X2", "type": "text", "text": {"body": "aide"}}]}}]}]}).encode()
    assert t.post("/webhook", content=body, headers=_signed(body)).status_code == 200
    assert any("Comment ça marche" in (s.get("text") or {}).get("body", "") for s in sent)
    bad = t.post("/webhook", content=body, headers={"X-Hub-Signature-256": "sha256=00", "Content-Type": "application/json"})
    assert bad.status_code == 401


def test_extension_token_auth(env):
    c = client(env)
    from web import db
    token = db.q1("SELECT api_token FROM users WHERE email='awa@test.ci'")["api_token"]
    t = env["TestClient"](env["app"])
    assert t.get("/api/moi", headers={"Authorization": f"Bearer {token}"}).json()["email"] == "awa@test.ci"
    assert t.get("/api/moi", headers={"Authorization": "Bearer faux"}).status_code == 401


def test_english_interface(env):
    c = client(env)
    c.get("/lang/en")
    assert "Meetings" in c.get("/reunions").text


def test_login_returns_to_exact_page(env):
    c = env["TestClient"](env["app"])
    r = c.get("/parametres?onglet=extension", follow_redirects=False)
    assert r.status_code == 303 and "suite=%2Fparametres%3Fonglet%3Dextension" in r.headers["location"]
    client(env, email="retour@test.ci")
    c2 = env["TestClient"](env["app"])
    r = c2.post("/connexion", data={"email": "retour@test.ci", "password": "motdepasse1",
                                     "suite": "/parametres?onglet=extension"}, follow_redirects=False)
    assert r.headers["location"] == "/parametres?onglet=extension"
    assert c2.get("/reunions", follow_redirects=False).status_code == 200  # la session tient d'une page à l'autre


def test_session_survives_new_instance(env):
    """Sur Vercel, une requête peut tomber sur une instance qui n'a pas le compte : la session doit tenir."""
    from web import db
    c = client(env, email="vercel@test.ci", name="Kofi Mensah")
    db.ex("DELETE FROM users WHERE email=?", ("vercel@test.ci",))  # simule une autre instance, base vide
    r = c.get("/reunions", follow_redirects=False)
    assert r.status_code == 200 and "Kofi Mensah" in r.text
    assert c.get("/parametres", follow_redirects=False).status_code == 200
    # un autre compte qui a pris le même numéro sur cette instance ne doit jamais être servi à sa place
    uid = db.q1("SELECT id FROM users WHERE email=?", ("vercel@test.ci",))["id"]
    db.ex("DELETE FROM users WHERE id=?", (uid,))
    db.ex("INSERT INTO users (id, email, name, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
          (uid, "intrus@test.ci", "Intrus", "x$y$z", db.now()))
    r = c.get("/reunions", follow_redirects=False)
    assert r.status_code == 200 and "Kofi Mensah" in r.text and "Intrus" not in r.text


def test_exports_pdf_chat_and_email_report(env):
    c = client(env, "export@test.ci", "Fatou Diop")
    mid = upload(c, env)
    assert wait_ready(c, mid)["status"] == "ready"
    from web import db
    rep = json.loads(db.q1("SELECT report_json FROM meetings WHERE id=?", (mid,))["report_json"])
    assert [t["title"] for t in rep["topics"]][:2] == ["Résultats du trimestre", "Ouverture du bureau de Dakar"]
    page = c.get(f"/reunions/{mid}").text
    assert "Sujets abordés" in page and "Voix féminine" in page and "Voix masculine" in page
    pdf = c.get(f"/reunions/{mid}/export?format=pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF") and "pdf" in pdf.headers["content-disposition"]
    assert "Sujets abordés" in c.get(f"/reunions/{mid}/export?format=doc").text
    # Rapport envoyé automatiquement par e-mail (activé par défaut), PDF joint
    outbox = env["data"] / "outbox"
    mails = [p.read_text() for p in outbox.glob("*.txt")] if outbox.exists() else []
    assert any("To: export@test.ci" in m and "Attachments:" in m and ".pdf" in m for m in mails)
    # Désactivation dans les paramètres
    c.post("/parametres/profil", data={"name": "Fatou Diop", "language": "fr", "voice": "female", "phone": "",
                                        "email_report_to": "dg@test.ci"})
    prefs = json.loads(db.q1("SELECT settings_json FROM users WHERE email='export@test.ci'")["settings_json"])
    assert prefs["email_report"] is False and prefs["email_report_to"] == "dg@test.ci"
    # Export du fil de discussion de l'Assistant IA
    chat = c.post("/api/chat", json={"meeting_ids": [mid]}).json()["id"]
    c.post(f"/api/chat/{chat}/messages", json={"body": "Qu'a-t-on décidé ?"})
    assert "Exporter la discussion" in c.get(f"/chat/{chat}").text
    assert c.get(f"/chat/{chat}/export?format=pdf").content.startswith(b"%PDF")
    txt = c.get(f"/chat/{chat}/export?format=txt").text
    assert "Qu'a-t-on décidé ?" in txt and "Assistant IA" in txt
    assert "<h1>" in c.get(f"/chat/{chat}/export?format=doc").text
    other = client(env, "autre@test.ci", "Autre")
    assert other.get(f"/chat/{chat}/export?format=txt").status_code == 404


def test_menu_dashboard_and_agenda(env):
    c = client(env, "agenda@test.ci", "Serge Bamba")
    home = c.get("/accueil")
    assert home.status_code == 200
    for label in ("Accueil", "Mes réunions", "Agenda", "Actions à suivre", "Espaces", "Partagé avec moi", "Assistant IA",
                  "Modèles de compte rendu", "Automatisations", "Intégrations", "Statistiques", "Paramètres",
                  "Forfait et paiement", "Aide", "Rechercher partout"):
        assert label in home.text, label
    assert c.get("/", follow_redirects=False).headers["location"] == "/accueil"
    when = int((time.time() + 2 * 3600) * 1000)
    r = c.post("/agenda", data={"meeting_url": "https://zoom.us/j/123", "title": "Comité mensuel", "when_ts": str(when)},
               follow_redirects=False)
    assert r.status_code == 303
    from web import db
    m = db.q1("SELECT * FROM meetings WHERE title='Comité mensuel'")
    assert m["status"] == "scheduled" and abs(m["scheduled_at"] - when / 1000) < 1
    assert "Comité mensuel" in c.get("/agenda").text and "Comité mensuel" in c.get("/accueil").text
    assert "Comité mensuel" not in c.get("/reunions").text  # pas dans la liste avant d'avoir eu lieu
    # Date passée refusée, puis annulation
    c.post("/agenda", data={"meeting_url": "https://zoom.us/j/9", "title": "Trop tard", "when_ts": "1000"})
    assert not db.q1("SELECT 1 FROM meetings WHERE title='Trop tard'")
    c.post(f"/agenda/{m['id']}/annuler")
    assert not db.q1("SELECT 1 FROM meetings WHERE id=?", (m["id"],))
    # Badge des actions ouvertes dans le menu
    mid = upload(c, env)
    wait_ready(c, mid)
    assert '<span class="badge">3</span>' in c.get("/accueil").text


def test_free_plan_protection(env):
    import re
    from web import db
    tc = env["TestClient"]
    # Adresse jetable refusée
    c = tc(env["app"])
    r = c.post("/inscription", data={"name": "X", "email": "x@yopmail.com", "password": "motdepasse1"})
    assert "temporaires" in r.text and not db.q1("SELECT 1 FROM users WHERE email='x@yopmail.com'")
    # Inscription : le forfait gratuit attend le code
    dev = "a" * 32 + "." + "b" * 64
    r = c.post("/inscription", data={"name": "Jacques Kouassi", "email": "jk@entreprise.ci", "password": "motdepasse1",
                                     "fp": dev}, follow_redirects=False)
    assert r.headers["location"].startswith("/verifier")
    page = c.get("/verifier").text
    assert "Activez votre forfait gratuit" in page and "WhatsApp" in page
    with env["sample"].open("rb") as fh:  # aucune réunion avant l'activation
        r = c.post("/reunions/importer", files={"file": ("n.ogg", fh, "audio/ogg")}, data={"language": "fr"},
                   follow_redirects=False)
    assert r.headers["location"] == "/verifier"
    # Code par WhatsApp (affiché en mode démonstration)
    r = c.post("/verifier/envoyer", data={"channel": "whatsapp", "phone": "+225 07 11 22 33 44"})
    code = re.search(r"votre code est (\d{6})", r.text).group(1)
    assert "Code incorrect" in c.post("/verifier/code", data={"code": "000000" if code != "000000" else "111111"}).text
    r = c.post("/verifier/code", data={"code": code}, follow_redirects=False)
    assert r.headers["location"].startswith("/accueil")
    u = db.q1("SELECT * FROM users WHERE email='jk@entreprise.ci'")
    assert u["verified_at"] and u["verify_target"] == "2250711223344" and u["phone"] == "2250711223344"
    mid = upload(c, env)
    assert wait_ready(c, mid)["status"] == "ready"
    # Même numéro sur un autre compte : refusé ; e-mail : accepté
    c2 = tc(env["app"])
    c2.post("/inscription", data={"name": "Fatou", "email": "fd@entreprise.ci", "password": "motdepasse1", "fp": ""})
    r = c2.post("/verifier/envoyer", data={"channel": "whatsapp", "phone": "225 07 11 22 33 44"})
    assert "déjà servi" in r.text
    r = c2.post("/verifier/envoyer", data={"channel": "email"})
    code = re.search(r"votre code est (\d{6})", r.text).group(1)
    assert any("fd@entreprise.ci" in p.read_text() and code in p.read_text() for p in (env["data"] / "outbox").glob("*.txt"))
    c2.post("/verifier/code", data={"code": code})
    assert db.q1("SELECT verify_channel FROM users WHERE email='fd@entreprise.ci'")["verify_channel"] == "email"
    # Même appareil : le forfait gratuit est refusé, le payant reste possible
    c3 = tc(env["app"])
    c3.post("/inscription", data={"name": "Serge", "email": "sb@entreprise.ci", "password": "motdepasse1", "fp": dev})
    u3 = db.q1("SELECT * FROM users WHERE email='sb@entreprise.ci'")
    assert u3["free_blocked"] == 1
    assert "existe déjà sur cet appareil" in c3.get("/verifier").text
    assert "existe déjà sur cet appareil" in c3.post("/verifier/envoyer", data={"channel": "email"}).text
    db.ex("UPDATE users SET plan='pro', plan_until=? WHERE id=?", (time.time() + 86400 * 30, u3["id"]))
    mid = upload(c3, env)
    assert wait_ready(c3, mid)["status"] == "ready"
    # Trop d'essais
    c4 = tc(env["app"])
    c4.post("/inscription", data={"name": "Awa", "email": "awa2@entreprise.ci", "password": "motdepasse1"})
    c4.post("/verifier/envoyer", data={"channel": "email"})
    for _ in range(5):
        c4.post("/verifier/code", data={"code": "999999"})
    import html
    assert "Trop d'essais" in html.unescape(c4.post("/verifier/code", data={"code": "999999"}).text)
