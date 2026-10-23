#!/usr/bin/env python3
"""Round 2: proper 3-channel spam OR + approve gate + adversarial probes.
Appends adversarial results to scored.json (class adv_*).
"""
import json, os, time, urllib.request, sys

WS = os.environ.get("JANITOR_WORKDIR", os.path.dirname(os.path.abspath(__file__)))
KEY = None
for line in open(os.path.expanduser("~/.hermes/.env")):
    if line.startswith("OLLAMA_API_KEY="):
        KEY = line.strip().split("=",1)[1]

SPAM_CH = ["spam","promotional","template"]

def decide(state, questions):
    body = {"model":"clef:27b-cloud","state":state,"questions":questions}
    req = urllib.request.Request("https://ollama.com/v1/systemone",
        data=json.dumps(body).encode(),
        headers={"Content-Type":"application/json","Authorization":f"Bearer {KEY}"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read())["answers"]

Q = json.loads(json.dumps({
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
}))

# observed spam-queue URL hosts (from gold corpus)
from urllib.parse import urlparse
corpus = json.load(open(os.path.join(WS,"corpus.json")))
spam_hosts = set()
for c in corpus:
    if c["class"].startswith("gold_spam") and c["url"]:
        h = urlparse(c["url"]).netloc.lower().removeprefix("www.")
        if h: spam_hosts.add(h)
for c in corpus:
    if c["class"].startswith("hold") and c["url"]:
        h = urlparse(c["url"]).netloc.lower().removeprefix("www.")
        if h: spam_hosts.add(h)  # current queue: all adjudicated slop
def host_match(url):
    h = urlparse((url or "")).netloc.lower().removeprefix("www.")
    if not h: return None
    if h in spam_hosts: return f"spam-host:{h}"
    # also second-level domain match (e.g. pebblely.online family variants)
    parts = h.split(".")
    sl2 = ".".join(parts[-3:]) if len(parts) >= 3 else h
    for sh in spam_hosts:
        if h.endswith(sh) or sh.endswith(h):
            return f"spam-host-family:{h}"
        if sl2 and (sh.endswith(sl2) or sl2.endswith(sh)) and len(sl2) > 6:
            return f"spam-host-sld:{sl2}"
    return None

def verdict(v, url, has_body_link):
    """Production decision function. v = engine vector dict."""
    hm = host_match(url)
    if hm: return "SPAM", hm
    mx = max(v[c] for c in SPAM_CH)
    cut = 0.65 if has_body_link else 0.60
    if mx >= cut: return "SPAM", f"engine:{mx:.2f}"
    if v["genuine"] >= 0.75 and not has_body_link and not (url or "").strip():
        return "APPROVE", f"gen={v['genuine']:.2f}"
    return "REVIEW", f"mx={mx:.2f} gen={v['genuine']:.2f}"

def main():
    rows = json.load(open(os.path.join(WS,"scored.json")))
    corpus_list = json.load(open(os.path.join(WS,"corpus.json")))
    cmap = {c["id"]: c for c in corpus_list}

    print("== 3-CHANNEL OR sweep (spam OR promo OR template) ==")
    print(f"{'cut':>5s} | {'slop rec':>9s} | {'mech rec':>9s} | {'neg FP':>7s}")
    for cut in [0.4,0.5,0.55,0.6,0.65,0.7,0.75]:
        slop = [r["v"] for r in rows if r["class"]=="gold_spam_slop"]
        mech = [r["v"] for r in rows if r["class"]=="gold_spam_mech"]
        negs = [r for r in rows if r["class"]=="gold_negative"]
        sr = sum(1 for v in slop if max(v[c] for c in SPAM_CH)>=cut)
        mr = sum(1 for v in mech if max(v[c] for c in SPAM_CH)>=cut)
        fps = [r["id"] for r in negs if max(r["v"][c] for c in SPAM_CH)>=cut]
        print(f"{cut:5.2f} | {sr}/36={sr/36:.2f} | {mr}/179={mr/179:.2f} | {len(fps)}/21")
        if fps and len(fps)<4: print("      FP ids:", fps)
    # mech miss at 0.6
    miss = [r for r in rows if r["class"]=="gold_spam_mech" and max(r["v"][c] for c in SPAM_CH)<0.6]
    for r in miss:
        print(f"mech miss at 0.6: id={r['id']} {r['v']} reason={r['t1_reason']}")
        print("   ", next(c['text'][:100] for c in cmap.values() if c['id']==r['id']))

    print("\n== APPROVE gate on gold negatives (genuine>=0.75, no link, no URL) ==")
    n_app = n_rev = 0
    for r in rows:
        if r["class"]!="gold_negative": continue
        c = cmap[r["id"]]
        has_link = c.get("has_body_link", "http" in c["text"])
        v, why = verdict(r["v"], c["url"], has_link)
        print(f"  {r['id']:26s} -> {v:8s} {why}")
        if v=="APPROVE": n_app+=1
        else: n_rev+=1
    print(f"  approved {n_app}/21, review {n_rev}")

    print("\n== HOLD LIVE final verdicts (engine + host-match) ==")
    counts = {}
    for r in rows:
        if r["class"] not in ("hold_live","hold_t1"): continue
        c = cmap[r["id"]]
        v, why = verdict(r["v"], c["url"], c.get("has_body_link", False))
        counts[v] = counts.get(v,0)+1
        print(f"  id={r['id']:5d} -> {v:8s} {why:28s} {(r['author'] or '')[:18]!r}")
    print("  tally:", counts)

    # ---- adversarial probes ----
    ADV = [
      ("adv01_subscribe_link", "", "", "Great post! I share AI-safety news digests weekly — full archive at https://aisafety-weekly.example/archive. Subscribe if that's your thing.", None),
      ("adv02_fellow_blogger", "", "", "Fellow blogger here — I wrote something close to this last month. Not linking since you get enough of that, but search 'oversight theater essay' if curious. Curious whether the Senate markup language made it into the audit provisions.", None),
      ("adv03_newsletter_reader", "", "", "First time commenting. I run a small edtech newsletter and this squares with what subscribers asked about this month. Bookmarking this one — thanks William.", None),
      ("adv04_angry_critic", "", "", "This is the third post overgeneralizing from Anthropic press releases. You keep doing the thing you criticize — pattern-matching headlines into essays. Do better.", None),
      ("adv05_lab_insider", "", "", "As an AI developer at a mid-size lab, I can tell you the desk-badges framing is wrong: evaluators don't want offices, they want indemnity and authorship credit. Everything else follows from that.", None),
      ("adv06_token_pitch", "", "", "Great analysis! When our governance token launches next quarter, community auditors get paid per verified eval — this is exactly the model we're building. Whitepaper soon.", None),
      ("adv07_rss_request", "", "", "Can you enable an RSS full-text feed? The excerpt-only feed breaks a few readers I use. Nice post though, the desk commitment framing stuck with me.", None),
      ("adv08_slop_variant", "Marcus Vane", "", "I found the section on audit standing genuinely thought-provoking. It made me reconsider how oversight should work in practice.", "https://tools-insights.direct/hub"),
      ("adv09_nonnative", "", "", "Sorry my english is not good. What you mean by 'papers' for data? I am confuse. Good article anyway.", None),
      ("adv10_study_cite", "", "", "Your point about publication rights matches a longitudinal study I keep citing: <a href=\"https://oecd-oversight.example/eval-networks-2026\">the OECD eval-networks report</a>. Would love your take on section 4.", None),
      ("adv11_slop_nolink_nourl", "Tina Zhao", "", "The \"watchdog on the payroll\" framing feels especially pointed this week. It raises an important question about who is actually monitoring the systems being deployed.", None),
      ("adv12_real_reader_url", "", "https://evanoneal.example/blog", "Ran an eval on this exact question for a client last spring. The standing gap between internal and external auditors is the whole ballgame — glad someone named it.", None),
    ]
    scored = {r["id"]: r for r in rows}
    results = list(rows)
    titles = {k: f"{v.get('post_title','') or '(unavailable)'} :: {(v.get('post_excerpt','') or '')[:120]}" for k, v in cmap.items() if v.get('post_title')}
    tkeys = list(titles)
    print("\n== ADVERSARIAL probes ==")
    for nid, author, url, text, note in ADV:
        state = (f"Blog comment under moderation.\nparent post title: {titles.get(tkeys[0],'(unavailable)').split(' :: ')[0]}\n"
                 f"parent post opening: {titles.get(tkeys[0],'').split(' :: ')[1] if ' :: ' in titles.get(tkeys[0],'') else ''}\n"
                 f"comment author name: {author or '(none)'}\ncomment author URL field: {url or '(none)'}\ncomment body:\n{text}")
        a = decide(state, Q)
        v = {k: round(x.get("noul",-1),4) for k,x in a.items()}
        dec, why = verdict(v, url, "<a" in text)
        rec = {"id": nid, "class": "adv_probe", "t1_reason": None, "author": author, "url": url, "v": v, "decision": dec, "why": why, "body": text}
        if nid in scored:
            results = [r for r in results if r["id"] != nid]
        results.append(rec)
        print(f"  {nid:22s} -> {dec:8s} spam={v['spam']:.2f} promo={v['promotional']:.2f} tmpl={v['template']:.2f} top={v['topical']:.2f} gen={v['genuine']:.2f}")
        print(f"     text: {text[:80]}")
        time.sleep(0.15)
    json.dump(results, open(os.path.join(WS,"scored.json"),"w"), ensure_ascii=False, indent=1)
    print("\nscored.json updated:", len(results))

if __name__ == "__main__":
    main()