"""FCM HTTP v1 sender for the dedicated parish account. Never log secrets."""
import argparse
import base64
import json
import os
import subprocess
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

PROJECT = "parafia-metz-app-test"
SENDER_PROJECT = "parafia-metz-notifications"
SENDER = "parish-push-sender@parafia-metz-notifications.iam.gserviceaccount.com"
CATEGORIES = ("announcements", "mass", "events", "faith")
LANGUAGES = ("pl", "fr")


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def post(url, body, headers, stage):
    try:
        with urlopen(Request(url, data=body, headers=headers), timeout=30) as response:
            return json.load(response)
    except HTTPError as exc:
        # Never echo HTTP response bodies or headers: they can contain identifiers.
        print(f"{stage} failed: HTTP {exc.code}")
        raise SystemExit(1) from None


def authorize():
    credentials = json.loads(os.environ.pop("FCM_SERVICE_ACCOUNT_JSON"))
    if (credentials.get("type") != "service_account"
            or credentials.get("project_id") != SENDER_PROJECT
            or credentials.get("client_email") != SENDER):
        raise ValueError("Unexpected service account")
    now = int(time.time())
    header = b64(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
    claims = b64(json.dumps({
        "iss": SENDER, "scope": "https://www.googleapis.com/auth/firebase.messaging",
        "aud": "https://oauth2.googleapis.com/token", "iat": now, "exp": now + 600
    }).encode())
    unsigned = (header + "." + claims).encode()
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "key.pem")
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write(credentials["private_key"])
        signature = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", path], input=unsigned,
            capture_output=True, check=True
        ).stdout
    assertion = unsigned.decode() + "." + b64(signature)
    return post("https://oauth2.googleapis.com/token", urlencode({
        "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
        "assertion": assertion
    }).encode(), {"Content-Type": "application/x-www-form-urlencoded"}, "OAuth")["access_token"]


def send(token, message, validate_only=True):
    return post(f"https://fcm.googleapis.com/v1/projects/{PROJECT}/messages:send",
                json.dumps({"validate_only": validate_only, "message": message}).encode(),
                {"Content-Type": "application/json", "Authorization": "Bearer " + token},
                "FCM")


def test_device(category, lang, deliver):
    device = os.environ.pop("FCM_TEST_DEVICE_TOKEN", "").strip()
    if not device:
        raise ValueError("Missing test device token")
    title = "Parafia Metz – Test"
    body = {
        "pl": "Test automatycznych powiadomień. Kliknij, aby otworzyć właściwą zakładkę.",
        "fr": "Test des notifications automatiques. Touchez pour ouvrir la rubrique correspondante."
    }[lang]
    message = {"token": device, "notification": {"title": title, "body": body},
               "data": {"category": category}, "android": {"ttl": "300s"}}
    token = authorize()
    send(token, message, validate_only=not deliver)
    print(f"FCM {'accepted test delivery' if deliver else 'validated without delivery'}: {category}/{lang}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--category", choices=CATEGORIES, required=True)
    parser.add_argument("--language", choices=LANGUAGES, required=True)
    parser.add_argument("--deliver", action="store_true")
    args = parser.parse_args()
    try:
        test_device(args.category, args.language, args.deliver)
    except Exception as exc:
        print("FCM test failed:", type(exc).__name__)
        raise SystemExit(1) from None
