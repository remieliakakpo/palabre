"""Client minimal de l'API WhatsApp Business Cloud (Meta Graph API)."""
from __future__ import annotations

import hashlib
import hmac
from pathlib import Path

import httpx

from .config import Settings

TEXT_LIMIT = 4000  # WhatsApp accepte 4096 caractères par message texte


class WhatsAppError(RuntimeError):
    pass


def verify_signature(body: bytes, header: str | None, app_secret: str) -> bool:
    """Vérifie l'en-tête X-Hub-Signature-256 envoyé par Meta."""
    if not app_secret:
        return True  # vérification désactivée (développement uniquement)
    if not header or not header.startswith("sha256="):
        return False
    expected = hmac.new(app_secret.encode(), body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, header.removeprefix("sha256="))


def split_text(text: str, limit: int = TEXT_LIMIT) -> list[str]:
    parts, current = [], ""
    for para in text.split("\n"):
        candidate = f"{current}\n{para}" if current else para
        if len(candidate) <= limit:
            current = candidate
            continue
        if current:
            parts.append(current)
        while len(para) > limit:
            parts.append(para[:limit])
            para = para[limit:]
        current = para
    if current:
        parts.append(current)
    return parts


class WhatsAppClient:
    def __init__(self, s: Settings, http: httpx.Client | None = None):
        self.s = s
        self.base = f"https://graph.facebook.com/{s.graph_api_version}"
        self.http = http or httpx.Client(timeout=120)

    @property
    def _auth(self) -> dict:
        return {"Authorization": f"Bearer {self.s.whatsapp_token}"}

    def _check(self, resp: httpx.Response) -> dict:
        if resp.status_code >= 400:
            raise WhatsAppError(f"WhatsApp {resp.status_code}: {resp.text[:400]}")
        return resp.json() if resp.content else {}

    def download_media(self, media_id: str, dst: Path) -> Path:
        meta = self._check(self.http.get(f"{self.base}/{media_id}", headers=self._auth))
        resp = self.http.get(meta["url"], headers=self._auth, follow_redirects=True)
        if resp.status_code >= 400:
            raise WhatsAppError(f"Téléchargement du média impossible ({resp.status_code})")
        dst.write_bytes(resp.content)
        return dst

    def upload_media(self, path: Path, mime: str = "audio/ogg") -> str:
        with path.open("rb") as fh:
            resp = self.http.post(
                f"{self.base}/{self.s.whatsapp_phone_number_id}/media",
                headers=self._auth,
                data={"messaging_product": "whatsapp", "type": mime},
                files={"file": (path.name, fh, mime)},
            )
        return self._check(resp)["id"]

    def _send(self, payload: dict) -> dict:
        payload = {"messaging_product": "whatsapp", "recipient_type": "individual", **payload}
        resp = self.http.post(
            f"{self.base}/{self.s.whatsapp_phone_number_id}/messages",
            headers=self._auth, json=payload,
        )
        return self._check(resp)

    def send_text(self, to: str, text: str, reply_to: str | None = None) -> None:
        for i, chunk in enumerate(split_text(text)):
            payload = {"to": to, "type": "text", "text": {"body": chunk, "preview_url": False}}
            if reply_to and i == 0:
                payload["context"] = {"message_id": reply_to}
            self._send(payload)

    def send_otp(self, to: str, code: str, template: str, lang: str = "fr") -> None:
        """Code de vérification via un modèle « authentification » approuvé par Meta (bouton « copier le code »)."""
        self._send({"to": to, "type": "template", "template": {
            "name": template, "language": {"code": lang},
            "components": [{"type": "body", "parameters": [{"type": "text", "text": code}]},
                           {"type": "button", "sub_type": "url", "index": "0",
                            "parameters": [{"type": "text", "text": code}]}]}})

    def send_voice(self, to: str, ogg_path: Path) -> None:
        media_id = self.upload_media(ogg_path, "audio/ogg")
        audio_obj = {"id": media_id}
        if self.s.whatsapp_voice_flag:
            try:
                self._send({"to": to, "type": "audio", "audio": {**audio_obj, "voice": True}})
                return
            except WhatsAppError:
                pass  # champ "voice" refusé par ce compte : envoi en audio simple
        self._send({"to": to, "type": "audio", "audio": audio_obj})

    def mark_read(self, message_id: str) -> None:
        try:
            self.http.post(
                f"{self.base}/{self.s.whatsapp_phone_number_id}/messages",
                headers=self._auth,
                json={"messaging_product": "whatsapp", "status": "read", "message_id": message_id},
            )
        except httpx.HTTPError:
            pass
