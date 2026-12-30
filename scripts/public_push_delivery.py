"""Deliver public notifications after changed content is visible on the live site."""
import argparse
import datetime as dt
import json
import os
import subprocess
import time
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo
from public_push_preview import FILES, COPY, load, plan, self_test as preview_test
from fcm_send import authorize, send

SITE = "https://parafiametz.fr/"


def messages_for_mode(messages, mode, device=None):
    if mode == "live":
        return [dict(m, android={"ttl": "3600s"}) for m in messages]
    if mode == "test":
        if not device:
            raise ValueError("Missing test device token")
        return [{"token": device,
                 "notification": {"title": "[TEST] " + m["notification"]["title"],
                                  "body": m["notification"]["body"]},
                 "data": m["data"], "android": {"ttl": "300s"}}
                for m in messages if m["topic"].endswith("_pl_v1")]
    return []


def current_main():
    subprocess.run(["git", "fetch", "--quiet", "--no-tags", "origin", "refs/heads/main"],
                   check=True, timeout=30, capture_output=True)
    return subprocess.check_output(["git", "rev-parse", "FETCH_HEAD"], text=True).strip()


def live_json(path, revision):
    url = SITE + path + "?push_revision=" + revision
    request = Request(url, headers={"Cache-Control": "no-cache", "Accept": "application/json"})
    with urlopen(request, timeout=12) as response:
        if not response.geturl().startswith(SITE):
            raise ValueError("Unexpected content host")
        return json.load(response)


def wait_for_publication(categories, expected, revision):
    deadline = time.monotonic() + 180
    while True:
        latest = current_main()
        if any(load(latest, FILES[k]) != expected[k] for k in categories):
            print("A newer content revision exists. Skipping stale notification.")
            return False
        try:
            if all(live_json(FILES[k], revision) == expected[k] for k in categories):
                print("Published website content matches the triggering commit.")
                return True
        except (OSError, ValueError):
            pass
        if time.monotonic() >= deadline:
            raise RuntimeError("Live content is not yet verified; no notification sent")
        time.sleep(12)


def run(before, after, mode):
    if os.environ.get("GITHUB_RUN_ATTEMPT") != "1":
        print("Skipping repeated workflow attempt to avoid duplicate delivery.")
        return
    now = dt.datetime.now(ZoneInfo("Europe/Paris"))
    old = {k: load(before, p) for k, p in FILES.items()}
    new = {k: load(after, p) for k, p in FILES.items()}
    planned = plan(old, new, now)
    print("Planned topics:", ", ".join(m["topic"] for m in planned) or "none")
    if mode not in ("test", "live"):
        print("Delivery disabled; preview only.")
        return
    if not planned:
        return
    categories = sorted({m["data"]["category"] for m in planned})
    if not wait_for_publication(categories, new, after):
        return
    # Recheck both the effective Sunday and the latest revision after waiting.
    if plan(old, new, dt.datetime.now(ZoneInfo("Europe/Paris"))) != planned:
        print("Effective content changed during publication; skipping.")
        return
    latest = current_main()
    if any(load(latest, FILES[k]) != new[k] for k in categories):
        print("A newer content revision exists. Skipping stale notification.")
        return
    device = os.environ.pop("FCM_TEST_DEVICE_TOKEN", "").strip()
    messages = messages_for_mode(planned, mode, device)
    token = authorize()
    # Validate all messages before attempting any real delivery.
    for message in messages:
        send(token, message, validate_only=True)
    for message in messages:
        # Deliberately do not retry an uncertain HTTP response; duplicates are worse.
        send(token, message, validate_only=False)
        label = message.get("topic", "test device")
        print("FCM accepted:", label, message["data"]["category"])


def self_test():
    preview_test()
    planned = [{"topic": f"parish_mass_{lang}_v1",
                "notification": {"title": COPY["mass"][lang][0], "body": COPY["mass"][lang][1]},
                "data": {"category": "mass"}} for lang in ("pl", "fr")]
    assert messages_for_mode(planned, "off") == []
    assert len(messages_for_mode(planned, "live")) == 2
    assert all("topic" in m and "token" not in m for m in messages_for_mode(planned, "live"))
    test = messages_for_mode(planned, "test", "fake-token")
    assert len(test) == 1 and test[0]["token"] == "fake-token"
    assert "topic" not in test[0] and test[0]["notification"]["title"].startswith("[TEST]")
    try:
        messages_for_mode(planned, "test")
    except ValueError:
        pass
    else:
        raise AssertionError("Missing token must fail")
    print("Delivery mode checks passed.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--before")
    parser.add_argument("--after")
    parser.add_argument("--mode", default="off")
    args = parser.parse_args()
    try:
        if args.self_test:
            self_test()
        else:
            run(args.before, args.after, args.mode)
    except Exception as exc:
        # No raw response or credential values in logs.
        print("Public push stopped:", type(exc).__name__)
        raise SystemExit(1) from None
