import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from collect import query_urlscan_cluster, extract_brand_token
from build_dossier import build_submission

TARGETS = [
    "ketuaslotnusantara.com",
    "migastotolive.com",
    "power138login.com",
    "rtpgaruda4dhoki.com",
    "pajaktotoindo.com",
]


def main():
    summaries = []
    for dom in TARGETS:
        ev_path = Path("evidence") / dom / "evidence.json"
        if not ev_path.exists():
            print(f"[skip] missing {ev_path}")
            continue
        ev = json.loads(ev_path.read_text(encoding="utf-8"))
        title = ev.get("html_analysis", {}).get("title", "")
        brand = extract_brand_token(dom, title)
        print(f"[*] Refreshing clean cluster for {dom} (brand='{brand}')...")
        rel = query_urlscan_cluster(
            dom,
            ip=ev.get("primary_ip", ""),
            asn=ev.get("ip_info", {}).get("as", ""),
            title=title,
            fav_hash=ev.get("favicon", {}).get("mmh3"),
        )
        ev["cluster_domains"] = [info for d, info in rel.items() if d != dom]
        ev_path.write_text(json.dumps(ev, indent=2, ensure_ascii=False), encoding="utf-8")
        s = build_submission(ev_path, Path("submissions") / dom)
        summaries.append(s)

    Path("submissions/SUMMARY.json").write_text(
        json.dumps(summaries, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print("\n=== CLEANED FINAL SUBMISSION SUMMARY ===")
    total_eff = 0.0
    for i, s in enumerate(summaries, 1):
        mult = 1.0 if i <= 4 else 0.5
        eff = s["capped_points"] * mult
        total_eff += eff
        print(
            f"{i}. {s['seed_domain']:26s} | pages={s['pages']} | claims={s['claims_count']:2d} | "
            f"raw={s['raw_points']:2d} | cap={s['capped_points']:2d} (x{mult} => {eff:4.1f}) | "
            f"cluster={s['cluster_count']:2d} | VERIFIED={s['verified']}"
        )
    print(f"Estimated Total Effective Score (if first reporter): {total_eff:.1f} pts")


if __name__ == "__main__":
    main()
