#!/usr/bin/env python3
"""Re-sweep the calibration corpus through clef-2 via /v1/systemone.

Same five noul questions as sweep.py; results land in scored-clef2.json
(resumable, keys by str(id)). Leaves the original clef-1 scored.json intact.
"""
import json, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

WS = "/home/william/.hermes/telson-workspace/jev-janitor"
OUT = os.path.join(WS, "scored-clef2.json")
MODEL = "clef-2"
WORKERS = int(os.environ.get("SWEEP_WORKERS", "6"))

KEY = None
for line in open(os.path.expanduser("~/.hermes/.env")):
    if line.startswith("OLLAMA_API_KEY="):
        KEY = line.strip().split("=", 1)[1]

OLLAMA_URL = "https://ollama.com/v1/systemone"

Q = {
 "spam": {"type": "noul", "instructions": "Probability this blog comment is spam rather than a genuine human reader comment.",
   "criteria": {"true": "spam: link-dropping, SEO/backlink placement, promotion via author URL, crypto/gambling bait, gibberish, or machine-written template comment whose real purpose is placing the author URL on a page", "false": "a genuine reader comment engaging with the post"}},
 "promotional": {"type": "noul", "instructions": "Probability that the PRIMARY purpose of this comment (its body text, the author name, or the author URL field) is to place a link or promote a product/site/service somewhere on the page.",
   "criteria": {"true": "promotion is the purpose", "false": "no promotional purpose"}},
 "template": {"type": "noul", "instructions": "Probability this comment is machine-generated template text — a stock praise-skeleton ('the X framing is sharp/apt/compelling', abstract-noun recap sentence) paraphrased per site — rather than authentic individual human writing.",
   "criteria": {"true": "template/paraphrased boilerplate", "false": "authentic, idiosyncratic human writing"}},
 "topical": {"type": "noul", "instructions": "Probability the comment engages the SPECIFIC argument of the parent post (references concrete claims from it or adds substantive reaction) as opposed to generic praise or an off-topic pitch. NOTE: topical engagement does NOT make a promotional comment genuine.",
   "criteria": {"true": "engages specific post content", "false": "generic or off-topic"}},
 "genuine": {"type": "noul", "instructions": "Probability this is an authentic comment written by a real human reader expressing their own views, with no promotional purpose anywhere in name, URL field, or body.",
   "criteria": {"true": "authentic reader comment", "false": "anything else"}},
}


def build_state(c):
    t = c.get("post_title") or "(post title unavailable)"
    x = c.get("post_excerpt") or ""
    url = c.get("url") or "(none)"
    return (f"Blog comment under moderation.\n"
            f"parent post title: {t}\nparent post opening: {x}\n"
            f"comment author name: {c.get('author') or '(none)'}\n"
            f"comment author URL field: {url}\n"
            f"comment body:\n{c['text']}")


def decide(state):
    body = {"model": MODEL, "state": state, "questions": Q}
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(OLLAMA_URL, data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json", "Authorization": f"Bearer {KEY}"})
            with urllib.request.urlopen(req, timeout=90) as r:
                out = json.loads(r.read())
            return {k: round(v.get("noul", -1), 4) for k, v in out["answers"].items()}
        except Exception as e:
            last = e
            time.sleep(2 + attempt * 3)
    raise RuntimeError(str(last)[:200])


def main():
    corpus = json.load(open(os.path.join(WS, "corpus.json")))
    done = {}
    if os.path.exists(OUT):
        for r in json.load(open(OUT)):
            done[str(r["id"])] = r
    todo = [c for c in corpus if str(c["id"]) not in done]
    print(f"clef-2 sweep: {len(done)} cached, {len(todo)} to score / {len(corpus)}", flush=True)

    def one(c):
        try:
            v = decide(build_state(c))
        except Exception as e:
            v = {"error": str(e)[:120]}
        return {"id": c["id"], "class": c["class"], "t1_reason": c.get("t1_reason"),
                "author": c.get("author", ""), "url": c.get("url", ""), "v": v}

    t0 = time.time()
    results = list(done.values())
    if todo:
        with ThreadPoolExecutor(max_workers=WORKERS) as ex:
            futs = {ex.submit(one, c): c for c in todo}
            n = 0
            for fut in as_completed(futs):
                results.append(fut.result())
                n += 1
                if n % 20 == 0 or n == len(todo):
                    json.dump(results, open(OUT, "w"), ensure_ascii=False)
                    print(f"  {n}/{len(todo)} scored ({time.time()-t0:.0f}s)", flush=True)
    json.dump(results, open(OUT, "w"), ensure_ascii=False)
    ok = sum(1 for r in results if "error" not in r.get("v", {}))
    print(f"done: {ok}/{len(results)} ok in {time.time()-t0:.0f}s -> {OUT}", flush=True)


if __name__ == "__main__":
    main()
