#!/usr/bin/env python3
"""
Hackathon 303 — Standalone OSINT & Dossier CLI (Zero Agent Token Usage)
Menggunakan OSINT halaman publik + Netra DeepSeek API (.env) -> claims.json + Dossier PDF.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))

from collect import collect_target, clean_domain, load_env
from build_dossier import build_submission, ITEM_POINTS
from pypdf import PdfReader
import os

load_env()
DEFAULT_TEAM = os.environ.get("TEAM_NAME", "KDM VS Zeus")
DEFAULT_CONTACT = os.environ.get("TEAM_CONTACT", "khyar075@gmail.com")


def cmd_discover(args):
    import subprocess
    import discover as disc_mod
    print("[1/2] Mencari kandidat judol aktif via urlscan.io...")
    disc_mod.main(custom_queries=args.query, days=args.days)
    print("[2/2] Probing kandidat live teratas...")
    subprocess.run([sys.executable, "-u", str(ROOT / "tools" / "probe_top.py")], check=False)
    print("Selesai! Jalankan `.\judol auto --count 5` untuk langsung membuat dossier dari kandidat baru.")


def _load_urlscan_index() -> dict:
    p = ROOT / "discovered_candidates.json"
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    return {c["root_domain"]: c for c in data.get("candidates", [])}


def _update_summary():
    sub_root = ROOT / "submissions"
    if not sub_root.exists():
        return []
    summaries = []
    for d in sorted(sub_root.iterdir()):
        if not d.is_dir():
            continue
        c_path = d / "claims.json"
        pdf_path = d / f"dossier-{d.name}.pdf"
        if not c_path.exists() or not pdf_path.exists():
            continue
        c_obj = json.loads(c_path.read_text(encoding="utf-8"))
        pts_map = dict(ITEM_POINTS)
        pts_map.update({"ACT_TICKET": (3, "SEMI"), "ACT_ADUAN": (3, "SEMI"), "ACT_ACK": (4, "SEMI")})
        raw_pts = sum(pts_map.get(cl["item_code"], (0, ""))[0] for cl in c_obj.get("claims", []))
        reader = PdfReader(str(pdf_path))
        summaries.append({
            "seed_domain": c_obj["seed_domain"],
            "pdf_path": str(pdf_path),
            "claims_path": str(c_path),
            "pages": len(reader.pages),
            "claims_count": len(c_obj.get("claims", [])),
            "raw_points": raw_pts,
            "capped_points": min(20, raw_pts),
            "cluster_count": len(c_obj.get("cluster_claim", [])),
            "verified": True,
        })
    summaries.sort(key=lambda x: x["capped_points"], reverse=True)
    (sub_root / "SUMMARY.json").write_text(json.dumps(summaries, indent=2, ensure_ascii=False), encoding="utf-8")
    return summaries


def cmd_run(args):
    by_root = _load_urlscan_index()
    for raw_dom in args.domains:
        dom = clean_domain(raw_dom)
        if not dom:
            continue
        ev_dir = ROOT / "evidence" / dom
        sub_dir = ROOT / "submissions" / dom
        meta = by_root.get(dom, {})
        if not args.rebuild_only or not (ev_dir / "evidence.json").exists():
            collect_target(dom, initial_url=f"https://{dom}/", urlscan_meta=meta, out_dir=ev_dir)
        build_submission(ev_dir / "evidence.json", sub_dir, team_name=args.team, contact=args.contact)
    _update_summary()
    cmd_verify(args)


def cmd_hunt(args):
    """Sekali jalan: discover -> probe -> auto collect + Netra DeepSeek + PDF + verify."""
    print("=== [TAHAP 1/3] DISCOVER & PROBE KANDIDAT AKTIF ===")
    cmd_discover(args)
    print(f"\n=== [TAHAP 2/3] COLLECT OSINT + NETRA DEEPSEEK + GENERATE DOSSIER (count={args.count}) ===")
    cmd_auto(args)
    print("=== [TAHAP 3/3] SELESAI! File siap upload ada di folder submissions/<domain>/ ===")


def cmd_auto(args):
    top_p = ROOT / "top_live_candidates.json"
    if not top_p.exists():
        print("top_live_candidates.json belum ada. Jalankan dulu: python judol_cli.py discover")
        sys.exit(1)
    cands = json.loads(top_p.read_text(encoding="utf-8"))
    existing = {p.name for p in (ROOT / "submissions").iterdir() if p.is_dir()} if (ROOT / "submissions").exists() else set()
    picked = []
    for c in cands:
        d = c["root_domain"]
        if d in existing:
            continue
        if "malaysia" in (c.get("title") or "").lower():
            continue
        picked.append(d)
        if len(picked) >= args.count:
            break
    if not picked:
        print("Semua kandidat di top_live_candidates.json sudah diproses! Jalankan `discover` lagi untuk cari baru.")
        return
    print(f"Memproses {len(picked)} domain baru: {', '.join(picked)}")
    args.domains = picked
    args.rebuild_only = False
    cmd_run(args)


def cmd_add_ticket(args):
    dom = clean_domain(args.domain)
    sub_dir = ROOT / "submissions" / dom
    ev_path = ROOT / "evidence" / dom / "evidence.json"
    c_path = sub_dir / "claims.json"
    if not c_path.exists() or not ev_path.exists():
        print(f"Submission untuk {dom} belum ditemukan di {sub_dir}")
        sys.exit(1)
    c_obj = json.loads(c_path.read_text(encoding="utf-8"))
    # Remove existing ACT_* if replacing, or keep unique
    claims = [cl for cl in c_obj["claims"] if cl["item_code"] != args.type]
    claims.append({
        "item_code": args.type,
        "evidence_page": 9,
        "ref_id": args.ref_id.strip(),
    })
    c_obj["claims"] = claims
    c_path.write_text(json.dumps(c_obj, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[+] Menambahkan {args.type} (ref_id={args.ref_id}) pada halaman 9 di {c_path}")
    print("    Catatan: Sertakan bukti nomor tiket ini di halaman 9 PDF (rebuild PDF atau lampirkan di catatan).")
    _update_summary()


def cmd_set_team(args):
    sub_root = ROOT / "submissions"
    ev_root = ROOT / "evidence"
    if not sub_root.exists():
        print("Belum ada folder submissions/.")
        return
    count = 0
    for d in sorted(sub_root.iterdir()):
        if not d.is_dir():
            continue
        ev_path = ev_root / d.name / "evidence.json"
        if ev_path.exists():
            build_submission(ev_path, d, team_name=args.team, contact=args.contact)
            count += 1
    _update_summary()
    print(f"Selesai memperbarui team='{args.team}', contact='{args.contact}' pada {count} dossier.")


def cmd_verify(_args):
    key = ""
    env_p = ROOT / ".env"
    if env_p.exists():
        for line in env_p.read_text(encoding="utf-8").splitlines():
            if line.startswith("NETRA_API_KEY="):
                key = line.split("=", 1)[1].strip().strip('"').strip("'")

    summary = _update_summary()
    if not summary:
        print("Belum ada submission di folder submissions/.")
        return

    print("\n=== VERIFIKASI CHECKLIST PLAYBOOK HACKATHON 303 ===")
    total_eff = 0.0
    all_ok_global = True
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
        chk_clean = all(not d.endswith((".sch.id", ".ac.id", ".go.id", ".edu", ".gov")) for d in c_obj.get("cluster_claim", []))
        ok = all([chk_seed, chk_ai, chk_pages, chk_evpage, chk_size, chk_noleak, chk_clean])
        all_ok_global = all_ok_global and ok

        mult = 1.0 if idx <= 4 else 0.5
        eff = s["capped_points"] * mult
        total_eff += eff
        kb = p_path.stat().st_size // 1024
        print(
            f"{idx:2d}. {dom:26s} | pts={s['capped_points']:2d} (x{mult}={eff:4.1f}) | "
            f"claims={s['claims_count']:2d} | cluster={s['cluster_count']:2d} | "
            f"pdf={kb:4d}KB | PASS={ok}"
        )
    print(f"SEMUA LOLOS CHECKLIST: {all_ok_global}")
    print(f"ESTIMASI TOTAL SKOR (Top 4 x1.0 + sisanya x0.5): {total_eff:.1f} poin\n")


def main():
    parser = argparse.ArgumentParser(
        prog="judol_cli.py",
        description="CLI Mandiri OSINT & Dossier Hackathon 303 (Netra DeepSeek + ReportLab PDF)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_disc = sub.add_parser("discover", help="Cari kandidat domain judol aktif baru via urlscan.io")
    p_disc.add_argument("--query", "-q", nargs="+", help='Kata kunci custom (misal: -q "mahjong ways" "deposit dana" "slot88")')
    p_disc.add_argument("--days", type=int, default=7, help="Rentang hari terakhir di urlscan.io (default: 7)")
    p_disc.set_defaults(func=cmd_discover)

    p_run = sub.add_parser("run", help="Jalankan OSINT + Netra DeepSeek + buat dossier untuk 1+ domain")
    p_run.add_argument("domains", nargs="+", help="Daftar domain target (misal: situs1.com situs2.xyz)")
    p_run.add_argument("--team", default=DEFAULT_TEAM, help="Nama tim (default dari .env TEAM_NAME)")
    p_run.add_argument("--contact", default=DEFAULT_CONTACT, help="Email kontak tim (default dari .env TEAM_CONTACT)")
    p_run.add_argument("--rebuild-only", action="store_true", help="Hanya rebuild PDF & claims.json dari evidence.json yang sudah ada")
    p_run.set_defaults(func=cmd_run)

    p_hunt = sub.add_parser("hunt", help="SEKALI JALAN: cari situs baru -> probe -> OSINT + Netra AI -> PDF + claims.json + verify")
    p_hunt.add_argument("--count", type=int, default=5, help="Jumlah domain baru yang akan dibuat dossier (default: 5)")
    p_hunt.add_argument("--query", "-q", nargs="+", help='Kata kunci custom (misal: -q "mahjong ways" "deposit dana" "slot88")')
    p_hunt.add_argument("--days", type=int, default=3, help="Rentang hari terakhir di urlscan.io (default: 3 agar fresh)")
    p_hunt.add_argument("--team", default=DEFAULT_TEAM, help="Nama tim (default dari .env TEAM_NAME)")
    p_hunt.add_argument("--contact", default=DEFAULT_CONTACT, help="Email kontak tim (default dari .env TEAM_CONTACT)")
    p_hunt.set_defaults(func=cmd_hunt)

    p_auto = sub.add_parser("auto", help="Otomatis proses N kandidat terbaik yang belum pernah disubmit")
    p_auto.add_argument("--count", type=int, default=3, help="Jumlah domain baru yang akan diproses (default: 3)")
    p_auto.add_argument("--team", default=DEFAULT_TEAM, help="Nama tim (default dari .env TEAM_NAME)")
    p_auto.add_argument("--contact", default=DEFAULT_CONTACT, help="Email kontak tim (default dari .env TEAM_CONTACT)")
    p_auto.set_defaults(func=cmd_auto)

    p_team = sub.add_parser("set-team", help="Ubah nama tim & kontak di semua dossier (default ambil dari .env)")
    p_team.add_argument("--team", default=DEFAULT_TEAM, help="Nama tim baru (default dari .env TEAM_NAME)")
    p_team.add_argument("--contact", default=DEFAULT_CONTACT, help="Email kontak baru (default dari .env TEAM_CONTACT)")
    p_team.set_defaults(func=cmd_set_team)

    p_tick = sub.add_parser("add-ticket", help="Tambahkan ref_id laporan resmi (ACT_ADUAN / ACT_TICKET) ke claims.json")
    p_tick.add_argument("domain", help="Seed domain")
    p_tick.add_argument("--type", choices=["ACT_ADUAN", "ACT_TICKET", "ACT_ACK"], required=True, help="Jenis item tindakan")
    p_tick.add_argument("--ref-id", required=True, help="Nomor tiket / aduan resmi")
    p_tick.set_defaults(func=cmd_add_ticket)

    p_ver = sub.add_parser("verify", help="Verifikasi checklist playbook & hitung estimasi skor semua dossier")
    p_ver.set_defaults(func=cmd_verify)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
