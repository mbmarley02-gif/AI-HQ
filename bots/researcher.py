import os, time, hashlib, re
from urllib.parse import urlparse
from common import now, ask_json, tavily, firestore_client, GeminiBusy

TOPIC = os.environ.get("TOPIC", "").strip()
MAX_SOURCES = 5      # pages read per run
MAX_CHARS = 10000    # text per page sent to Gemini
BUDGET = 7 * 60      # stop cleanly after 7 minutes
LOW_TRUST = {"youtube.com", "youtu.be", "tiktok.com", "instagram.com",
             "facebook.com", "x.com", "twitter.com", "pinterest.com", "quora.com"}


def norm(t):
    t = t.replace("\u2019", "'").replace("\u2018", "'")
    t = t.replace("\u201c", '"').replace("\u201d", '"')
    return re.sub(r"\s+", " ", t).strip()


def find_pages(topic):
    d = tavily("search", {"query": topic, "max_results": MAX_SOURCES})
    urls = [x["url"] for x in d.get("results", [])
            if urlparse(x["url"]).netloc.lower().replace("www.", "") not in LOW_TRUST]
    if not urls:
        return []
    d = tavily("extract", {"urls": urls})
    return [(x["url"], norm(x.get("raw_content", ""))[:MAX_CHARS])
            for x in d.get("results", [])]


def ask_pages(topic, page, deadline):
    prompt = (
        "You are a research assistant. Topic: " + topic + "\n"
        "From the PAGE TEXT below, pick up to 4 facts useful for this topic. "
        "For each, copy an EXACT quote from the page (max 300 characters) "
        "and write a one-sentence claim. Never invent or edit quotes. "
        'Reply only as JSON: [{"quote": "...", "claim": "..."}]. '
        "If nothing is useful, reply [].\n\nPAGE TEXT:\n" + page
    )
    items = ask_json(prompt, deadline)
    return items if isinstance(items, list) else []


def main():
    if not TOPIC:
        raise SystemExit("No topic given.")
    deadline = time.time() + BUDGET
    db = firestore_client()
    run_id = now().strftime("%Y%m%d-%H%M%S")
    saved = dropped = 0
    fails = 0
    pages = find_pages(TOPIC)
    print("Pages found:", len(pages))
    for url, page in pages:
        if len(page) < 200:
            continue
        try:
            items = ask_pages(TOPIC, page, deadline)
            fails = 0
        except GeminiBusy as e:
            fails += 1
            print("Skipped a page - Gemini:", e)
            if fails >= 2:
                print("Stopping: Gemini is not answering. Run again later.")
                break
            continue
        for it in items:
            if not isinstance(it, dict):
                continue
            quote = norm(str(it.get("quote", "")))
            if not quote or quote not in page:
                dropped += 1
                continue
            key = hashlib.sha1((url + quote).encode()).hexdigest()[:20]
            db.collection("evidence").document(key).set({
                "topic": TOPIC, "run_id": run_id, "url": url,
                "quote": quote, "claim": str(it.get("claim", "")),
                "verified": True, "fetched_at": now()})
            saved += 1
        print("Page done:", url[:60])
    db.collection("bot_runs").add({
        "bot": "researcher", "topic": TOPIC, "run_id": run_id,
        "saved": saved, "dropped_unverified": dropped, "at": now()})
    print("Saved", saved, "verified quotes. Dropped", dropped, "unverified.")


if __name__ == "__main__":
    main()
