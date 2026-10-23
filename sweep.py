#!/usr/bin/env python3
"""Sweep the calibration corpus through clef:27b-cloud via /v1/systemone.
Five noul questions per case, one pass each. Produces results.json for
threshold analysis. Resumable via scored.json.
"""
import json, os, re, sys, time, urllib.request

WS = os.environ.get("JANITOR_WORKDIR", os.path.dirname(os.path.abspath(__file__)))
KEY = None
for line in open(os.path.expanduser("~/.hermes/.env")):
    if line.startswith("OLLAMA_API_KEY="):
        KEY = line.strip().split("=",1)[1]
OLLAMA_URL = "https://ollama.com/v1/systemone"
MODEL = "clef:27b-cloud"

Q = {
 "spam": {"type":"noul","instructions":"Probability this blog comment is spam rather than a genuine human reader comment.",
   "criteria":{"true":"spam: link-dropping, SEO/backlink placement, promotion via author URL, crypto/gambling bait, gibberish, or machine-written template comment whose real purpose is placing the author URL on a page","false":"a genuine reader comment engaging with the post"}},
 "promotional": {"type":"noul","instructions":"Probability that the PRIMARY purpose of this comment (its body text, the author name, or the author URL field) is to place a link or promote a product/site/service somewhere on the page.",
   "criteria":{"true":"promotion is the purpose","false":"no promotional purpose"}},
 "template": {"type":"noul","instructions":"Probability this comment is machine-generated template text — a stock praise-skeleton ('the X framing is sharp/apt/compelling', abstract-noun recap sentence) paraphrased per site — rather than authentic individual human writing.",
   "criteria":{"true":"template/paraphrased boilerplate","false":"authentic, idiosyncratic human writing"}},
 "topical": {"type":"noul","instructions":"Probability the comment engages the SPECIFIC argument of the parent post (references concrete claims from it or adds substantive reaction) as opposed to generic praise or an off-topic pitch. NOTE: topical engagement does NOT make a promotional comment genuine.",
   "criteria":{"true":"engages specific post content","false":"generic or off-topic"}},
 "genuine": {"type":"noul","instructions":"Probability this is an authentic comment written by a real human reader expressing their own views, with no promotional purpose anywhere in name, URL field, or body.",
   "criteria":{"true":"authentic reader comment","false":"anything else"}},
}

def decide(state, questions=Q):
    body = {"model": MODEL, "state": state, "questions": questions}
    req = urllib.request.Request(OLLAMA_URL, data=json.dumps(body).encode(),
        headers={"Content-Type":"application/json","Authorization":f"Bearer {KEY}"})
    last = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                out = json.loads(r.read())
            return out["answers"]
        except Exception as e:
            last = e
            time.sleep(2)
    raise RuntimeError(f"decide failed after retries: {last}")

def build_state(c):
    t = c["post_title"] or "(post title unavailable)"
    x = c["post_excerpt"] or ""
    url = c["url"] or "(none)"
    return (f"Blog comment under moderation.\n"
            f"parent post title: {t}\nparent post opening: {x}\n"
            f"comment author name: {c['author'] or '(none)'}\n"
            f"comment author URL field: {url}\n"
            f"comment body:\n{c['text']}")

def vector(answers):
    return {k: round(v.get("noul", -1), 4) for k, v in answers.items()}

def main():
    corpus = json.load(open(os.path.join(WS,"corpus.json")))
    scored_path = os.path.join(WS,"scored.json")
    scored = {}
    if os.path.exists(scored_path):
        scored = {r["id"]: r for r in json.load(open(scored_path))}

    todo = [c for c in corpus if c["id"] not in scored]
    print(f"to score: {len(todo)} / {len(corpus)}")
    results_path = os.path.join(WS, "scored.json")
    results = [v for v in scored.values()]
    for i, c in enumerate(todo):
        try:
            a = decide(build_state(c))
            v = vector(a)
        except Exception as e:
            v = {"error": str(e)[:100]}
        rec = {"id": c["id"], "class": c["class"], "t1_reason": c.get("t1_reason"),
               "author": c.get("author",""), "url": c.get("url",""),
               "v": v}
        results.append(rec); scored[c["id"]] = rec
        # checkpoint every 10
        if (i+1) % 10 == 0:
            json.dump(results, open(results_path,"w"), ensure_ascii=False)
            print(f"  {i+1}/{len(todo)} scored", flush=True)
        time.sleep(0.15)
    json.dump(results, open(results_path,"w"), ensure_ascii=False)
    from collections import Counter
    ok = sum(1 for r in results if "error" not in r.get("v",{}))
    print(f"done: {ok}/{len(results)} scored ok; classes:", dict(Counter(r['class'] for r in results)))
    if len(results) < len(corpus):
        print("NOTE: scored.json smaller than corpus — rerun to finish")

if __name__ == "__main__":
    main()