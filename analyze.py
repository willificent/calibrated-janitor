#!/usr/bin/env python3
"""Threshold analysis for the Jev/Clef janitor engine.

Gold: gold_spam_mech + gold_spam_slop = POSITIVE (spam)
      gold_negative                    = NEGATIVE (protect)
Goal: rule vector with >=99% spam recall, 0 false positives on negatives,
      and clean verdicts on hold_live (report separately).
Sweep: single-channel cutoffs, OR-combos, and score weights.
"""
import json, os, itertools, statistics as st

WS = os.environ.get("JANITOR_WORKDIR", os.path.dirname(os.path.abspath(__file__)))
CH = ["spam","promotional","template","topical","genuine"]
POS = {"gold_spam_mech","gold_spam_slop"}
NEG = {"gold_negative"}

def load():
    rows = json.load(open(os.path.join(WS,"scored.json")))
    ok = [r for r in rows if "error" not in r.get("v",{})]
    return ok

def dist(rows, cls):
    vs = [r["v"] for r in rows if r["class"]==cls]
    out = {}
    for ch in CH:
        vals = sorted(v[ch] for v in vs)
        out[ch] = {
            "n": len(vals),
            "mean": round(st.mean(vals),3),
            "p05": round(vals[int(0.05*len(vals))],3),
            "median": round(st.median(vals),3),
            "p95": round(vals[min(len(vals)-1,int(0.95*len(vals)))],3),
            "min": vals[0], "max": vals[-1],
        }
    return out

def show(dist_map, title):
    print(f"\n== {title} ==")
    print(f"{'channel':12s} {'mean':>6s} {'p05':>6s} {'med':>6s} {'p95':>6s} {'min':>6s} {'max':>6s}")
    for ch in CH:
        d = dist_map[ch]
        print(f"{ch:12s} {d['mean']:6.2f} {d['p05']:6.2f} {d['median']:6.2f} {d['p95']:6.2f} {d['min']:6.2f} {d['max']:6.2f}")

def main():
    rows = load()
    print(f"scoring rows: {len(rows)}")

    d_mech  = dist(rows,"gold_spam_mech")
    d_slop  = dist(rows,"gold_spam_slop")
    d_neg   = dist(rows,"gold_negative")
    show(d_mech,"gold_spam_mech (mechanically-caught spam)")
    show(d_slop,"gold_spam_slop (NO mechanical signal — the hard class)")
    show(d_neg,"gold_negative (constructed genuine readers)")

    # ---- OR-rule sweep: SPAM if any channel >= cut (per-channel) ----
    pos = [r["v"] for r in rows if r["class"] in POS]
    neg = [r["v"] for r in rows if r["class"] in NEG]
    print("\n\n== OR-rule threshold sweep (spam if ANY channel >= cut) ==")
    print(f"{'cut':>5s} | {'slop-recall':>11s} | {'mech-recall':>11s} | {'neg-FP':>7s}")
    grid = [0.3,0.4,0.5,0.55,0.6,0.65,0.7,0.75,0.8,0.85,0.9]
    for cut in grid:
        sr = sum(1 for v in [r["v"] for r in rows if r["class"]=="gold_spam_slop"] if any(v[c]>=cut for c in CH))
        mr = sum(1 for v in [r["v"] for r in rows if r["class"]=="gold_spam_mech"] if any(v[c]>=cut for c in CH))
        fp = sum(1 for v in neg if any(v[c]>=cut for c in CH))
        print(f"{cut:5.2f} | {sr}/36 = {sr/36:.2f} | {mr}/179 = {mr/179:.2f} | {fp}/21 = {fp/21:.2f}")

    # ---- which negatives are the danger cases? ----
    print("\n\n== NEGATIVE danger ranking (max channel value per negative) ==")
    danger = sorted(neg, key=lambda v: -max(v.get(c,0) for c in ["spam","promotional","template"]))
    for i,v in enumerate(danger[:21]):
        mx = max(v[c] for c in CH)
        # find the item record
        rec = next(r for r in rows if (r["class"]=="gold_negative") and r["v"] is v)
        body = next(c["text"] for c in json.load(open(os.path.join(WS,"corpus.json"))) if c["id"]==rec["id"])
        print(f"{i+1:2d}. max={mx:4.2f}  spam={v['spam']:.2f} promo={v['promotional']:.2f} tmpl={v['template']:.2f} top={v['topical']:.2f} gen={v['genuine']:.2f}")
        print(f"     {body[:110]}")

    # ---- slop misses at candidate cut 0.6 ----
    print("\n\n== gold_spam_slop MISSED at cut=0.60 ==")
    for r in rows:
        if r["class"]!="gold_spam_slop": continue
        v=r["v"]
        if not any(v[c]>=0.6 for c in CH):
            print(f"  id={r['id']} spam={v['spam']:.2f} promo={v['promotional']:.2f} tmpl={v['template']:.2f} top={v['topical']:.2f} gen={v['genuine']:.2f}")
            print(f"     {(r['author'] or '')[:22]!r} {(r['url'] or '')[:42]!r}")
            body = next((c["text"] for c in json.load(open(os.path.join(WS,"corpus.json"))) if c["id"]==r["id"]), "")
            print(f"     {body[:100]}")

    # ---- hold_live verdicts at candidate cut ----
    print("\n\n== hold_live verdicts at cut=0.60 ==")
    for r in rows:
        if r["class"]!="hold_live": continue
        v=r["v"]
        spam_hit = any(v[c]>=0.6 for c in ["spam","promotional","template"])
        print(f"  id={r['id']} {'SPAM' if spam_hit else 'approve-band'} spam={v['spam']:.2f} promo={v['promotional']:.2f} tmpl={v['template']:.2f} top={v['topical']:.2f} gen={v['genuine']:.2f}")
        print(f"     {(r['author'] or '')[:22]!r} {(r['url'] or '')[:42]!r} | {(r['v'].get('_note',''))}")

if __name__ == "__main__":
    main()