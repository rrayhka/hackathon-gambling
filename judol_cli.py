#!/usr/bin/env python3
"""
Hackathon 303 — Standalone OSINT & Dossier CLI (Zero Agent Token Usage)
Menggunakan OSINT halaman publik + Netra DeepSeek API (.env) -> claims.json + Dossier PDF.
"""
import argparse
import datetime
import json
import os
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import requests

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "tools"))

from collect import collect_target, clean_domain, load_env
from build_dossier import build_submission, ITEM_POINTS
from pypdf import PdfReader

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
    print("Selesai! Jalankan `.\\judol auto --count 5` untuk langsung membuat dossier dari kandidat baru.")


def _load_urlscan_index() -> dict:
    p = ROOT / "discovered_candidates.json"
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding="utf-8"))
    return {c["root_domain"]: c for c in data.get("candidates", [])}


BASE_INFO_CODES = {"EVID_BASIC", "EVID_ACTIVE", "EVID_FINGERPRINT", "EVID_KEYWORD", "LINK_ALT"}
BASE_INFO_CAP = 8
CLUSTER_CAP = 20


def score_claims(claims: list) -> dict:
    """Model skor situs: base info cap 8, klaster cap 20, PAY & ACT di luar cap."""
    raw = 0
    base = cluster = pay = act = juri = 0
    for cl in claims:
        code = cl.get("item_code", "")
        pts, cls = ITEM_POINTS.get(code, (0, ""))
        if code.startswith("PAY_"):
            pay += pts
            if cls == "JURI":
                juri += pts
        elif code.startswith("ACT_"):
            act = max(act, pts)
            if cls == "JURI":
                juri += pts
        elif code in BASE_INFO_CODES:
            base += pts
        else:
            cluster += pts
            if cls in ("SEMI", "JURI"):
                juri += pts
        raw += pts
    estimate = min(min(base, BASE_INFO_CAP) + cluster, CLUSTER_CAP) + pay + act
    return {
        "raw": raw,
        "base": base,
        "cluster": cluster,
        "pay": pay,
        "act": act,
        "juri_pending": juri,
        "estimate": estimate,
    }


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
        sc = score_claims(c_obj.get("claims", []))
        reader = PdfReader(str(pdf_path))
        summaries.append({
            "seed_domain": c_obj["seed_domain"],
            "pdf_path": str(pdf_path),
            "claims_path": str(c_path),
            "pages": len(reader.pages),
            "claims_count": len(c_obj.get("claims", [])),
            "raw_points": sc["raw"],
            "base_points": sc["base"],
            "cluster_points": sc["cluster"],
            "pay_points": sc["pay"],
            "act_points": sc["act"],
            "juri_pending": sc["juri_pending"],
            "capped_points": sc["estimate"],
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


JUDOL_DOMAIN_RE = re.compile(
    r"(judi|slot|toto|togel|poker|bet|casino|qiu|domino|sabung|bola|sbobet|bandar|agen|jackpot|maxwin|gacor|rtp|hoki|cuan|jp|dewa|raja|taruhan|baccarat|roulette|pkv|idn|88|138|168|303|4d|777|99)",
    re.I,
)
ADULT_SKIP_RE = re.compile(
    r"(bokep|porn|sex|xxx|fuck|nude|milf|gay|tube|entot|ngentot|bugil|mesum|jav|hentai|adult|camgirl|escort|obatkuat)",
    re.I,
)
FREE_HOSTS = (
    ".blogspot.com", ".wordpress.com", ".tumblr.com", ".jimdo.com",
    ".peperonity.com", ".hexat.com", ".heck.in", ".weebly.com", ".wixsite.com",
)
PARKED_BLOCK_RE = re.compile(
    r"(domain is for sale|buy this domain|sedoparking|afternic|hugedomains|dan\.com|parkingcrew|"
    r"internetpositif|trustpositif|aduankonten|situs diblokir|blockpage|blocked by|kominfo|komdigi|"
    r"this domain has expired|expired domain|parked free)",
    re.I,
)
LIVE_JUDOL_KWS = [
    "slot", "gacor", "rtp", "deposit", "withdraw", "pragmatic", "pg soft",
    "togel", "toto", "poker", "casino", "sbobet", "bonus", "jackpot",
    "maxwin", "bandar", "link alternatif", "livechat", "daftar", "login",
    "judi", "domino", "sabung", "pagcor", "mahjong",
]
PROBE_HDR = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
}


def _probe_single_domain(dom: str, timeout: int = 6):
    for scheme in ("https", "http"):
        url = f"{scheme}://{dom}/"
        try:
            r = requests.get(url, headers=PROBE_HDR, timeout=timeout, allow_redirects=True)
            if r.status_code != 200 or len(r.text) < 2000:
                continue
            txt = r.text.lower()
            if PARKED_BLOCK_RE.search(txt[:8000]):
                return None
            kw_hits = [k for k in LIVE_JUDOL_KWS if k in txt]
            if len(kw_hits) < 4:
                continue
            has_apk = ".apk" in txt
            has_tr = bool(re.search(r"G-[A-Z0-9]{6,12}|GTM-[A-Z0-9]{5,10}|ca-pub-|fbq\(|tawk\.to|livechat|lc\.chat", r.text))
            has_leg = any(k in txt for k in ["pagcor", "bmm", "curacao", "mga", "18+", "lisensi"])
            score = len(kw_hits) + (3 if has_apk else 0) + (3 if has_tr else 0) + (2 if has_leg else 0)
            m_title = re.search(r"<title[^>]*>(.*?)</title>", r.text, re.I | re.S)
            title = re.sub(r"\s+", " ", m_title.group(1)).strip()[:80] if m_title else ""
            return {
                "domain": dom,
                "final_url": r.url,
                "status": r.status_code,
                "score": score,
                "kw_count": len(kw_hits),
                "has_apk": has_apk,
                "has_tracker": has_tr,
                "has_legal": has_leg,
                "title": title,
            }
        except Exception:
            continue
    return None


def cmd_from_file(args):
    fpath = Path(args.file)
    if not fpath.exists():
        print(f"File tidak ditemukan: {fpath}")
        sys.exit(1)

    existing = {p.name for p in (ROOT / "submissions").iterdir() if p.is_dir()} if (ROOT / "submissions").exists() else set()
    raw_lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
    candidates = []
    seen = set()
    for line in raw_lines:
        d = clean_domain(line.strip())
        if not d or "." not in d or d in seen or d in existing:
            continue
        if d.endswith(FREE_HOSTS):
            continue
        if ADULT_SKIP_RE.search(d):
            continue
        if not args.all_domains and not JUDOL_DOMAIN_RE.search(d):
            continue
        seen.add(d)
        candidates.append(d)

    to_check = candidates[: args.max_check]
    print(f"[1/2] Total baris={len(raw_lines)} | Kandidat judol unik={len(candidates)} | Cek live={len(to_check)} (workers={args.workers})...")

    live_hits = []
    checked = 0
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(_probe_single_domain, d, args.timeout): d for d in to_check}
        for fut in as_completed(futs):
            checked += 1
            res = fut.result()
            if res:
                live_hits.append(res)
                print(
                    f"  [LIVE 200] sc={res['score']:2d} | {res['domain']:28s} | kw={res['kw_count']:2d} | "
                    f"apk={str(res['has_apk']):5s} | tr={str(res['has_tracker']):5s} | {res['title'][:45]}"
                )
            if checked % 100 == 0:
                print(f"  ... dicek {checked}/{len(to_check)} domain, ketemu {len(live_hits)} live judol 200")

    live_hits.sort(key=lambda x: x["score"], reverse=True)
    out_json = ROOT / "live_from_file.json"
    out_json.write_text(json.dumps(live_hits, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSelesai cek! Ditemukan {len(live_hits)} situs judol LIVE HTTP 200 (disimpan ke live_from_file.json).")

    if args.probe_only or not live_hits:
        return

    picked = [h["domain"] for h in live_hits[: args.count]]
    print(f"\n[2/2] Memproses top {len(picked)} situs live ke OSINT + Netra DeepSeek + Dossier PDF: {', '.join(picked)}")
    args.domains = picked
    args.rebuild_only = False
    cmd_run(args)


def cmd_hunt(args):
    """Sekali jalan: discover -> probe -> auto collect + Netra DeepSeek + PDF + verify."""
    print("=== [TAHAP 1/3] DISCOVER & PROBE KANDIDAT AKTIF ===")
    cmd_discover(args)
    print(f"\n=== [TAHAP 2/3] COLLECT OSINT + NETRA DEEPSEEK + GENERATE DOSSIER (count={args.count}) ===")
    cmd_auto(args)
    print("=== [TAHAP 3/3] SELESAI! File siap upload ada di folder submissions/<domain>/ ===")


def _load_submitted_and_clusters() -> set:
    known = set()
    sub_root = ROOT / "submissions"
    if not sub_root.exists():
        return known
    for p in sub_root.iterdir():
        if p.is_dir():
            known.add(p.name.lower())
            c_p = p / "claims.json"
            if c_p.exists():
                try:
                    c_obj = json.loads(c_p.read_text(encoding="utf-8"))
                    if c_obj.get("seed_domain"):
                        known.add(c_obj["seed_domain"].lower())
                    for cd in c_obj.get("cluster_claim", []):
                        known.add(cd.lower())
                except Exception:
                    pass
    return known


def cmd_reset_seen(_args):
    seen_p = ROOT / "seen_domains.json"
    if seen_p.exists():
        seen_p.unlink()
        print("Cache seen_domains.json berhasil dihapus. (Domain yang sudah ada di submissions/ tetap otomatis di-skip.)")
    else:
        print("seen_domains.json belum ada.")


def cmd_auto(args):
    top_p = ROOT / "top_live_candidates.json"
    if not top_p.exists():
        print("top_live_candidates.json belum ada. Jalankan dulu: python judol_cli.py discover")
        sys.exit(1)
    cands = json.loads(top_p.read_text(encoding="utf-8"))
    existing = _load_submitted_and_clusters()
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
    import datetime
    dom = clean_domain(args.domain)
    sub_dir = ROOT / "submissions" / dom
    ev_path = ROOT / "evidence" / dom / "evidence.json"
    if not ev_path.exists():
        print(f"Evidence untuk {dom} belum ditemukan di {ev_path}")
        sys.exit(1)
    ev = json.loads(ev_path.read_text(encoding="utf-8"))
    tickets = [t for t in ev.get("tickets", []) if t.get("item_code") != args.type]
    channel = args.channel or ("Komdigi / TrustPositif (aduankonten.id)" if args.type == "ACT_ADUAN" else "Abuse Desk Registrar / Hosting / Cloudflare")
    now_wib = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).strftime("%Y-%m-%d %H:%M:%S WIB")
    tickets.append({
        "item_code": args.type,
        "ref_id": args.ref_id.strip(),
        "channel": channel,
        "submitted_at": now_wib,
    })
    ev["tickets"] = tickets
    ev_path.write_text(json.dumps(ev, indent=2, ensure_ascii=False), encoding="utf-8")
    build_submission(ev_path, sub_dir, team_name=args.team, contact=args.contact)
    _update_summary()
    print(f"[+] {args.type} (ref_id={args.ref_id}) ditambahkan ke claims.json & Halaman 9 PDF {dom}!")


def cmd_report(args):
    """Bantu pelaporan resmi ke Komdigi (aduankonten.id) & Abuse Desk, lalu simpan ref_id ke PDF."""
    import subprocess
    import webbrowser
    dom = clean_domain(args.domain)
    ev_path = ROOT / "evidence" / dom / "evidence.json"
    if not ev_path.exists():
        print(f"Evidence untuk {dom} belum ditemukan. Jalankan dulu: .\\judol run {dom}")
        sys.exit(1)
    ev = json.loads(ev_path.read_text(encoding="utf-8"))
    us_link = ev.get("urlscan_meta", {}).get("urlscan_permalink", "-")
    ip = ev.get("primary_ip", "-")
    asn = ev.get("ip_info", {}).get("as", "-")
    reg = ev.get("rdap", {}).get("registrar", "-")
    abuse_email = ev.get("rdap", {}).get("abuse_email", "-")
    cl_count = len(ev.get("cluster_domains", []))

    report_text = (
        f"Laporan Situs Judi Online Ilegal (UU ITE Pasal 27 ayat 2 & KUHP Pasal 303):\n"
        f"- URL: https://{dom}/\n"
        f"- IP / ASN: {ip} ({asn})\n"
        f"- Domain Klaster Terkait: {cl_count} domain\n"
        f"- Bukti Arsip Publik: {us_link}\n"
        f"- Diverifikasi aktif: {ev.get('timestamp_human', '-')}\n"
        f"Mohon pemblokiran segera melalui TrustPositif Komdigi."
    )
    # Copy ke clipboard Windows agar tinggal Ctrl+V
    try:
        subprocess.run(["clip"], input=report_text.encode("utf-8"), check=False)
        print("[+] Teks laporan Komdigi SUDAH DISALIN ke clipboard (tinggal Ctrl+V di form aduankonten.id)!")
    except Exception:
        pass

    print("\n--- TEKS LAPORAN SIAP TEMPEL ---")
    print(report_text)
    print("--------------------------------")
    print(f"Registrar: {reg} | Email Abuse: {abuse_email}")
    print("Membuka https://aduankonten.id/ di browser...")
    webbrowser.open("https://aduankonten.id/")

    ref_id = input("\n>>> Setelah kirim laporan, masukkan Nomor Aduan/Tiket (ref_id) [Enter untuk lewati]: ").strip()
    if ref_id:
        args.type = args.type or "ACT_ADUAN"
        args.ref_id = ref_id
        args.channel = "Komdigi / TrustPositif (aduankonten.id)" if args.type == "ACT_ADUAN" else f"Abuse Desk ({reg})"
        cmd_add_ticket(args)
        print(f"[+] Siap kirim update dengan: .\\judol submit {dom} --force")
    else:
        print("Dilewati. Kamu bisa tambahkan nanti kapan saja lewat: .\\judol add-ticket ...")


def cmd_revalidate(args):
    """Re-verifikasi domain yang sudah ada: ambil ulang OSINT + sinyal klaster, lalu rebuild dossier.

    Ini yang menyegarkan found_at (waktu verifikasi) dan memperbaiki klaim/bukti yang lemah.
    """
    by_root = _load_urlscan_index()
    if args.domains:
        doms = [clean_domain(d) for d in args.domains]
    else:
        sub_root = ROOT / "submissions"
        doms = sorted(p.name for p in sub_root.iterdir() if p.is_dir()) if sub_root.exists() else []
    if not doms:
        print("Belum ada folder submissions/. Jalankan dulu: .\\judol run <domain>")
        return
    for dom in doms:
        ev_dir = ROOT / "evidence" / dom
        sub_dir = ROOT / "submissions" / dom
        meta = by_root.get(dom, {})
        prev_cluster = []
        if (ev_dir / "evidence.json").exists():
            try:
                prev = json.loads((ev_dir / "evidence.json").read_text(encoding="utf-8"))
                prev_cluster = prev.get("cluster_domains", []) or []
            except Exception:
                prev_cluster = []
        print(f"\n=== REVALIDATE {dom} (klaster lama: {len(prev_cluster)} domain) ===")
        collect_target(
            dom,
            initial_url=f"https://{dom}/",
            urlscan_meta=meta,
            out_dir=ev_dir,
            previous_cluster=prev_cluster,
        )
        build_submission(ev_dir / "evidence.json", sub_dir, team_name=args.team, contact=args.contact)
    _update_summary()
    cmd_verify(args)


def cmd_mark_submitted(args):
    """Catat domain yang sudah dikirim manual di situs agar tidak terkirim dobel."""
    from submitter import load_submitted, record_submission, save_submitted
    state = load_submitted()
    dom = clean_domain(args.domain)
    record_submission(state, dom)
    save_submitted(state)
    print(f"[+] {dom} ditandai terkirim (total {state[dom]['submissions']}x).")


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


def cmd_login(args):
    from submitter import interactive_login
    interactive_login(browser=args.browser, profile_dir=args.profile, cdp_url=args.cdp)


def cmd_submit(args):
    from submitter import submit_queue
    if args.domains:
        doms = [clean_domain(d) for d in args.domains]
    else:
        summary = _update_summary()
        doms = [s["seed_domain"] for s in summary]
    if not doms:
        print("Belum ada dossier di submissions/. Jalankan dulu: .\\judol hunt --count 5")
        return
    submit_queue(
        doms,
        force=args.force,
        headless=args.headless,
        dry_run=args.dry_run,
        browser=args.browser,
        profile_dir=args.profile,
        cdp_url=args.cdp,
    )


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
        chk_pages = len(reader.pages) >= 9 and all(len((pg.extract_text() or "").strip()) >= 40 for pg in reader.pages)
        chk_evpage = all(1 <= cl["evidence_page"] <= len(reader.pages) for cl in c_obj["claims"])
        chk_size = c_path.stat().st_size < 65536 and p_path.stat().st_size < 25 * 1024 * 1024
        chk_noleak = (not key) or (key not in c_raw and key not in pdf_txt)
        chk_clean = all(not d.endswith((".sch.id", ".ac.id", ".go.id", ".edu", ".gov")) for d in c_obj.get("cluster_claim", []))
        chk_count = 1 <= len(c_obj["claims"]) <= 40 and len({c["item_code"] for c in c_obj["claims"]}) == len(c_obj["claims"])
        chk_img = all(len(reader.pages[cl["evidence_page"] - 1].images) > 0 for cl in c_obj["claims"])
        chk_ai_evidence = "[Netra API" not in pdf_txt and "Netra API error" not in pdf_txt
        try:
            found = datetime.datetime.fromisoformat(c_obj["found_at"])
            now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
            chk_age = (now - found).total_seconds() <= 24 * 3600
        except Exception:
            chk_age = False
        ok = all([chk_seed, chk_ai, chk_pages, chk_evpage, chk_size, chk_noleak, chk_clean, chk_count, chk_ai_evidence, chk_age, chk_img])
        all_ok_global = all_ok_global and ok

        mult = 1.0 if idx <= 4 else 0.5
        eff = s["capped_points"] * mult
        total_eff += eff
        kb = p_path.stat().st_size // 1024
        print(
            f"{idx:2d}. {dom:26s} | est={s['capped_points']:2d} (x{mult}={eff:4.1f}) | "
            f"base={s.get('base_points', 0):2d} klaster={s.get('cluster_points', 0):2d} "
            f"pay={s.get('pay_points', 0):2d} act={s.get('act_points', 0):2d} juri={s.get('juri_pending', 0):2d} | "
            f"claims={s['claims_count']:2d} | pdf={kb:4d}KB | PASS={ok}"
            + ("" if ok else f" | !seed={chk_seed} ai={chk_ai} ai_ev={chk_ai_evidence} pages={chk_pages} "
                             f"evpage={chk_evpage} size={chk_size} leak={chk_noleak} clean={chk_clean} "
                             f"count={chk_count} age24h={chk_age} gambar={chk_img}")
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

    p_file = sub.add_parser("from-file", help="Cek list domain (misal links-website-haram.txt) -> saring LIVE 200 judol -> buat dossier")
    p_file.add_argument("file", help="Path file berisi daftar domain (1 domain per baris)")
    p_file.add_argument("--count", type=int, default=5, help="Jumlah situs live teratas yang akan dibuat dossier (default: 5)")
    p_file.add_argument("--max-check", type=int, default=300, help="Maksimal kandidat judol yang dicek live (default: 300)")
    p_file.add_argument("--workers", type=int, default=25, help="Jumlah thread paralel saat cek HTTP 200 (default: 25)")
    p_file.add_argument("--timeout", type=int, default=6, help="Timeout HTTP per domain dalam detik (default: 6)")
    p_file.add_argument("--all-domains", action="store_true", help="Cek semua domain (jangan hanya pre-filter nama domain judol)")
    p_file.add_argument("--probe-only", action="store_true", help="Hanya cek yang LIVE 200 & simpan ke live_from_file.json (tanpa buat PDF)")
    p_file.add_argument("--team", default=DEFAULT_TEAM, help="Nama tim (default dari .env TEAM_NAME)")
    p_file.add_argument("--contact", default=DEFAULT_CONTACT, help="Email kontak tim (default dari .env TEAM_CONTACT)")
    p_file.set_defaults(func=cmd_from_file)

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

    p_reval = sub.add_parser("revalidate", help="Ambil ulang OSINT + sinyal klaster lalu rebuild dossier (segarkan found_at & klaim)")
    p_reval.add_argument("domains", nargs="*", help="Domain spesifik (kosongkan untuk semua di submissions/)")
    p_reval.add_argument("--team", default=DEFAULT_TEAM, help="Nama tim")
    p_reval.add_argument("--contact", default=DEFAULT_CONTACT, help="Email kontak")
    p_reval.set_defaults(func=cmd_revalidate)

    p_mark = sub.add_parser("mark-submitted", help="Tandai domain yang sudah dikirim manual di situs (anti kirim dobel)")
    p_mark.add_argument("domain", help="Seed domain")
    p_mark.set_defaults(func=cmd_mark_submitted)

    p_tick = sub.add_parser("add-ticket", help="Tambahkan ref_id laporan resmi (ACT_ADUAN / ACT_TICKET) ke claims.json & Halaman 9 PDF")
    p_tick.add_argument("domain", help="Seed domain")
    p_tick.add_argument("--type", choices=["ACT_ADUAN", "ACT_TICKET", "ACT_ACK"], required=True, help="Jenis item tindakan")
    p_tick.add_argument("--ref-id", required=True, help="Nomor tiket / aduan resmi")
    p_tick.add_argument("--channel", default="", help="Nama kanal pelaporan (opsional)")
    p_tick.add_argument("--team", default=DEFAULT_TEAM, help="Nama tim")
    p_tick.add_argument("--contact", default=DEFAULT_CONTACT, help="Email kontak")
    p_tick.set_defaults(func=cmd_add_ticket)

    p_rep = sub.add_parser("report", help="Buka aduankonten.id + auto-copy teks laporan ke clipboard -> input ref_id -> rebuild PDF (+3 poin)")
    p_rep.add_argument("domain", help="Seed domain yang mau dilaporkan")
    p_rep.add_argument("--type", choices=["ACT_ADUAN", "ACT_TICKET"], default="ACT_ADUAN", help="Jenis klaim (default: ACT_ADUAN)")
    p_rep.add_argument("--team", default=DEFAULT_TEAM, help="Nama tim")
    p_rep.add_argument("--contact", default=DEFAULT_CONTACT, help="Email kontak")
    p_rep.set_defaults(func=cmd_report)

    p_reset = sub.add_parser("reset-seen", help="Hapus cache seen_domains.json agar domain yang dulu gagal bisa dicoba lagi")
    p_reset.set_defaults(func=cmd_reset_seen)

    p_login = sub.add_parser("login", help="Buka Brave/Chrome untuk cek/login ke imphnen.dev")
    p_login.add_argument("--browser", choices=["brave", "chrome"], default="brave", help="Browser (default: brave profil Default)")
    p_login.add_argument("--profile", default="Default", help="Nama folder profil Brave (default: Default)")
    p_login.add_argument("--cdp", default="", help="URL CDP jika browser sudah terbuka (misal: http://localhost:9222)")
    p_login.set_defaults(func=cmd_login)

    p_sub = sub.add_parser("submit", help="Auto-upload dossier ke imphnen.dev (default pakai Brave profil Default yang sudah login)")
    p_sub.add_argument("domains", nargs="*", help="Domain spesifik (kosongkan untuk submit semua di submissions/ urut poin tertinggi)")
    p_sub.add_argument("--browser", choices=["brave", "chrome"], default="brave", help="Browser (default: brave)")
    p_sub.add_argument("--profile", default="Default", help="Nama folder profil Brave (default: Default)")
    p_sub.add_argument("--cdp", default="", help="URL CDP jika Brave sudah terbuka dengan --remote-debugging-port=9222")
    p_sub.add_argument("--force", action="store_true", help="Tetap kirim walaupun sudah tercatat di submitted_domains.json (untuk update)")
    p_sub.add_argument("--headless", action="store_true", help="Jalankan browser tanpa jendela terlihat")
    p_sub.add_argument("--dry-run", action="store_true", help="Hanya upload file & cek preview tanpa klik tombol Kirim")
    p_sub.set_defaults(func=cmd_submit)

    p_ver = sub.add_parser("verify", help="Verifikasi checklist playbook & hitung estimasi skor semua dossier")
    p_ver.set_defaults(func=cmd_verify)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
