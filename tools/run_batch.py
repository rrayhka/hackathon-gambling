import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from collect import collect_target
from build_dossier import build_submission

TARGETS = [
    "ketuaslotnusantara.com",
    "migastotolive.com",
    "power138login.com",
    "rtpgaruda4dhoki.com",
    "pajaktotoindo.com",
]


def main():
    disc = json.loads(Path("discovered_candidates.json").read_text(encoding="utf-8"))
    by_root = {c["root_domain"]: c for c in disc.get("candidates", [])}

    summaries = []
    for dom in TARGETS:
        meta = by_root.get(dom, {})
        ev_dir = Path("evidence") / dom
        sub_dir = Path("submissions") / dom
        collect_target(dom, initial_url=f"https://{dom}/", urlscan_meta=meta, out_dir=ev_dir)
        s = build_submission(ev_dir / "evidence.json", sub_dir)
        summaries.append(s)

    Path("submissions/SUMMARY.json").write_text(
        json.dumps(summaries, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print("\n=== BATCH SUBMISSION SUMMARY ===")
    total_capped = 0
    for i, s in enumerate(summaries, 1):
        mult = 1.0 if i <= 4 else 0.5
        eff = s["capped_points"] * mult
        total_capped += eff
        print(
            f"{i}. {s['seed_domain']:26s} | pages={s['pages']} | claims={s['claims_count']:2d} | "
            f"raw={s['raw_points']:2d} | cap={s['capped_points']:2d} (x{mult} => {eff:4.1f}) | "
            f"cluster={s['cluster_count']:2d} | VERIFIED={s['verified']}"
        )
    print(f"Estimated Total Effective Score (if first reporter): {total_capped:.1f} pts")


if __name__ == "__main__":
    main()
