"""Web Push notifications for the Hermes web app (iPhone Home Screen app, Safari on the Mac).

The desktop app calls ``PushNotifier.send(title, body)`` when something worth knowing happens
(focus session or break over, evening review, Hermes replied). Each browser that turned on
notifications has a subscription stored in ``push_subs.json``. The message is encrypted for that
browser and handed to its push service (Apple, Google or Mozilla), which delivers it.

Keys: a VAPID key pair is created once in the config folder (``vapid_private.pem``). The public
half goes to the browser when it subscribes, so push services can check the sender.
"""
from __future__ import annotations

import base64
import json
import sys
import threading
from pathlib import Path

# Push services want a contact in the signed sender claims. This is a placeholder on purpose:
# your own email is never sent to Apple/Google.
CONTACT = "mailto:hermes-app@example.com"


def available() -> bool:
    try:
        import pywebpush  # noqa: F401
        import py_vapid  # noqa: F401
        return True
    except ImportError:
        return False


class PushNotifier:
    def __init__(self, config_dir: Path):
        self.dir = Path(config_dir)
        self.key_file = self.dir / "vapid_private.pem"
        self.subs_file = self.dir / "push_subs.json"
        self.lock = threading.Lock()
        self.ok = available()
        self.public_key = self._load_keys() if self.ok else ""

    # ---- keys
    def _load_keys(self) -> str:
        from cryptography.hazmat.primitives import serialization
        from py_vapid import Vapid
        self.dir.mkdir(parents=True, exist_ok=True)
        if self.key_file.exists():
            v = Vapid.from_file(str(self.key_file))
        else:
            v = Vapid()
            v.generate_keys()
            v.save_key(str(self.key_file))
        raw = v.public_key.public_bytes(serialization.Encoding.X962,
                                        serialization.PublicFormat.UncompressedPoint)
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    # ---- subscriptions
    def subscriptions(self) -> list[dict]:
        try:
            subs = json.loads(self.subs_file.read_text(encoding="utf-8"))
            return subs if isinstance(subs, list) else []
        except (OSError, ValueError):
            return []

    def _save(self, subs):
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.subs_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(subs, indent=1), encoding="utf-8")
        tmp.replace(self.subs_file)

    @staticmethod
    def _valid(sub) -> bool:
        return (isinstance(sub, dict) and str(sub.get("endpoint", "")).startswith("https://")
                and isinstance(sub.get("keys"), dict)
                and all(isinstance(sub["keys"].get(k), str) for k in ("p256dh", "auth")))

    def subscribe(self, sub: dict, device: str = "") -> int:
        if not self._valid(sub):
            raise ValueError("Not a push subscription")
        clean = {"endpoint": sub["endpoint"][:1000],
                 "keys": {"p256dh": sub["keys"]["p256dh"][:200], "auth": sub["keys"]["auth"][:100]},
                 "device": str(device)[:80]}
        with self.lock:
            subs = [s for s in self.subscriptions() if s.get("endpoint") != clean["endpoint"]][-19:]
            subs.append(clean)
            self._save(subs)
            return len(subs)

    def unsubscribe(self, endpoint: str) -> int:
        with self.lock:
            subs = [s for s in self.subscriptions() if s.get("endpoint") != endpoint]
            self._save(subs)
            return len(subs)

    def has(self, endpoint: str) -> bool:
        return any(s.get("endpoint") == endpoint for s in self.subscriptions())

    # ---- sending
    def send(self, title: str, body: str, tag: str = "hermes", url: str = "/", only: str | None = None):
        """Send in the background; never blocks or raises into the GUI."""
        if not self.ok:
            return
        subs = [s for s in self.subscriptions() if only is None or s.get("endpoint") == only]
        if not subs:
            return
        payload = json.dumps({"title": title[:120], "body": body[:300], "tag": tag, "url": url})
        threading.Thread(target=self._send_all, args=(subs, payload), daemon=True).start()

    def _send_all(self, subs, payload):
        from pywebpush import WebPushException, webpush
        gone = []
        for s in subs:
            try:
                webpush({"endpoint": s["endpoint"], "keys": s["keys"]}, data=payload,
                        vapid_private_key=str(self.key_file), vapid_claims={"sub": CONTACT},
                        ttl=3600, timeout=10)
            except WebPushException as e:
                code = getattr(e.response, "status_code", None)
                if code in (404, 410):  # the browser dropped this subscription
                    gone.append(s["endpoint"])
                else:
                    print(f"[push] {code}: {str(e)[:200]}", file=sys.stderr)
            except Exception as e:  # noqa - network trouble etc.
                print(f"[push] {e!r}"[:300], file=sys.stderr)
        for ep in gone:
            self.unsubscribe(ep)
