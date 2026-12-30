"""Preview public parish push messages. No network sends or credentials."""
import argparse
import datetime as dt
import json
import re
import subprocess
from zoneinfo import ZoneInfo

FILES = {"announcements": "content/aktualnosci.json",
         "events": "content/wydarzenia.json",
         "mass": "content/strona-glowna.json"}
COPY = {
    "announcements": {"pl": ("Nowe ogłoszenia duszpasterskie", "Sprawdź najnowsze ogłoszenia w aplikacji Parafia Metz."),
                      "fr": ("Nouvelles annonces paroissiales", "Consultez les nouvelles annonces dans l’application Parafia Metz.")},
    "events": {"pl": ("Nowe wydarzenie parafialne", "Sprawdź najnowsze wydarzenia w aplikacji Parafia Metz."),
               "fr": ("Nouvel événement paroissial", "Consultez les nouveaux événements dans l’application Parafia Metz.")},
    "mass": {"pl": ("Aktualizacja informacji o Mszy Świętej", "Sprawdź aktualne informacje o najbliższej Mszy, dojeździe i parkowaniu."),
             "fr": ("Informations sur la prochaine messe", "Consultez les informations actualisées sur la messe, la circulation et le stationnement.")}
}

def load(rev, path):
    if not re.fullmatch(r"[a-fA-F0-9]{40,64}", rev) or set(rev) == {"0"}:
        raise ValueError("A valid previous commit is required; refusing to treat all content as new.")
    return json.loads(subprocess.check_output(["git", "show", f"{rev}:{path}"], text=True))

def parse_date(value):
    try:
        return dt.datetime.strptime(value, "%d/%m/%Y").date()
    except (ValueError, TypeError):
        return None

def published(data, today, events=False):
    result = set()
    for item in data.get("items", []):
        if item.get("published") is not True:
            continue
        start = parse_date(item.get("date"))
        if not start:
            continue
        end = parse_date(item.get("endDate")) or start
        if events and end < today:
            continue
        title = " ".join(str(item.get("title", "")).split())
        if title:
            result.add((start.isoformat(), title))
    return result

def mass_state(data, now):
    today = now.date()
    sunday = today + dt.timedelta(days=(6 - today.weekday()) % 7)
    if sunday == today and (now.hour, now.minute) >= (9, 30):
        sunday += dt.timedelta(days=7)
    season = data.get("sundayMassSeason")
    fallback = data.get("sundayMassReturnSeason")
    fallback = fallback if fallback in ("winter", "summer") else None
    if season in ("winter", "summer"):
        return ("normal", season)
    if season == "cancelled":
        date = parse_date(data.get("sundayMassCancelledDate"))
        if not date or date.weekday() != 6:
            return ("unconfirmed",)
        if date == sunday:
            return ("cancelled", data.get("sundayMassCancellationReasonPl", ""), data.get("sundayMassCancellationReasonFr", ""))
        return ("normal", fallback) if fallback else ("unconfirmed",)
    if season == "notice" and fallback:
        if parse_date(data.get("sundayMassNoticeDate")) == sunday:
            pl = data.get("sundayMassNoticePl", "")
            fr = data.get("sundayMassNoticeFr", "")
            if pl or fr:
                return ("normal", fallback, pl, fr)
        return ("normal", fallback)
    return ("unconfirmed",)

def plan(old, new, now):
    changed = []
    for category in ("announcements", "events"):
        events = category == "events"
        if published(new[category], now.date(), events) - published(old[category], now.date(), events):
            changed.append(category)
    if mass_state(old["mass"], now) != mass_state(new["mass"], now):
        changed.append("mass")
    return [{"topic": f"parish_{category}_{lang}_v1",
             "notification": {"title": COPY[category][lang][0], "body": COPY[category][lang][1]},
             "data": {"category": category}}
            for category in changed for lang in ("pl", "fr")]

def self_test():
    from copy import deepcopy
    now = dt.datetime(2026, 12, 30, 12, tzinfo=ZoneInfo("Europe/Paris"))
    old = {"announcements": {"items": []}, "events": {"items": []}, "mass": {"sundayMassSeason": "winter"}}
    new = deepcopy(old)
    assert plan(old, new, now) == []
    new["announcements"]["items"].append({"title":"Test","date":"30/12/2026","published":False})
    assert plan(old, new, now) == []
    new["announcements"]["items"][0]["published"] = True
    assert [m["topic"] for m in plan(old, new, now)] == ["parish_announcements_pl_v1","parish_announcements_fr_v1"]
    new = deepcopy(old)
    new["events"]["items"].append({"title":"Past","date":"01/12/2026","published":True})
    assert plan(old, new, now) == []
    new["events"]["items"][0]["endDate"] = "04/01/2027"
    assert len(plan(old, new, now)) == 2
    new = deepcopy(old)
    new["mass"].update(sundayMassSeason="notice", sundayMassReturnSeason="winter",
                       sundayMassNoticeDate="03/01/2027", sundayMassNoticePl="Parking zamknięty")
    assert [m["data"]["category"] for m in plan(old, new, now)] == ["mass","mass"]
    new["mass"]["sundayMassNoticeDate"] = "20/12/2026"
    assert plan(old, new, now) == []
    new = deepcopy(old)
    new["mass"]["paragraph1"] = "Unrelated website change"
    assert plan(old, new, now) == []
    print("All public notification preview checks passed.")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--before")
    parser.add_argument("--after")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
    else:
        now = dt.datetime.now(ZoneInfo("Europe/Paris"))
        old = {k: load(args.before, p) for k, p in FILES.items()}
        new = {k: load(args.after, p) for k, p in FILES.items()}
        print(json.dumps(plan(old, new, now), ensure_ascii=False, indent=2))
