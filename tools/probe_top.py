import json
import re
from pathlib import Path
import requests

seen_p = Path("seen_domains.json")
seen_set = set(json.loads(seen_p.read_text(encoding="utf-8"))) if seen_p.exists() else set()

data = json.load(open("discovered_candidates.json", encoding="utf-8"))
hdr = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
}
picks = []
for c in data["candidates"]:
    d = c["root_domain"]
    if d in seen_set:
        continue
    if re.search(
        r"(slot|toto|togel|bet|88|138|168|77|99|4d|play|rtp|gacor|live|kurir89|pajak|garuda|dewa|zia|power|hoki|jitu|win|cuan|jp|indo)",
        d,
    ):
        if not d.endswith((".dev", ".br", ".gov", ".edu", ".ac.id")):
            picks.append(c)

print(f"NEW dedicated judol candidates to probe: {len(picks)}")
live_scored = []
for c in picks[:25]:
    d = c["root_domain"]
    seen_set.add(d)
    try:
        r = requests.get(f"https://{d}/", headers=hdr, timeout=8, allow_redirects=True)
        txt = r.text.lower()
        has_kw = sum(
            1
            for k in [
                "slot", "rtp", "deposit", "withdraw", "pragmatic",
                "pg soft", "togel", "pagcor", "bonus", "link alternatif",
            ]
            if k in txt
        )
        has_apk = ".apk" in txt
        has_tr = bool(
            re.search(
                r"G-[A-Z0-9]{6,12}|GTM-[A-Z0-9]{5,10}|ca-pub-|fbq\(|tawk\.to|livechat|lc\.chat",
                r.text,
            )
        )
        has_legal = any(k in txt for k in ["pagcor", "bmm", "curacao", "mga", "18+", "lisensi"])
        score = has_kw + (3 if has_apk else 0) + (3 if has_tr else 0) + (2 if has_legal else 0)
        title = c["title"][:42]
        print(
            f"LIVE {r.status_code} | sc={score:2d} | {d:28s} | len={len(r.text):6d} | kw={has_kw:2d} | apk={str(has_apk):5s} | tr={str(has_tr):5s} | leg={str(has_legal):5s} | {title}"
        )
        if r.status_code == 200 and has_kw >= 4 and len(r.text) > 3000:
            c["probe_score"] = score
            live_scored.append(c)
    except Exception as e:
        print(f"ERR      | -- | {d:28s} | {str(e)[:50]}")

live_scored.sort(key=lambda x: x["probe_score"], reverse=True)
with open("top_live_candidates.json", "w", encoding="utf-8") as f:
    json.dump(live_scored, f, indent=2, ensure_ascii=False)
seen_p.write_text(json.dumps(sorted(seen_set), indent=2), encoding="utf-8")
print(f"\nSaved {len(live_scored)} live high-signal candidates to top_live_candidates.json (total seen cache: {len(seen_set)})")
