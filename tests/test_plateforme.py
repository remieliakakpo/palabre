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
    if bonus:  # les quotas sont testés à part
        from web import db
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
    assert m["title"].startswith("Réunion de chantier")  # titre trouvé automatiquement
    assert not list((env["data"] / "uploads").glob(f"{mid}_*"))  # l'audio d'origine est supprimé
    assert db.q("SELECT * FROM action_items WHERE meeting_id=?", (mid,))
    for tab in ("rapport", "ia", "transcription", "flux", "notes", "liees"):
        assert c.get(f"/reunions/{mid}?onglet={tab}").status_code == 200
    for path in ("/reunions", "/reunions?vue=resumes", "/recherche?q=dalle", "/recherche", "/partages", "/archive",
                 "/actions", "/espaces", "/chat", "/invites", "/invites?onglet=explorer", "/invites?onglet=equipe",
                 "/flux", "/flux?modeles=1&integration=Slack", "/rapports", "/rapports?nb=4", "/outils",
                 "/parrainage", "/enregistrer", "/tarifs"):
        assert c.get(path).status_code == 200, path
    for tab in ("profil", "extension", "integrations", "equipe", "facturation", "donnees"):
        assert c.get(f"/parametres?onglet={tab}").status_code == 200
    assert "dalle" in c.get("/recherche?q=dalle").text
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
    r = c.post("/espaces", data={"name": "Chantier Cocody", "icon": "🏗", "members": "koffi@test.ci", "auto_rule": "chantier",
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
