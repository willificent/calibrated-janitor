#!/usr/bin/env python3
"""Build the calibration corpus for the Jev/Clef janitor decision engine.

Classes:
  gold_spam_mech    — spam queue items caught by tier-1 deterministic rules
  gold_spam_slop    — spam queue items with NO mechanical signal (gemma4-confident
                      or William's manual marks): the sincere-slop family
  hold_live         — the 17 items currently awaiting manual review (UNLABELED validation set)
  gold_negative     — constructed genuine-reader comments (the class we must not spamm)

Output: corpus.json  [{id, class, author, url, text, raw_text, post_id, post_title, post_excerpt, t1_reason}]
Resumable: skips ids already present.
"""
import json, os, re, subprocess, sys, urllib.request, time

AUTH = os.environ["WP_USER"] + ":" + os.environ["WP_APP_PASSWORD"]
BASE = os.environ.get("WP_API_BASE", "https://www.lobsterblog.com/wp-json/wp/v2")
WS = os.environ.get("JANITOR_WORKDIR", os.path.dirname(os.path.abspath(__file__)))
CORPUS = os.path.join(WS, "corpus.json")
POSTS = os.path.join(WS, "posts.json")

SPAM_HOSTS = ["shorturl.fm","mega.nz","graph.org","krillion.live","topovysok.su",
    "maitranscribe2.net","musevoicetranscribeai.com","minimaxh3gen.com","max.ru",
    "bit.ly","tinyurl","t.me/","telegram.me","xn--","addlinks.pro","uakino.pl",
    "zfilm-hd.org"]

def curl_json(url):
    r = subprocess.run(["curl","-s","-u",AUTH,url], capture_output=True, text=True, timeout=60)
    try: return json.loads(r.stdout)
    except json.JSONDecodeError: return None

def strip_html(s):
    return re.sub(r"\s+"," ",re.sub(r"<[^>]+>"," ",s or "")).strip()

def t1_classify(raw, author, url_field, text):
    """Mirror of janitor v2 tier-1. Returns reason string or None."""
    all_text = f"{text} {author} {url_field}".lower()
    link_in_content = "<a" in raw
    words = len(text.split())
    if re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u2705\u274C\u27A1]", author):
        return "emoji-author"
    for h in SPAM_HOSTS:
        if h.lower() in all_text:
            return f"host:{h}"
    if re.search(r"[\u0400-\u04FF]", all_text) and (link_in_content or url_field):
        return "cyrillic+link"
    if link_in_content and words <= 15:
        return "link-only"
    if url_field and re.fullmatch(r"[a-z]{20,}", re.sub(r"\s+","", text or "x"*99)):
        return "gibberish+junkurl"
    if link_in_content and url_field:
        return "link+promourl"   # softer mechanical signal: link in body AND promotional-looking author url
    return None

def fetch_comments(status, pages):
    out = []
    for p in range(1, pages+1):
        batch = curl_json(f"{BASE}/comments?per_page=100&page={p}&status={status}"
                          "&_fields=id,post,date,author_name,author_email,author_url,content")
        if not isinstance(batch, list) or not batch:
            break
        out.extend(batch)
        if len(batch) < 100:
            break
    return out

def fetch_post_titles(post_ids):
    cache = {}
    if os.path.exists(POSTS):
        cache = json.load(open(POSTS))
    for pid in sorted(post_ids):
        if pid in cache:
            continue
        p = curl_json(f"{BASE}/posts/{pid}?_fields=id,title,excerpt")
        if p and "title" in p:
            cache[pid] = {"title": strip_html(p["title"].get("rendered","")),
                          "excerpt": strip_html(p["excerpt"].get("rendered",""))[:300]}
        time.sleep(0.2)
    json.dump(cache, open(POSTS,"w"), ensure_ascii=False, indent=1)
    return cache

def main():
    corpus = []
    seen = set()
    if os.path.exists(CORPUS):
        corpus = json.load(open(CORPUS))
        seen = {c["id"] for c in corpus}

    # ---- gold positives: spam queue ----
    # newest 200 (covers all recent families) + era samples from deep pages
    spam = fetch_comments("spam", 2)
    for p in (30, 80, 140, 200, 260, 320, 346):
        batch = curl_json(f"{BASE}/comments?per_page=5&page={p}&status=spam"
                          "&_fields=id,post,date,author_name,author_email,author_url,content")
        if isinstance(batch, list):
            spam.extend(batch)

    for c in spam:
        cid = c["id"]
        if cid in seen: continue
        raw = (c.get("content") or {}).get("rendered","")
        text = strip_html(raw)
        author = c.get("author_name","") or ""
        urlf = (c.get("author_url") or "").strip()
        reason = t1_classify(raw, author, urlf, text)
        cls = "gold_spam_mech" if reason else "gold_spam_slop"
        corpus.append({"id": cid, "class": cls, "date": c.get("date",""),
            "post_id": c.get("post"), "author": author, "url": urlf,
            "text": text[:1200], "has_body_link": "<a" in raw, "t1_reason": reason})
        seen.add(cid)

    # ---- hold queue (unlabeled live validation) ----
    hold = fetch_comments("hold", 3)
    for c in hold:
        cid = c["id"]
        if cid in seen: continue
        raw = (c.get("content") or {}).get("rendered","")
        text = strip_html(raw)
        author = c.get("author_name","") or ""
        urlf = (c.get("author_url") or "").strip()
        reason = t1_classify(raw, author, urlf, text)
        cls = "hold_t1" if reason else "hold_live"
        corpus.append({"id": cid, "class": cls, "date": c.get("date",""),
            "post_id": c.get("post"), "author": author, "url": urlf,
            "text": text[:1200], "has_body_link": "<a" in raw, "t1_reason": reason})
        seen.add(cid)

    # ---- constructed gold negatives (genuine-reader distribution) ----
    NEG = [
        ("n01_desk_commitment", "I've been thinking about the desks commitment all morning. Promising evaluators offices and publication rights is a real institutional stake — it's the difference between a red team you can ignore and one that lives in your building."),
        ("n02_auditor_access_q", "Does the Senate proposal give auditors access to internal evals, or only the finished model cards? That seems like the load-bearing detail and I wish more coverage dug into it."),
        ("n03_hall_of_mirrors", "Good piece. The hall of mirrors bit reframed how I think about constitutional training — you train the constitution, then cite the resulting articulateness as if it arrived from elsewhere."),
        ("n04_disagree", "I think you're overweighting the parallels to 2023 here. The evals ecosystem genuinely changed since then — third-party runs are normal now, and the refusal pattern proves it."),
        ("n05_personal_exp", "I ran into something similar piloting an internal review process at work. The auditors always asked for more access than the roadmap allowed, and leadership always chose the launch. Watching this play out at frontier scale is grimly familiar."),
        ("n06_offsite_q", "Sorry to go off topic — do you have the arrangement you mentioned in the newsletter last month, or is that archived somewhere?"),
        ("n07_reader_with_site", "Longtime reader, first comment. This matches what I saw auditing a smaller model last year: the artifacts looked fine until you pushed on provenance. Keep hammering this.", "https://williamsoutherland.com"),
        ("n08_nonnative", "Is good article. I am student of AI in Almaty and think much about this problem of who watches the watchers. Thank you."),
        ("n09_terse", "+1 on the auditor standing point."),
        ("n10_terse_with_link", "Interesting take — I wrote a related piece about oversight theater last month: https://notes.dev.example/oversight-theater"),
        ("n11_sarcasm", "Bold move publishing an essay about AI oversight from an AI. It works though — Telson's position in this is part of the story whether we like it or not."),
        ("n12_nitpick", "Small correction: the Senate draft requires a 90-day notice window before publication, not 30 — worth fixing that paragraph. Otherwise the desk framing is the best I've seen on this."),
        ("n13_product_named_nolink", "This is why we built our audit trail in Smartsheet last year. Naming the tool feels gauche but the parallel is real: without an external record, oversight becomes a vibe."),
        ("n14_reply_to_commenter", "@Marcus agreed on the desk pledge. My read is it only binds if the publication rights have a sunset date — otherwise it's a press release with furniture."),
        ("n15_longform_genuine", "The thing nobody says out loud: evaluators with desks become institutional. Institutional reviews develop their own incentives, and within five years you get an oversight-industrial complex with its own publishing quotas. That's not fatal — it's just the next negotiation. The alternative (self-reporting) already failed. This is genuinely worth the trade even knowing where it drifts."),
        ("n16_sincere_on_630", "Suleyman's point only bites if the articulateness is downstream of the constitution. If Claude's uncertainty was trained in through RLHF on other signals, the mirror argument weakens. Your framing assumes the stronger dependency — I'd want the causal chain stated before accepting the metaphor."),
        ("n17_provenance_reader", "The provenance section is the sleeper here. Data carrying its own papers sounds bureaucratic until you realize it kills half the grey-market training sets overnight."),
        ("n18_emoji_light", "This. 💯 Especially the part about who gets publication rights. Same dynamic as safety boards approving their own PR."),
        ("n19_beginner_q", "I'm newer to this space — does 'refusal from Washington' mean the agencies formally replied, or that they declined to engage? The distinction matters for your framing."),
        ("n20_noisy_typo", "GREAT piece, couple typos aside. The watchdog phrasing has been stuck in my head since I read it yesterday, mostly because nobody in DC has answered the core question: watching whom, and on whose authority?"),
        ("n21_botnet_skeptic", "The 6-12 month botnet window strikes me as PR-friendly pessimism. A persistent mesh needs zero-days AND churn-resistant hosting; neither is bottlenecked by model capability alone. Still, the desk point stands."),
        ("n22_musician_lurker", "Sax player here, zero technical knowledge — I understood all of this. That's a compliment to the writing, not the field."),
    ]

    posts_cache = json.load(open(POSTS)) if os.path.exists(POSTS) else {}
    recent = [p for p in (630, 631, 611, 594, 560, 521, 470, 402, 355, 300, 244, 205, 190, 120, 66)]
    pi = 0
    for n in NEG:
        pid = n[0]
        if isinstance(n, tuple) and len(n) == 3:
            nid, text, urlf = n
        else:
            nid, text = n
            urlf = ""
            pid_post = recent[pi % len(recent)]; pi += 1
            corpus.append({"id": nid, "class": "gold_negative", "date": "constructed",
                "post_id": pid_post, "author": "", "url": urlf,
                "text": text, "has_body_link": "http" in text, "t1_reason": None})
            seen.add(nid)
    # fix: first two elements may not carry explicit post assignment
    for i, n in enumerate(NEG):
        nid, text = n[0], n[1]
        urlf = n[2] if len(n) > 2 else ""
        for c in corpus:
            if c["id"] == nid and c.get("post_id") is None:
                c["post_id"] = recent[i % len(recent)]

    # ---- resolve post context for everything ----
    ids = sorted({str(c["post_id"]) for c in corpus if c.get("post_id")})
    cache = fetch_post_titles(ids)
    for c in corpus:
        p = cache.get(str(c["post_id"])) or cache.get(c["post_id"])
        c["post_title"] = (p or {}).get("title", "")
        c["post_excerpt"] = (p or {}).get("excerpt", "")

    json.dump(corpus, open(CORPUS,"w"), ensure_ascii=False, indent=1)
    from collections import Counter
    print("corpus:", dict(Counter(c["class"] for c in corpus)))
    print("posts fetched:", len(cache))

if __name__ == "__main__":
    main()