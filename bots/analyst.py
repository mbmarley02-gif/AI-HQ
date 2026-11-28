import json, time
from common import now, ask_json, firestore_client, GeminiBusy

BATCH = 8          # quotes judged per Gemini call
MAX_ITEMS = 48     # quotes judged per run
BUDGET = 11 * 60   # stop cleanly after 11 minutes
SUPPORT = {"supported", "partial", "unsupported"}
SOURCES = {"neutral", "promotional", "forum", "news", "official", "unknown"}


def judge(batch, deadline):
    items = [{"id": b["id"], "topic": b["topic"], "claim": b["claim"],
              "quote": b["quote"], "url": b["url"]} for b in batch]
    prompt = (
        "You are a strict research analyst. For each item, judge it using "
        "ONLY the topic, claim, quote and url given. Do not invent facts "
        "about the website.\n"
        "- relevance: integer 0-10, how well the quote answers the topic.\n"
        "- support: 'supported' if the quote alone proves the claim, "
        "'partial' if it only hints at it, 'unsupported' if the claim "
        "goes beyond the quote.\n"
        "- source_type: neutral, promotional (the site sells what it is "
        "recommending), forum, news, official, or unknown. If unsure, "
        "use unknown.\n"
        "- note: one short sentence explaining your judgement.\n"
        'Reply only as JSON: [{"id":"...","relevance":0,"support":"...",'
        '"source_type":"...","note":"..."}]\n\nITEMS:\n' + json.dumps(items)
    )
    r = ask_json(prompt, deadline)
    return r if isinstance(r, list) else []


def main():
    deadline = time.time() + BUDGET
    db = firestore_client()
    todo = []
    for doc in db.collection("evidence").limit(500).stream():
        data = doc.to_dict()
        if "analysis" not in data:
            data["id"] = doc.id
            todo.append(data)
    todo = todo[:MAX_ITEMS]
    print("To analyze:", len(todo))
    done = skipped = fails = 0
    for i in range(0, len(todo), BATCH):
        batch = todo[i:i + BATCH]
        ids = {b["id"] for b in batch}
        try:
            results = judge(batch, deadline)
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
            if not isinstance(r, dict) or r.get("id") not in ids:
                continue
            try:
                rel = max(0, min(10, int(r.get("relevance", 0))))
            except (TypeError, ValueError):
                continue
            sup = r.get("support") if r.get("support") in SUPPORT else "unsupported"
            src = r.get("source_type") if r.get("source_type") in SOURCES else "unknown"
            db.collection("evidence").document(r["id"]).update({
                "analysis": {"relevance": rel, "support": sup,
                             "source_type": src,
                             "note": str(r.get("note", ""))[:300]},
                "analyzed_at": now()})
            done += 1
        print("Batch done. Total so far:", done)
    db.collection("bot_runs").add({
        "bot": "analyst", "analyzed": done, "skipped": skipped, "at": now()})
    print("Analyzed", done, "quotes. Skipped", skipped, ".")


if __name__ == "__main__":
    main()
