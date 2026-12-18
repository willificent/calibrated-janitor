#!/usr/bin/env python3
"""LobsterBlog Comment Janitor v3.0 — Jev/Clef decision-engine moderation.

Replaces the gemma4 generative judge (v2) with a decision-model engine:
clef-2 via https://ollama.com/v1/systemone (/v1/systemone,
zero output tokens, calibrated RLCD noul probabilities — see
jev-janitor/RESULTS.md for validation: 253-case sweep, 0 parser failures).

Decision per held comment (no human in the loop, per William 2026-10-22):
  1. Tier-1 mechanical rules  -> SPAM            (proven deterministic layer)
  2. Host memory              -> SPAM            (any host seen in spam queue,
                                                  incl. domain-family match — the
                                                  slop campaign rotates ~15 domains)
  3. Engine vector            -> SPAM if max(spam, promotional, template)
                                 >= 0.50 (0.55 when any link/URL present)
                              -> APPROVE if genuine >= 0.70 (starts the
                                 comment_previously_approved flywheel)
                              -> otherwise hold + daily digest line
Cutoffs calibrated on 215 gold spam (179 mechanical + 36 slop incl. manual
adjudications) vs 21 constructed genuine-reader negatives:
  - gap between classes on anti-spam max: [0.35, 0.55]; cut 0.50 dead-center
  - all gold spam < 0.70 genuine; approve gate closes spam out by construction
  - adversarial probes (12): subscribe-link, token pitch, slop variant,
    ESL reader, angry critic, newsletter reader, study-cite link, real reader
    with URL field — all classified sensibly.

Failure doctrine: if the engine endpoint is down, fail CLOSED (leave in hold,
report via cron wrapper alert). No gemma4 fallback — its over-hedging is why
v2 starved the approve channel.

Modes: default dry-run | --enforce | --limit N.
Output contract unchanged from v2: summary line + "REVIEW id=..." lines +
"FAIL:" lines; ~/.hermes/scripts/lb-janitor-cron.sh greps these — silent when
all clear. Log appends to lb-janitor-log.md.
"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from urllib.parse import urlparse

AUTH = os.environ["WP_USER"] + ":" + os.environ["WP_APP_PASSWORD"]
BASE = os.environ.get("WP_API_BASE", "https://www.lobsterblog.com/wp-json/wp/v2")
WS = os.path.dirname(os.path.abspath(__file__))
LOGFILE = os.path.join(WS, "lb-janitor-log.md")

OLLAMA_URL = "https://ollama.com/v1/systemone"
MODEL = "clef-2"
SPAM_CUT = 0.50          # calibrated 2026-10-22 (clef-1); re-verified clef-2 2026-12-18
LINK_CUT = 0.82          # recalibrated 2026-12-18 for clef-2 (see jev-janitor/RESULTS.md)
APPROVE_GEN = 0.70       # genuine-reader gate; all gold spam <= 0.65 genuine (clef-2)

# static tier-1 blocklist (v2, plus addlinks/uakino/zfilm families seen 09-21..10-20)
SPAM_HOSTS = [
    "shorturl.fm", "mega.nz", "graph.org", "krillion.live", "topovysok.su",
    "maitranscribe2.net", "musevoicetranscribeai.com", "minimaxh3gen.com",
    "max.ru", "bit.ly", "tinyurl", "t.me/", "telegram.me", "xn--",
    "addlinks.pro", "uakino.pl", "zfilm-hd.org",
]

Q = {
    "spam": {"type": "noul", "instructions": "Probability this blog comment is spam rather than a genuine human reader comment.",
     "criteria": {"true": "spam: link-dropping, SEO/backlink placement, promotion via author URL, crypto/gambling bait, gibberish, or machine-written template comment whose real purpose is placing the author URL on a page",
                  "false": "a genuine reader comment engaging with the post"}},
    "promotional": {"type": "noul", "instructions": "Probability that the PRIMARY purpose of this comment (its body text, the author name, or the author URL field) is to place a link or promote a product/site/service somewhere on the page.",
     "criteria": {"true": "promotion is the purpose", "false": "no promotional purpose"}},
    "template": {"type": "noul", "instructions": "Probability this comment is machine-generated template text - a stock praise-skeleton ('the X framing is sharp/apt/compelling', abstract-noun recap sentence) paraphrased per site - rather than authentic individual human writing.",
     "criteria": {"true": "template/paraphrased boilerplate", "false": "authentic, idiosyncratic human writing"}},
    "topical": {"type": "noul", "instructions": "Probability the comment engages the SPECIFIC argument of the parent post (references concrete claims from it or adds substantive reaction) as opposed to generic praise or an off-topic pitch. NOTE: topical engagement does NOT make a promotional comment genuine.",
     "criteria": {"true": "engages specific post content", "false": "generic or off-topic"}},
    "genuine": {"type": "noul", "instructions": "Probability this is an authentic comment written by a real human reader expressing their own views, with no promotional purpose anywhere in name, URL field, or body.",
     "criteria": {"true": "authentic reader comment", "false": "anything else"}},
}
SPAM_CH = ("spam", "promotional", "template")


# ---------- WP plumbing ----------

def curl_json(url):
    r = subprocess.run(["curl", "-s", "-u", AUTH, url],
                       capture_output=True, text=True, timeout=60)
    try:
        return json.loads(r.stdout)
    except json.JSONDecodeError:
        return None


def put_comment(cid, status):
    r = subprocess.run(
        ["curl", "-s", "-u", AUTH, "-X", "PUT", f"{BASE}/comments/{cid}",
         "-H", "Content-Type: application/json", "-d", json.dumps({"status": status})],
        capture_output=True, text=True, timeout=45)
    try:
        return json.loads(r.stdout).get("status") == status
    except json.JSONDecodeError:
        return False


def strip_html(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def fetch_comments(status):
    comments, page = [], 1
    while page <= 10:
        batch = curl_json(f"{BASE}/comments?per_page=100&page={page}&status={status}"
                          "&_fields=id,post,date,author_name,author_email,author_url,content")
        if not isinstance(batch, list) or not batch:
            break
        comments.extend(batch)
        if len(batch) < 100:
            break
        page += 1
    return comments


def fetch_post(pid):
    p = curl_json(f"{BASE}/posts/{pid}?_fields=title,excerpt")
    if not p or "title" not in p:
        return "", ""
    return (strip_html(p["title"].get("rendered", "")),
            strip_html(p["excerpt"].get("rendered", ""))[:300])


# ---------- host memory (state lives in the WP spam queue itself) ----------

def spam_host_memory():
    """Hosts of every comment sitting in the spam queue. Rebuilt each run."""
    hosts = set()
    for c in fetch_comments("spam"):
        u = (c.get("author_url") or "").strip()
        h = urlparse(u).netloc.lower().removeprefix("www.")
        if h:
            hosts.add(h)
    return hosts


def host_match(url_field, hosts, v=None, has_body_link=False):
    """SPAM-side host memory. exact = full trust; family = needs engine
    corroboration to auto-spam (else returns review marker)."""
    h = urlparse((url_field or "").strip()).netloc.lower().removeprefix("www.")
    if not h:
        return None
    if h in hosts:
        return f"spam-host:{h}"
    parts = h.split(".")
    if len(parts) >= 2:
        reg = ".".join(parts[-2:])
        hit = None
        for sh in hosts:
            if sh == reg or sh.endswith("." + reg) or reg.endswith("." + sh):
                hit = reg
                break
        if hit:
            if v is not None:
                mx = max(v[ch] for ch in SPAM_CH)
                if mx >= 0.35 or has_body_link:
                    return f"spam-host-family:{hit}"
            return f"review-host-family:{hit}"
    return None


# ---------- tier-1 mechanical (mirrors v2) ----------

def tier1_classify(c):
    raw = (c.get("content") or {}).get("rendered", "")
    text = strip_html(raw)
    author = c.get("author_name", "") or ""
    url_field = (c.get("author_url") or "").strip()
    all_text = f"{text} {author} {url_field}".lower()
    words = len(text.split())
    link_in_content = "<a" in raw

    if re.search(r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u2705\u274C\u27A1]", author):
        return "emoji-author"
    for h in SPAM_HOSTS:
        if h.lower() in all_text:
            return f"host:{h}"
    if re.search(r"[\u0400-\u04FF]", all_text) and (link_in_content or url_field):
        return "cyrillic+link"
    if link_in_content and words <= 15:
        return "link-only"
    if url_field and re.fullmatch(r"[a-z]{20,}", re.sub(r"\s+", "", text or "x" * 99)):
        return "gibberish+junkurl"
    return None


# ---------- tier-2: the decision engine ----------

def engine_fail_key():
    return os.path.expanduser("~/.hermes/.env")


def get_key():
    for line in open(engine_fail_key()):
        if line.startswith("OLLAMA_API_KEY="):
            return line.strip().split("=", 1)[1]
    raise RuntimeError("OLLAMA_API_KEY not found")


def decide(state, attempts=3):
    body = {"model": MODEL, "state": state, "questions": Q}
    last = None
    for attempt in range(attempts):
        try:
            req = urllib.request.Request(
                OLLAMA_URL, data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json",
                         "Authorization": f"Bearer {get_key()}"})
            with urllib.request.urlopen(req, timeout=60) as r:
                out = json.loads(r.read())
            return {k: round(v.get("noul", -1), 4) for k, v in out["answers"].items()}
        except Exception as e:
            last = e
            time.sleep(2)
    raise RuntimeError(f"engine failed after {attempts} attempts: {last}")


def engine_decide(c):
    """Full vector for a comment, or raise."""
    title, excerpt = "", ""
    if c.get("post"):
        title, excerpt = fetch_post(c["post"])
    state = (
        f"Blog comment under moderation.\n"
        f"parent post title: {title or '(unavailable)'}\n"
        f"parent post opening: {excerpt}\n"
        f"comment author name: {c.get('author_name', '') or '(none)'}\n"
        f"comment author URL field: {(c.get('author_url') or '').strip() or '(none)'}\n"
        f"comment body:\n{strip_html((c.get('content') or {}).get('rendered', ''))[:2000]}"
    )
    return decide(state)


def decide_action(v, url_field, has_body_link):
    """The calibrated production rule. Returns (verdict, reason, confidence-echo)."""
    mx = max(v[ch] for ch in SPAM_CH)
    cut = LINK_CUT if (has_body_link or (url_field or "").strip()) else SPAM_CUT
    if mx >= cut:
        return "SPAM", f"engine:{mx:.2f}", mx
    if v["genuine"] >= APPROVE_GEN:
        return "APPROVE", f"gen={v['genuine']:.2f}", v["genuine"]
    return "REVIEW", f"mx={mx:.2f} gen={v['genuine']:.2f}", mx


# ---------- alert ----------

def mm_alert(text):
    hook = os.environ.get("MM_JANITOR_WEBHOOK", "")
    if not hook:
        return False
    payload = json.dumps({"text": text}).encode()
    req = urllib.request.Request(hook, data=payload,
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=15)
        return True
    except Exception as e:
        print(f"MM alert failed: {e}", file=sys.stderr)
        return False


# ---------- main ----------

def main():
    enforce = "--enforce" in sys.argv
    limit = None
    if "--limit" in sys.argv:
        limit = int(sys.argv[sys.argv.index("--limit") + 1])

    comments = fetch_comments("hold")
    if limit:
        comments = comments[:limit]

    if not comments:
        r = subprocess.run(
            ["curl", "-s", "-i", "-u", AUTH, "-o", "/dev/null", "-w",
             "%{http_code}", f"{BASE}/comments?per_page=1&status=hold"],
            capture_output=True, text=True, timeout=45)
        http_code = r.stdout.strip()
        if http_code.startswith("2"):
            print(f"[{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}] "
                  f"hold queue empty (HTTP {http_code}) — nothing to do")
            return
        print(f"[{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}] "
              f"FATAL: site unreachable (HTTP {http_code}) — no purge performed")
        sys.exit(1)

    hosts = spam_host_memory()
    results = Counter()
    review_list = []
    failures = []
    engine_error = None

    for c in comments:
        cid = c["id"]
        verdict, reason = None, ""

        t1 = tier1_classify(c)
        if t1:
            verdict, reason = "SPAM", t1
        else:
            # exact host memory first (zero-cost kill), engine next,
            # family-host corroboration last
            hm0 = host_match(c.get("author_url", ""), hosts)
            if hm0:
                verdict, reason = "SPAM", hm0
            else:
                try:
                    v = engine_decide(c)
                except Exception as e:
                    engine_error = str(e)[:120]
                    failures.append((cid, "engine"))
                    review_list.append((c, "ENGINE_FAIL", engine_error, 0))
                    continue
                has_body_link = "<a" in (c.get("content") or {}).get("rendered", "")
                hmf = host_match(c.get("author_url", ""), hosts, v, has_body_link)
                if hmf and hmf.startswith("spam-host-family:"):
                    verdict, reason = "SPAM", hmf
                elif hmf:  # review-host-family: eyeball in digest
                    verdict, reason = "REVIEW", hmf
                else:
                    verdict, reason, _ = decide_action(
                        v, (c.get("author_url") or "").strip(), has_body_link)

        if verdict == "SPAM":
            if enforce:
                if put_comment(cid, "spam"):
                    results["spammed"] += 1
                else:
                    failures.append((cid, "PUT failed"))
                    print(f"FAIL: {cid} not marked", flush=True)
            else:
                results["would-spam"] += 1
        elif verdict == "APPROVE":
            if enforce:
                if put_comment(cid, "approved"):
                    results["approved"] += 1
                else:
                    failures.append((cid, "approve PUT failed"))
                    print(f"FAIL: {cid} approve PUT failed", flush=True)
            else:
                results["would-approve"] += 1
        else:
            results["review"] += 1
            review_list.append((c, verdict, reason, 0))

    mode = "ENFORCE" if enforce else "DRY-RUN"
    print(f"[{datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}] {mode}: "
          f"{len(comments)} held | spam {results['spammed' if enforce else 'would-spam']} | "
          f"approve {results['approved' if enforce else 'would-approve']} | "
          f"review {results['review']} | failures {len(failures)}")

    for c, v, reason, conf in review_list:
        text = strip_html((c.get("content") or {}).get("rendered", ""))[:200]
        print(f"REVIEW id={c['id']} {c['date'][:10]} author={c.get('author_name')!r} "
              f"{v} {reason}")
        print(f"   {text}")

    if engine_error:
        print(f"FAIL: engine endpoint ({MODEL}) unreachable — fail-closed, "
              f"{len(failures)} left in hold")

    if review_list or failures:
        lines = [f"**LobsterBlog janitor ({mode})** needs eyes: "
                 f"{results['review']} review, {len(failures)} failures."
                 f"{' (engine down — fail-closed)' if engine_error else ''}"]
        for c, v, reason, conf in review_list[:5]:
            link = f"https://www.lobsterblog.com/wp-admin/comment.php?action=editcomment&c={c['id']}"
            lines.append(f"- [{c['id']}]({link}) {c.get('author_name')!r} — {v} — {reason[:80]}")
        mm_alert("\n".join(lines))

    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M")
    with open(LOGFILE, "a") as f:
        f.write(f"| {stamp} | {mode} | {len(comments)} | "
                f"{results['spammed' if enforce else 'would-spam']} | "
                f"{results['approved' if enforce else 'would-approve']} | "
                f"{results['review']} | {len(failures)} |\n")


if __name__ == "__main__":
    main()