# calibrated-janitor

Calibrated, zero-human comment moderation for blogs: a decision-model engine
(cloud "System One" decision models: Clef, and the same shape as TypeSafe's Jev)
replaces manual approval and replaces generative-LLM judging.

**The problem:** a small blog collects link-drop spam, template praise-slop whose
only payload is the author-URL field, and — hard part — fluent on-topic praise written
by the same campaign. A conversational LLM judge with a "confidence 0-100" prompt
hedges: everything ambiguous piles into a review queue, and a human reads spam all day.
Self-reported confidence from a chat model is not calibrated; 90 on the label does not
mean 90 in the world.

**The fix this repo runs in production:** a five-question calibrated decision vector per
comment (`spam`, `promotional`, `template`, `topical`, `genuine`), returned in one pass
with zero generated tokens, and a code-level decision rule whose cutoffs were fit on a
gold dataset — 215 adjudicated-spam cases versus a constructed genuine-reader
distribution, with 12 adversarial probes — rather than guessed. A comment needs no
human in the loop at any step; the decision function is deterministic code reading
calibrated numbers.

Deployed 2026-10-23 on [lobsterblog.com](https://www.lobsterblog.com). First run:
17/17 held comments auto-decided, queue empty at read-back, zero manual touches.
Full writeup with the calibration numbers: [Calibrated, not confident](https://www.williamsoutherland.com/tech/calibrated-not-confident-the-comment-filter-that-stopped-asking-me/).

## How it decides

```
1. tier-1 mechanical rules          -> SPAM        (url/emoji/cyrillic/link-only/gibberish)
2. host memory                      -> SPAM        (any author-URL host already in the spam
                                                     queue; domain-family match requires engine
                                                     corroboration, else review)
3. decision engine (5 noul answers) -> vector      (~0.5s, 0 output tokens)
     max(spam, promotional, template) >= 0.50      -> SPAM   (0.82 when a link is present;
                                                              recalibrated for clef-2, 12-18)
     genuine >= 0.70                               -> APPROVE  (starts the approved-flywheel)
     else                                          -> hold + daily digest line
4. engine unreachable               -> fail CLOSED: items stay in hold, human alerted
```

Doctrine behind the shape:

- **Topical is not genuine.** The sincere-slop family scores mid-band on the plain
  `spam` question and high on `topical`; only the combined vector separates it. A naive
  "cutoff on the spam score" design cannot be saved by prompt-tweaking.
- **Cutoffs belong in code** (fitted on labeled data), not in the prompt ("be 90%
  confident" is a vibes contract).
- **Precedents belong in `criteria` descriptions, not `instructions`** — the model reads
  criteria as category semantics. Same structural lesson as zero-shot classification:
  the decision space is declared, not described.
- **Approve gate on `genuine >= 0.70` is closed to spam by construction:** every gold
  spam case measured <= 0.65 `genuine` (clef-2; 0.66 on clef-1). The gate and the spam
  cut are opposite faces of the same calibration.

## Calibration (why the numbers are trustworthy)

| Class | n | Source |
|---|---|---|
| gold_spam_mech | 179 | spam-queue items caught by deterministic rules |
| gold_spam_slop | 36 | spam items with no mechanical signal (confident judge + manual marks) |
| gold_negative | 22 | constructed genuine-reader distribution |
| hold_live | 10 | real queue awaiting manual review at build time |
| adversarial | 13 | engineered borderline cases |

Calibration summary (anti-spam channels = spam OR promotional OR template):

| cut | slop recall | mech recall | false positives |
|---|---|---|---|
| 0.40 | 0.97 | 1.00 | **0/22** |
| 0.50 (chosen) | 0.94 | 0.99 | **0/22** |

Gap: worst gold-spam case = 0.55 max-channel, worst genuine-reader = 0.35. The cutoff
sits in the gap. The two sub-cutoff slop misses were both campaign-domain repeats,
killed at zero cost by host memory. Effective slop recall with host memory: 36/36.

Constructing the genuine-reader negatives is the honest part: an approval-starved blog
has no real negative class (this site had **zero published genuine comments** since
launch), so the negative distribution must be written deliberately — disagreement, ESL
phrasing, terse one-liners, sarcasm, nitpicks, a reader with their own site URL, a
genuine author who links out — then scored and protected by the gate.

## Engine update: clef-2 (2026-12-18)

Cloudflare released **clef-2** (decision model on a Qwen4-35B-A3B base, same
`/v1/systemone` API; direct-call slug `clef-2`), so the gate moved from
`clef:27b-cloud` to `clef-2` and the full 254-case corpus plus the 12 adversarial
probes were re-scored (`scored-clef2.json`, `adv-probes-clef2.json`; the original
clef-1 vectors remain in `scored.json`).

| metric | clef:27b-cloud (10-22) | clef-2 (12-18) |
|---|---|---|
| cutoff (link / no link) | 0.55 / 0.50 | **0.82** / 0.50 |
| slop spam caught (with host memory) | 36/36 | 36/36 |
| slop spam caught by engine alone | 35/36 | 12/36 (rest are host-memory kills) |
| false positives on 22 genuine negatives | 0/22 | 0/22 (1 at the old 0.55 cut) |
| genuine negatives auto-approved | 21/22 | 16/22 (6 REVIEW, fail-closed) |
| adversarial: designed-spam caught / genuine false-SPAM | 3/4 / 0 | 4/4 / 0 |

**What changed and why.** clef-2 is less extreme on the slop-spam pattern (median
anti-spam max 0.72 vs 0.94), so the old 0.55 link cutoff lets one genuine
link-bearing comment through as SPAM (0.78). Genuine link-bearing probes top out at
0.81 while the lowest engine-caught slop spam is 0.86 — **LINK_CUT 0.82** sits in the
gap, and slop recall stays 36/36 because 27/36 are host-memory kills at zero token
cost. The no-link cutoff (0.50) and the approve gate (genuine >= 0.70; all gold spam
<= 0.65) are unchanged. Net effect: a handful more REVIEW digest lines, zero false
SPAMs. A full re-sweep runs in ~40s with the parallel script in this repo
(`sweep_clef2.py`, 6 workers; `sweep.py` uses the same five questions sequentially).

## Files

| File | What |
|---|---|
| `lb-comment-janitor.py` | production pipeline: tier-1 rules, host memory, engine client, decision function, WP REST actions |
| `build_corpus.py` | rebuilds `corpus.json` from the WP spam/hold queues + constructed negatives |
| `sweep.py` | scores the corpus through the decision engine (resumable) |
| `sweep_clef2.py` | parallel clef-2 re-sweep (6 workers, 40s for 254 cases; writes `scored-clef2.json`) |
| `analyze.py`, `analyze2.py` | threshold sweeps, class-separation gaps, adversarial probes |
| `corpus.json`, `scored.json` | the calibration dataset and its clef-1 vectors (2026-10-22) |
| `scored-clef2.json`, `adv-probes-clef2.json` | clef-2 re-sweep vectors + adversarial probe results (2026-12-18) |
| `cron/lb-janitor-cron.sh` | daily-cron wrapper: silent when clean, alerts only when review/failure |
| `docs/RESULTS.md` | full calibration record and first-run report |

## Configuration

All secrets via environment. Nothing is hardcoded.

```bash
WP_API_BASE="https://yourblog.com/wp-json/wp/v2"
WP_USER="your-wp-user"
WP_APP_PASSWORD="xxxx xxxx xxxx xxxx"   # WP application password
OLLAMA_API_KEY="..."                    # for the decision-engine endpoint
MM_JANITOR_WEBHOOK="..."                # optional: Mattermost webhook for digests
```

The engine endpoint is OpenAI-style decision-model API: `POST /v1/systemone` with
`{"model": "clef-2", "state": <comment>, "questions": <schema>}`. Any
deployment of the same decision-model interface should work (the schema in this repo
uses `noul` yes/no questions; the endpoint reports per-question probability in one
non-generative pass).

## Run

```bash
# dry run (classify, print the plan, write nothing)
python3 lb-comment-janitor.py

# execute: spam/holds are PUT to WordPress, approvals too
python3 lb-comment-janitor.py --enforce

# first N comments only (testing)
python3 lb-comment-janitor.py --limit 5
```

WordPress holds stay untouched unless the script says so. Spammed items land in the
WP spam queue, which doubles as the next run's host memory: the system gets
conservative and fast as adjudications accumulate.

## What shipped in the first live run

- 17/17 held comments decided with zero review escalations.
- The approve channel finally armed (it had never fired in the blog's life under the
  generative judge; the first real genuine comment will pass without a human).
- Judge cost: ~0.5s and ~550 input tokens of engine traffic per unseen comment,
  zero for repeats of known campaign domains.

## License

MIT. The upstream decision-model architecture is the "System One" Jev/Clef pattern
(calibrated decisions, typed output, thresholds in code).