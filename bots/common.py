import os, json, time, datetime
import requests

# Gemini models are tried in this order. If one is slow, busy or missing,
# the next one is used automatically.
MODELS = ["gemini-flash-latest", "gemini-flash-lite-latest", "gemini-2.5-flash"]
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
_dead = set()
_last_call = [0.0]


class GeminiBusy(Exception):
    pass


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def ask_json(prompt, deadline=None, timeout=70):
    """Ask Gemini and return parsed JSON. Retries, falls back to other
    models, and gives up (GeminiBusy) when out of time or options."""
    key = os.environ.get("GEMINI_API_KEY", "")
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json"}}
    last = "no model available"
    for model in MODELS:
        if model in _dead:
            continue
        for attempt in range(2):
            if deadline and time.time() > deadline:
                raise GeminiBusy("out of time")
            gap = 3 - (time.time() - _last_call[0])
            if gap > 0:
                time.sleep(gap)
            _last_call[0] = time.time()
            try:
                r = requests.post(GEMINI_URL.format(model),
                                  headers={"x-goog-api-key": key},
                                  json=body, timeout=timeout)
            except (requests.exceptions.Timeout,
                    requests.exceptions.ConnectionError) as e:
                last = model + ": " + type(e).__name__
                print("  Gemini problem -", last)
                continue
            code = r.status_code
            if code == 429:
                last = model + ": 429 too many requests"
                print("  Gemini problem -", last)
                time.sleep(min(30, 10 * (attempt + 1)))
                continue
            if code == 404:
                _dead.add(model)
                last = model + ": 404 model not found"
                print("  Gemini problem -", last)
                break
            if code >= 500:
                last = model + ": HTTP " + str(code)
                print("  Gemini problem -", last)
                time.sleep(5)
                continue
            if code >= 400:
                last = model + ": HTTP " + str(code) + " " + r.text[:150]
                print("  Gemini problem -", last)
                break
            try:
                text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                return json.loads(text)
            except (KeyError, IndexError, ValueError, TypeError):
                last = model + ": unreadable answer"
                print("  Gemini problem -", last)
                continue
    raise GeminiBusy(last)


def tavily(path, body, tries=3, timeout=60):
    headers = {"Authorization": "Bearer " + os.environ.get("TAVILY_API_KEY", "")}
    for i in range(tries):
        try:
            r = requests.post("https://api.tavily.com/" + path, headers=headers,
                              json=body, timeout=timeout)
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
            if i < tries - 1:
                time.sleep(5 * (i + 1))
                continue
            raise
        if r.status_code in (429, 500, 502, 503) and i < tries - 1:
            time.sleep(10 * (i + 1))
            continue
        r.raise_for_status()
        return r.json()


def firestore_client():
    import firebase_admin
    from firebase_admin import credentials, firestore
    if not firebase_admin._apps:
        cred = credentials.Certificate(json.loads(os.environ["FIREBASE_SERVICE_ACCOUNT"]))
        firebase_admin.initialize_app(cred)
    return firestore.client()
