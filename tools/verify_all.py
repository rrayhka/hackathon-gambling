import json
from pathlib import Path
from pypdf import PdfReader

key = ""
env_p = Path(".env")
if env_p.exists():
    for line in env_p.read_text(encoding="utf-8").splitlines():
        if line.startswith("NETRA_API_KEY="):
            key = line.split("=", 1)[1].strip().strip('"').strip("'")

summary = json.loads(Path("submissions/SUMMARY.json").read_text(encoding="utf-8"))
summary.sort(key=lambda x: x["capped_points"], reverse=True)

print("=== FINAL PLAYBOOK CHECKLIST AUDIT ===")
total_eff = 0.0
all_global_ok = True
for idx, s in enumerate(summary, 1):
    dom = s["seed_domain"]
    c_path = Path(s["claims_path"])
    p_path = Path(s["pdf_path"])
    c_raw = c_path.read_text(encoding="utf-8")
    c_obj = json.loads(c_raw)
    reader = PdfReader(str(p_path))
    pdf_txt = "\n".join((pg.extract_text() or "") for pg in reader.pages)

    chk_seed = (c_obj["seed_domain"] == dom) and ("/" not in dom) and (not dom.startswith("www."))
    chk_ai = any("deepseek" in x.lower() for x in c_obj.get("ai_used", []))
    chk_pages = len(reader.pages) == 9 and all(len((pg.extract_text() or "").strip()) >= 40 for pg in reader.pages)
    chk_evpage = all(1 <= cl["evidence_page"] <= len(reader.pages) for cl in c_obj["claims"])
    chk_size = c_path.stat().st_size < 65536 and p_path.stat().st_size < 25 * 1024 * 1024
    chk_noleak = (not key) or (key not in c_raw and key not in pdf_txt)
    chk_clean_cl = all(not d.endswith((".sch.id", ".ac.id", ".go.id", ".edu", ".gov")) for d in c_obj.get("cluster_claim", []))
    all_ok = all([chk_seed, chk_ai, chk_pages, chk_evpage, chk_size, chk_noleak, chk_clean_cl])
    all_global_ok = all_global_ok and all_ok

    mult = 1.0 if idx <= 4 else 0.5
    eff = s["capped_points"] * mult
    total_eff += eff
    pts = s["capped_points"]
    n_cl = len(c_obj["claims"])
    n_dom = len(c_obj["cluster_claim"])
    kb = p_path.stat().st_size // 1024
    print(f"{idx}. {dom:26s} | pts={pts:2d} (x{mult}={eff:4.1f}) | claims={n_cl:2d} | cluster={n_dom:2d} | pdf={kb:4d}KB | ALL_PASS={all_ok}")

print(f"ALL 5 SUBMISSIONS PASSED CHECKLIST: {all_global_ok}")
print(f"TOTAL ESTIMATED SCORE (top 4 x1.0 + 5th x0.5): {total_eff:.1f} pts")
