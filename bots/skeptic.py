import json, time
from urllib.parse import urlparse
from common import now, ask_json, tavily, firestore_client, GeminiBusy

BATCH = 6          # quotes challenged per Gemini call
MAX_ITEMS = 36     # quotes challenged per run
SITE_CHARS = 1500  # homepage text kept per website
BUDGET = 12 * 60   # stop cleanly after 12 minutes
LOW_TRUST = {"youtube.com", "youtu.be", "tiktok.com", "instagram.com",
             "facebook.com", "x.com", "twitter.com", "pinterest.com", "quora.com"}


def domain_of(url):
    return urlparse(url).netloc.lower().replace("www.", "")


def read_sites(domains):
    """Read each website's homepage once (a few sites per Tavily call)."""
    texts = {}
    domains = sorted(d for d in domains if d)
    for i in range(0, len(domains), 8):
        chunk = domains[i:i + 8]
        try:
            d = tavily("extract", {"urls": ["https://" + x for x in chunk]})
        except Exception as e:
            print("Could not read some sites:", type(e).__name__)
            continue
        for res in d.get("results", []):
            dom = domain_of(res.get("url", ""))
            txt = " ".join(res.get("raw_content", "").split())[:SITE_CHARS]
            if dom and txt:
                texts[dom] = txt
    print("Homepages read:", len(texts), "of", len(domains))
    return texts


def judge(batch, sites, deadline):
    doms, items = {}, []
    for b in batch:
        dom = domain_of(b["url"])
        doms[dom] = sites.get(dom, "(unavailable)")
        items.append({"id": b["id"], "domain": dom, "topic": b["topic"],
                      "claim": b["claim"], "quote": b["quote"]})
    prompt = (
        "You are a skeptical fact-checker. For each item decide, using ONLY "
        "the item and the homepage text of its domain.\n"
        "The homepage is used ONLY to learn what the website sells. Never "
        "criticise an item because the homepage does not mention it.\n"
        "- conflict_of_interest: true if the homepage shows the site sells or "
        "promotes a product or service in the same area as the quote (for "
        "example a logo-maker company publishing logo prices, or a web agency "
        "publishing web design prices). If the homepage is '(unavailable)', "
        "answer false. Never guess.\n"
        "- overreach: true if the claim says more than the quote proves, or "
        "the quote is a general statement with no source, method or data.\n"
        "- concern: one short sentence with your main doubt. If you have a "
        "real doubt about the claim, overreach must be true.\n"
        'Reply only as JSON: [{"id":"...","conflict_of_interest":false,'
        '"overreach":false,"concern":"..."}]\n\n'
        "HOMEPAGES:\n" + json.dumps(doms) + "\n\nITEMS:\n" + json.dumps(items)
    )
    r = ask_json(prompt, deadline)
    return r if isinstance(r, list) else []


def verdict_for(conflict, overreach, analysis):
    try:
        rel = int(analysis.get("relevance", 5))
    except (TypeError, ValueError):
        rel = 5
    sup = analysis.get("support", "partial")
    if rel <= 2 or (conflict and overreach):
        return "reject"
    if conflict or overreach or sup != "supported" or rel < 5:
        return "downgrade"
    return "keep"


def main():
    deadline = time.time() + BUDGET
    db = firestore_client()
    todo = []
    for doc in db.collection("evidence").limit(500).stream():
        data = doc.to_dict()
        if "analysis" in data and "skeptic" not in data:
            data["id"] = doc.id
            todo.append(data)
    todo = todo[:MAX_ITEMS]
    print("To challenge:", len(todo))
    if not todo:
        print("Nothing to do.")
    sites = read_sites({domain_of(t["url"]) for t in todo}) if todo else {}
    by_id = {t["id"]: t for t in todo}
    done = skipped = fails = 0
    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        try:
            results = judge(batch, sites, deadline)
            fails = 0
        except GeminiBusy as e:
            fails += 1
            skipped += len(batch)
            print("Skipped a batch - Gemini:", e)
            if fails >= 2:
                skipped += max(0, len(todo) - i - BATCH)
                print("Stopping: Gemini is not answering. Run again later.")
                break
            continue
        for r in results:
            if not isinstance(r, dict) or r.get("id") not in by_id:
                continue
            item = by_id[r["id"]]
            conflict = bool(r.get("conflict_of_interest"))
            overreach = bool(r.get("overreach"))
            verdict = verdict_for(conflict, overreach, item.get("analysis", {}))
            concern = str(r.get("concern", ""))[:300]
            if domain_of(item["url"]) in LOW_TRUST and verdict == "keep":
                verdict = "downgrade"
                concern = concern or "Video or social media source, not independently verified."
            db.collection("evidence").document(r["id"]).update({
                "skeptic": {
                    "verdict": verdict,
                    "conflict_of_interest": conflict,
                    "overreach": overreach,
                    "site_checked": domain_of(item["url"]) in sites,
                    "concern": concern},
                "skeptic_at": now()})
            done += 1
        print("Batch done. Total so far:", done)
    db.collection("bot_runs").add({
        "bot": "skeptic", "challenged": done, "skipped": skipped, "at": now()})
    print("Challenged", done, "quotes. Skipped", skipped, ".")


if __name__ == "__main__":
    main()
