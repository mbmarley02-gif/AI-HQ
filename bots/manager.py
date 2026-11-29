import os, time, datetime
from common import now, ask_json, firestore_client, GeminiBusy

MAX_EVIDENCE = 40   # newest checked findings included in the report
BUDGET = 4 * 60
OLD = datetime.datetime(2000, 1, 1, tzinfo=datetime.timezone.utc)


def load_rows(db):
    rows = []
    for doc in db.collection("evidence").limit(500).stream():
        d = doc.to_dict()
        if "skeptic" in d and "analysis" in d:
            d["id"] = doc.id
            rows.append(d)
    rows.sort(key=lambda d: d.get("fetched_at") or OLD, reverse=True)
    return rows[:MAX_EVIDENCE]


def build_topics(rows):
    topics = {}
    for d in rows:
        name = d.get("topic") or "(no topic)"
        t = topics.setdefault(name, {"topic": name, "keep": 0, "downgrade": 0,
                                     "reject": 0, "top": []})
        sk, an = d["skeptic"], d["analysis"]
        v = sk.get("verdict") if sk.get("verdict") in ("keep", "downgrade", "reject") else "downgrade"
        t[v] += 1
        if v != "reject":
            t["top"].append({
                "claim": str(d.get("claim", ""))[:300],
                "quote": str(d.get("quote", ""))[:300],
                "url": d.get("url", ""),
                "relevance": an.get("relevance", 0),
                "verdict": v,
                "concern": str(sk.get("concern", ""))[:200]})
    for t in topics.values():
        t["top"].sort(key=lambda x: (x["verdict"] != "keep", -int(x["relevance"] or 0)))
        t["top"] = t["top"][:5]
    return list(topics.values())


def summarize(topics, deadline):
    findings = [{"topic": t["topic"], "claim": f["claim"], "strength": "solid" if f["verdict"] == "keep" else "shaky",
                 "doubt": f["concern"], "url": f["url"]}
                for t in topics for f in t["top"]]
    if not findings:
        return None
    prompt = (
        "You are the manager of a small research team writing a short report "
        "to the business owner. Write 3 to 5 plain sentences (max 120 words) "
        "about what the team found, grouped by topic. Say what looks solid, "
        "what is shaky and why. Use ONLY the findings below: add no numbers "
        "or facts that are not in them. Describe findings; never give "
        "instructions and never use the words 'keep' or 'downgrade'.\n"
        'Reply only as JSON: {"summary": "..."}\n\nFINDINGS:\n'
        + __import__("json").dumps(findings))
    r = ask_json(prompt, deadline)
    if isinstance(r, dict) and isinstance(r.get("summary"), str):
        return r["summary"][:900]
    return None


def bot_health(db):
    last = {}
    for doc in db.collection("bot_runs").limit(500).stream():
        d = doc.to_dict()
        b = d.get("bot")
        if b and (b not in last or (d.get("at") or OLD) > (last[b].get("at") or OLD)):
            last[b] = d
    out = {}
    for b, d in last.items():
        nums = {k: v for k, v in d.items() if isinstance(v, int)}
        out[b] = {"last_run": str(d.get("at")), **nums}
    return out


def markdown(summary, topics, health):
    L = ["# Manager brief", "", summary, ""]
    for t in topics:
        L += ["## " + t["topic"],
              "Kept %d, use with caution %d, rejected %d" % (t["keep"], t["downgrade"], t["reject"]), ""]
        for f in t["top"]:
            tag = "OK" if f["verdict"] == "keep" else "CAUTION"
            L += ["- **" + tag + "** " + f["claim"], "  " + f["url"]]
            if f["concern"]:
                L.append("  Doubt: " + f["concern"])
        L.append("")
    L += ["## Bot health"]
    for b, h in sorted(health.items()):
        L.append("- " + b + ": " + ", ".join(k + " " + str(v) for k, v in h.items()))
    return "\n".join(L)


def main():
    deadline = time.time() + BUDGET
    db = firestore_client()
    rows = load_rows(db)
    topics = build_topics(rows)
    kept = sum(t["keep"] for t in topics)
    caution = sum(t["downgrade"] for t in topics)
    rejected = sum(t["reject"] for t in topics)
    summary = None
    try:
        summary = summarize(topics, deadline)
    except GeminiBusy as e:
        print("Summary skipped - Gemini:", e)
    if not summary:
        summary = ("%d findings look solid, %d need caution and %d were rejected "
                   "across %d topics. (The written summary was not available this run.)"
                   % (kept, caution, rejected, len(topics)))
    health = bot_health(db)
    report_id = now().strftime("%Y%m%d-%H%M%S")
    db.collection("bot_reports").document(report_id).set({
        "created_at": now(), "summary": summary, "topics": topics,
        "counts": {"keep": kept, "downgrade": caution, "reject": rejected},
        "bot_health": health})
    md = markdown(summary, topics, health)
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write(md + "\n")
    print("Report saved:", report_id, "| kept", kept, "caution", caution, "rejected", rejected)


if __name__ == "__main__":
    main()
