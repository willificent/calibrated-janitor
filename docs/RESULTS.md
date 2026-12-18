# Jev/Clef Decision Engine — LobsterBlog Janitor v3

**Date:** 2026-10-22/23 (America/Chicago)
**Engine:** clef:27b-cloud (Cloudflare decision model — the "Jev"-family
article William sent 10-19 — via https://ollama.com/v1/systemone)
**Engine update 2026-12-18:** production gate now runs `clef-2` (Cloudflare, Qwen4-35B-A3B base). Numbers below were measured on `clef:27b-cloud` unless noted.
**Author:** Telson, from William's request: no human in the loop on comment
moderation; replace self-reported gemma4 confidence with calibrated
decision-model probabilities; derive the auto-accept cutoff from data.

## Why the engine, structurally

`/v1/systemone` returns **calibrated noul probabilities with zero generated
text**: no JSON parsing, no hedge-to-REVIEW drift, ~0.5-1.0s per comment
(~545 input tokens, 0 output). The decision space is *declared* — five
questions in one pass — and thresholds live in code, not vibes. The key
prompting lesson carries over from the gate pilot: precedent rules go in
**criteria descriptions**, not instructions.

The five questions:
| Question | What it separates |
|---|---|
| `spam` | overall spam likelihood |
| `promotional` | is placing a link/promo the comment's PRIMARY purpose |
| `template` | machine-generated praise-skeleton paraphrase vs authentic writing |
| `topical` | engages the specific post (do NOT treat topicality as proof of genuineness) |
| `genuine` | authentic human reader |

Single-channel failure mode observed: the sincere-slop campaign
("the X framing is sharp/apt" + commercial author URL + rotating names)
scores topical=0.77+/mid-band on raw spam and slips through a naive
"spam cutoff" — which is exactly what wedges gemma4/v2 into REVIEW.
The combined vector separates it.

## Calibration corpus (2026-10-22 state)

| Class | n | Source |
|---|---|---|
| gold_spam_mech | 179 | spam-queue items caught by deterministic tier-1 |
| gold_spam_slop | 36 | spam-queue items with NO mechanical signal (gemma4-confident or William's manual marks) |
| gold_negative | 21 | constructed genuine-reader distribution (see below) |
| hold_live | 10 | real queue items awaiting manual review (unlabeled validation) |
| adversarial | 12 | engineered borderline cases |

**Gold negatives were constructed, not mined: approved=0 since blog
launch means no real genuine comments exist.** 22 crafted negatives cover
the risk surface: disagreement, personal anecdotes, ESL phrasing,
terse one-liners, sarcasm, off-topic-but-human questions, a reader WITH
an author URL, nitpicks with corrections, product names without links,
an emoji, a link-dropping genuine author (deliberately ambiguous).

## The decision function (installed in v3)

```
1. tier-1 mechanical   -> SPAM (unchanged, proven)
2. exact host memory   -> SPAM (host seen in spam queue)
3. engine vector:
     max(spam, promotional, template) >= 0.50      -> SPAM
       (uses 0.55 when a link is present anywhere)
     genuine >= 0.70 (no link/URL requirements beyond tier-1) -> APPROVE
     else                                          -> hold + REVIEW digest
4. family-host memory  -> SPAM if registered-domain kin + engine
                          corroboration (anti-spam max >= 0.35 or body link)
                          else REVIEW (cheap eyeball)
```

## Numbers

3-channel OR sweep (spam/promotional/template):

| cut | slop recall | mech recall | negative FP |
|---|---|---|---|
| 0.40 | 0.97 | 1.00 | **0/21** |
| 0.50 (chosen) | 0.94 | 0.99 | **0/21** |
| 0.60 | 0.94 | 0.99 | 0/21 |

Class separation on anti-spam max: worst gold spam = **0.55**, worst
genuine negative = **0.35**. Cut 0.50 sits dead center of the gap.

The two sub-0.40 slop misses (id 1099, 1124) both carry pixal3d.info —
already-adjudicated campaign host, killed by host memory in step 2.
Effective slop recall with host memory: **36/36**.

Approve gate: all 215 gold spam ≤ 0.66 genuine; gate at 0.70 closes spam
out by construction. Adversarial and negative approve tests: 20/21 approve
(the refused one is the deliberate link-drop; adv01 subscribe-link and
adv06 token-pitch correctly SPAM; adv10 study-cite and adv12 real-reader-
with-URL correctly REVIEW — human-digest-worthy, rare, correct).

## First live enforcement (2026-10-23 01:34 UTC)

DRY-RUN 17 held → spam 17, review 0, failures 0
ENFORCE 17 held → spam 17, review 0, failures 0
WP state read-back: hold 0, spam 1056 (+17), approved 0.
Zero manual touches. Zero delivery to William.

## Failure doctrine

- Engine endpoint down → **fail closed**: items stay in hold, cron wrapper
  posts the failure to MM. No gemma4 fallback — its over-hedging is what
  starved the approve channel and created William's review queue.
- Site unreachable → exit 1 (carried from v2).
- All-cut verdicts land as digest lines; if volume grows, the REVIEW
  channel is where a human glance costs seconds, not the default.

## Cost

~0.5s + 545 input tokens per engine-judged comment, 0 output tokens.
Queue volume is ~15-25/day; all slop-family items now die at host-memory
step (0 tokens). Model cost effectively ~10 engine passes/day.

## Files

- `lb-comment-janitor.py` (installed v3; workspace canonical)
- `lb-comment-janitor-v3.py` (copy kept)
- `lb-comment-janitor-v2-gemma4.py.bak` (rollback: swap back + restore skill note if ever needed)
- `build_corpus.py`, `corpus.json`, `posts.json` (rebuildable; posts cache avoids re-fetch)
- `sweep.py`, `scored.json` (score the corpus; resumable)
- `analyze.py`, `analyze2.py` (threshold + verdict + adversarial analysis)

## Next when genuine comments exist

When the first real human comments land (approved > 0), their vectors can
replace/augment the constructed negatives and tighted approve-gate calibration.
Flywheel (from v2, kept): approved commenters never moderate again.

## clef-2 recalibration (2026-12-18)

**Engine:** clef-2 (Cloudflare decision model, Qwen4-35B-A3B base; direct-call slug
`clef-2` on https://ollama.com/v1/systemone).
**Sweep:** 254-case corpus fully re-scored via `sweep_clef2.py` (6 worker threads, 40s,
0 errors) -> `scored-clef2.json`; original clef-1 vectors stay in `scored.json`.
12 adversarial probes re-run -> `adv-probes-clef2.json`.

| metric | clef:27b-cloud (cut 0.50/0.55) | clef-2 (cut 0.50/0.55) | clef-2 (cut 0.50/0.82) |
|---|---:|---:|---:|
| slop spam caught (with host memory) | 36/36 | 36/36 | 36/36 |
| slop spam, engine alone | 35/36 | 29/36 | 12/36 |
| mech spam (tier-1) | 179/179 | 179/179 | 179/179 |
| false positives on 22 negatives | 0/22 | 1/22 | 0/22 |
| negatives auto-approved | 21/22 | 16/22 | 16/22 |
| adversarial false SPAM (genuine probes) | 0/12 | 1/12 (adv10 study-cite) | 0/12 |

**Threshold change:** `LINK_CUT` 0.55 -> **0.82**. Worst genuine-with-link score on the
anti-spam channels is 0.81 (adv10 study-cite link; negative n10_terse_with_link 0.78);
lowest engine-caught slop spam is 0.86 (id 1062). 0.82 sits in the gap. Slop recall
stays 36/36 because 27/36 are host-memory kills at zero token cost. `SPAM_CUT` stays
0.50 (worst link-free negative 0.45) and `APPROVE_GEN` stays 0.70 (all gold spam <=
0.65 genuine; 16/22 negatives approve, 6 REVIEW).

**Read:** clef-2 is softer than clef-1 on the slop-spam family (median anti-spam max
0.72 vs 0.94) and scores link-bearing genuine comments higher, so it produces more
REVIEW digest lines and fewer auto-approvals; no false SPAM once LINK_CUT is 0.82.
It also catches one designed-spam probe clef-1 approved (adv11 slop-nolink).