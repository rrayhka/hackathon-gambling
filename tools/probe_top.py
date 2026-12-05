import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import requests

HDR = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
}
PARKED_RE = re.compile(
    r"(domain is for sale|buy this domain|sedoparking|afternic|hugedomains|internetpositif|trustpositif|situs diblokir)",
    re.I,
)
KWS = [
    "slot", "rtp", "deposit", "withdraw", "pragmatic", "pg soft",
    "togel", "toto", "pagcor", "bonus", "link alternatif", "maxwin",
    "gacor", "livechat", "jackpot", "mahjong",
]


def probe_one(c: dict):
    d = c["root_domain"]
    try:
        r = requests.get(f"https://{d}/", headers=HDR, timeout=7, allow_redirects=True)
        if r.status_code != 200 or len(r.text) < 2500:
            return None
        txt = r.text.lower()
        if PARKED_RE.search(txt[:8000]):
            return None
        has_kw = sum(1 for k in KWS if k in txt)
        if has_kw < 4:
            return None
        has_apk = ".apk" in txt
        has_tr = bool(re.search(r"G-[A-Z0-9]{6,12}|GTM-[A-Z0-9]{5,10}|ca-pub-|fbq\(|tawk\.to|livechat|lc\.chat", r.text))
        has_legal = any(k in txt for k in ["pagcor", "bmm", "curacao", "mga", "18+", "lisensi"])
        score = has_kw + (3 if has_apk else 0) + (3 if has_tr else 0) + (2 if has_legal else 0)
        c_out = dict(c)
        c_out["probe_score"] = score
        c_out["probe_kw"] = has_kw
        c_out["probe_apk"] = has_apk
        c_out["probe_tr"] = has_tr
        c_out["probe_leg"] = has_legal
        return c_out
    except Exception:
        return None


def main():
    seen_p = Path("seen_domains.json")
    seen_set = set(json.loads(seen_p.read_text(encoding="utf-8"))) if seen_p.exists() else set()

    data = json.load(open("discovered_candidates.json", encoding="utf-8"))
    picks = [c for c in data["candidates"] if c["root_domain"] not in seen_set]
    to_probe = picks[:150]
    print(f"Probing {len(to_probe)} NEW candidates in parallel (25 workers)...")

    live_scored = []
    with ThreadPoolExecutor(max_workers=25) as ex:
        futs = {ex.submit(probe_one, c): c for c in to_probe}
        for fut in as_completed(futs):
            c = futs[fut]
            seen_set.add(c["root_domain"])
            res = fut.result()
            if res:
                live_scored.append(res)
                print(
                    f"  LIVE 200 | sc={res['probe_score']:2d} | {res['root_domain']:28s} | "
                    f"kw={res['probe_kw']:2d} | apk={str(res['probe_apk']):5s} | "
                    f"tr={str(res['probe_tr']):5s} | leg={str(res['probe_leg']):5s} | {res['title'][:40]}"
                )

    live_scored.sort(key=lambda x: x["probe_score"], reverse=True)
    with open("top_live_candidates.json", "w", encoding="utf-8") as f:
        json.dump(live_scored, f, indent=2, ensure_ascii=False)
    seen_p.write_text(json.dumps(sorted(seen_set), indent=2), encoding="utf-8")
    print(f"\nSaved {len(live_scored)} LIVE HTTP 200 high-signal candidates to top_live_candidates.json (seen cache: {len(seen_set)})")


if __name__ == "__main__":
    main()
