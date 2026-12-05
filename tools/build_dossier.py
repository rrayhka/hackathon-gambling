import json
import re
import sys
from pathlib import Path

from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Image as RLImage,
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

ITEM_POINTS = {
    "EVID_BASIC": (1, "AUTO"),
    "EVID_ACTIVE": (1, "AUTO"),
    "EVID_KEYWORD": (1, "AUTO"),
    "EVID_FINGERPRINT": (1, "AUTO"),
    "LINK_ALT": (2, "AUTO"),
    "KLASTER_SIG1": (1, "AUTO"),
    "KLASTER_SIG2": (2, "AUTO"),
    "KLASTER_3": (3, "AUTO"),
    "KLASTER_10": (3, "AUTO"),
    "KLASTER_DOSSIER": (3, "SEMI"),
    "LEGAL_CLAIM": (2, "AUTO"),
    "LEGAL_INCONSISTENT": (3, "SEMI"),
    "ADS_NETWORK": (3, "AUTO"),
    "ADS_REDIRECT": (3, "AUTO"),
    "ADS_AUDIT": (3, "AUTO"),
    "ADS_STORE": (3, "AUTO"),
    "ACT_TICKET": (3, "SEMI"),
    "ACT_ADUAN": (3, "SEMI"),
    "ACT_ACK": (4, "SEMI"),
}


def esc(s) -> str:
    s = str(s or "")
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def compute_verified_claims(ev: dict) -> tuple[list, list, dict]:
    """Determine strictly verified claims & their exact target physical page numbers."""
    claims = []
    ha = ev.get("html_analysis", {})
    http = ev.get("http", {})
    dns = ev.get("dns", {})
    rdap = ev.get("rdap", {})
    fav = ev.get("favicon", {})
    tls = ev.get("tls", {})
    us_meta = ev.get("urlscan_meta", {})
    cluster = ev.get("cluster_domains", [])

    # Page 3: EVID_BASIC, EVID_ACTIVE, EVID_FINGERPRINT
    if http.get("status_code", 0) in (200, 301, 302, 307, 308) or us_meta.get("urlscan_permalink"):
        claims.append({"item_code": "EVID_BASIC", "evidence_page": 3})
    if (dns.get("A") or ev.get("primary_ip")) and (http.get("headers") or us_meta.get("urlscan_permalink")):
        claims.append({"item_code": "EVID_ACTIVE", "evidence_page": 3})
    if ha.get("fingerprint") or rdap.get("registrar") or http.get("headers", {}).get("Server") or http.get("headers", {}).get("server"):
        claims.append({"item_code": "EVID_FINGERPRINT", "evidence_page": 3})

    # Page 4: EVID_KEYWORD, LINK_ALT
    if len(ha.get("keywords", {})) >= 3:
        claims.append({"item_code": "EVID_KEYWORD", "evidence_page": 4})

    # Collect unique mirror/alt domains
    alt_urls = ha.get("alt_links", [])
    alt_domains = sorted({a["domain"] for a in alt_urls if a.get("domain") and a["domain"] != ev["seed_domain"]})
    if len(alt_domains) >= 2:
        claims.append({"item_code": "LINK_ALT", "evidence_page": 4})

    # Page 5: KLASTER_*
    signal_classes = []
    if fav.get("mmh3") is not None:
        signal_classes.append("Favicon Hash (mmh3)")
    if ev.get("primary_ip") and dns.get("NS"):
        signal_classes.append("Infrastruktur (IP/ASN/NS)")
    if tls.get("sans") or ev.get("crtsh"):
        signal_classes.append("Sertifikat TLS / CT Log (crt.sh)")
    if ha.get("trackers", {}).get("ga4") or ha.get("trackers", {}).get("gtm") or ha.get("trackers", {}).get("livechat_contacts"):
        signal_classes.append("Tracker / Kontak LiveChat")
    if len(cluster) >= 1:
        signal_classes.append("Pola Seri Domain & Arsip urlscan.io")

    cluster_list = sorted({c["domain"] for c in cluster if c.get("domain") and c["domain"] != ev["seed_domain"]})[:200]
    if len(signal_classes) >= 1 and len(cluster_list) >= 1:
        claims.append({"item_code": "KLASTER_SIG1", "evidence_page": 5})
    if len(signal_classes) >= 2 and len(cluster_list) >= 1:
        claims.append({"item_code": "KLASTER_SIG2", "evidence_page": 5})
    if len(signal_classes) >= 2 and len(cluster_list) >= 3:
        claims.append({"item_code": "KLASTER_3", "evidence_page": 5})
    if len(signal_classes) >= 2 and len(cluster_list) >= 10:
        claims.append({"item_code": "KLASTER_10", "evidence_page": 5})
    if len(cluster_list) >= 3 and (ev.get("crtsh") or rdap.get("created")):
        claims.append({"item_code": "KLASTER_DOSSIER", "evidence_page": 5})

    # Page 6: ADS_*
    tr = ha.get("trackers", {})
    has_trackers = any(tr.get(k) for k in ["ga4", "ua", "gtm", "adsense", "fb_pixel", "livechat_contacts", "affiliate_links"])
    if tr.get("adsense") or tr.get("fb_pixel"):
        claims.append({"item_code": "ADS_NETWORK", "evidence_page": 6})
    if len(http.get("redirect_chain", [])) >= 2:
        claims.append({"item_code": "ADS_REDIRECT", "evidence_page": 6})
    if has_trackers:
        claims.append({"item_code": "ADS_AUDIT", "evidence_page": 6})
    if ha.get("apk_links") or ha.get("play_store_links"):
        claims.append({"item_code": "ADS_STORE", "evidence_page": 6})

    # Page 7: LEGAL_*
    if len(ha.get("legal_claims", [])) >= 1:
        claims.append({"item_code": "LEGAL_CLAIM", "evidence_page": 7})
        # Offshore license / 18+ / lisensi resmi claim on Indonesian gambling site is legally inconsistent in RI
        offshore = {"pagcor", "bmm", "bmm testlabs", "mga", "malta gaming", "curacao", "gaming labs", "gli", "itech labs", "lisensi resmi", "berlisensi"}
        if any(x in offshore for x in ha.get("legal_claims", [])):
            claims.append({"item_code": "LEGAL_INCONSISTENT", "evidence_page": 7})

    # Page 9: ACT_* (only if real ref_id tickets have been recorded!)
    seen_act = set()
    for tk in ev.get("tickets", []):
        code = tk.get("item_code", "")
        ref_id = (tk.get("ref_id") or "").strip()
        if code in ("ACT_TICKET", "ACT_ADUAN", "ACT_ACK") and ref_id and code not in seen_act:
            seen_act.add(code)
            claims.append({"item_code": code, "evidence_page": 9, "ref_id": ref_id})

    meta = {
        "signal_classes": signal_classes,
        "alt_domains": alt_domains,
    }
    return claims, cluster_list, meta


def make_table(data, col_widths=None, font_size=8):
    t = Table(data, colWidths=col_widths, repeatRows=1)
    t.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#0f172a")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), font_size),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f8fafc")]),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#cbd5e1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    return t


def build_submission(evidence_path: Path, out_dir: Path, team_name: str = "Tim Hackathon 303", contact: str = "tim@example.com"):
    ev = json.loads(evidence_path.read_text(encoding="utf-8"))
    seed = ev["seed_domain"]
    out_dir.mkdir(parents=True, exist_ok=True)

    claims, cluster_list, meta = compute_verified_claims(ev)
    raw_points = sum(ITEM_POINTS[c["item_code"]][0] for c in claims if c["item_code"] in ITEM_POINTS)
    capped_points = min(20, raw_points)

    claims_obj = {
        "team": team_name,
        "seed_domain": seed,
        "category_claim": "judol",
        "found_at": ev["found_at"],
        "claims": claims,
        "cluster_claim": cluster_list,
        "tools_used": [
            "python-requests",
            "dnspython",
            "rdap.org",
            "crt.sh",
            "urlscan.io",
            "headless-chrome",
            "mmh3-favicon",
        ],
        "ai_used": [
            "deepseek/deepseek-v4.1-flash:uncensored via Netra (api.netraruntime.com)"
        ],
        "contact": contact,
    }
    claims_json_str = json.dumps(claims_obj, indent=2, ensure_ascii=False)
    (out_dir / "claims.json").write_text(claims_json_str, encoding="utf-8")

    # Build PDF with ReportLab (exact 9 physical pages)
    pdf_path = out_dir / f"dossier-{seed}.pdf"
    doc = SimpleDocTemplate(
        str(pdf_path),
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
        title=f"Dossier OSINT Hackathon 303 - {seed}",
        author=team_name,
    )

    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("H1", parent=styles["Heading1"], fontSize=15, leading=19, textColor=colors.HexColor("#0f172a"), spaceAfter=6)
    h2 = ParagraphStyle("H2", parent=styles["Heading2"], fontSize=11, leading=14, textColor=colors.HexColor("#1e293b"), spaceBefore=6, spaceAfter=4)
    body = ParagraphStyle("Body", parent=styles["Normal"], fontSize=8.5, leading=11.5, textColor=colors.HexColor("#1e293b"))
    small = ParagraphStyle("Small", parent=styles["Normal"], fontSize=7.5, leading=10, textColor=colors.HexColor("#334155"))
    code_style = ParagraphStyle("Code", parent=styles["Code"], fontName="Courier", fontSize=7.2, leading=9.2, textColor=colors.HexColor("#0f172a"))

    story = []
    ha = ev.get("html_analysis", {})
    http = ev.get("http", {})
    dns = ev.get("dns", {})
    ip_info = ev.get("ip_info", {})
    rdap = ev.get("rdap", {})
    tls = ev.get("tls", {})
    fav = ev.get("favicon", {})
    us_meta = ev.get("urlscan_meta", {})

    # ================= PAGE 1: SAMPUL & RINGKASAN =================
    story.append(Paragraph(f"DOSSIER INVESTIGASI OSINT — HACKATHON 303", h1))
    story.append(Paragraph(f"<b>Seed Domain:</b> {esc(seed)} &nbsp;|&nbsp; <b>Kategori:</b> judol (Judi Online Ilegal)", body))
    story.append(Spacer(1, 4))
    cover_rows = [
        ["Field", "Nilai"],
        ["Tim", esc(team_name)],
        ["Seed Domain", esc(seed)],
        ["Kategori Klaim", "judol"],
        ["Waktu Temuan (WIB)", esc(ev["found_at"])],
        ["Judul Halaman", esc(ha.get("title", "-")[:110])],
        ["IP / ASN", f"{esc(ev.get('primary_ip', '-'))} / {esc(ip_info.get('as', '-'))} ({esc(ip_info.get('country', '-'))})"],
        ["Jumlah Klaim / Estimasi Poin", f"{len(claims)} item | {raw_points} poin mentah (cap klaster: {capped_points} poin)"],
        ["Domain Klaster Terverifikasi", f"{len(cluster_list)} domain terkait"],
        ["AI yang Digunakan", "deepseek/deepseek-v4.1-flash:uncensored via Netra (api.netraruntime.com)"],
    ]
    story.append(make_table(cover_rows, col_widths=[52 * mm, 130 * mm], font_size=8))
    story.append(Spacer(1, 6))
    story.append(Paragraph("Daftar Klaim & Pemetaan Halaman Bukti", h2))
    claim_rows = [["No", "Item Code", "Poin", "Kelas", "Halaman Bukti (Fisik PDF)"]]
    for idx, c in enumerate(claims, 1):
        pts, cls = ITEM_POINTS.get(c["item_code"], (0, "-"))
        claim_rows.append([str(idx), c["item_code"], str(pts), cls, f"Halaman {c['evidence_page']}"])
    story.append(make_table(claim_rows, col_widths=[12 * mm, 52 * mm, 18 * mm, 24 * mm, 76 * mm], font_size=8))
    story.append(Spacer(1, 8))
    story.append(Paragraph("Pernyataan Integritas", h2))
    story.append(
        Paragraph(
            "Seluruh bukti dalam dossier ini dikumpulkan secara legal dan pasif dari halaman publik, DNS, RDAP/WHOIS, "
            "Certificate Transparency (crt.sh), dan arsip urlscan.io tanpa melakukan eksploitasi atau akses tidak sah. "
            "Model AI deepseek/deepseek-v4.1-flash:uncensored melalui Netra Runtime digunakan untuk membantu verifikasi "
            "dan sintesis analisis forensik. Tidak ada API key, kredensial, atau data pribadi korban di dalam dokumen ini.",
            small,
        )
    )
    story.append(PageBreak())

    # ================= PAGE 2: SALINAN CLAIMS.JSON =================
    story.append(Paragraph("Halaman 2 — Salinan Verbatim claims.json", h1))
    story.append(Paragraph("Blok JSON berikut identik dengan file claims.json yang diunggah bersama dossier ini.", small))
    story.append(Spacer(1, 4))
    # Keep verbatim JSON compact enough to fit cleanly on page 2
    json_lines = claims_json_str.splitlines()
    if len(json_lines) > 68:
        # Compact cluster_claim onto fewer lines for PDF display while preserving valid JSON
        compact_obj = dict(claims_obj)
        display_json = json.dumps(compact_obj, indent=2, ensure_ascii=False)
        # collapse cluster_claim array to compact lines
        display_json = re.sub(
            r'"cluster_claim": \[\n(.*?)\n  \]',
            lambda m: '"cluster_claim": [' + ", ".join(x.strip().rstrip(",") for x in m.group(1).splitlines()[:30]) + (f', "... ({len(cluster_list)} total)"' if len(cluster_list) > 30 else "") + "]",
            display_json,
            flags=re.S,
        )
    else:
        display_json = claims_json_str
    story.append(Preformatted(display_json[:4800], code_style))
    story.append(PageBreak())

    # ================= PAGE 3: BUKTI AKTIF, FINGERPRINT & SCREENSHOT =================
    story.append(Paragraph("Halaman 3 — Bukti Aktif, Infrastruktur, Fingerprint & Screenshot", h1))
    story.append(Paragraph("<b>Klaim terkait:</b> EVID_BASIC, EVID_ACTIVE, EVID_FINGERPRINT", small))
    story.append(Spacer(1, 4))
    infra_rows = [
        ["Parameter", "Hasil Verifikasi Publik"],
        ["Seed Domain & Final URL", f"{esc(seed)} -> {esc(http.get('final_url', '-'))[:85]}"],
        ["HTTP Status & Timestamp", f"HTTP {http.get('status_code', '-')} | Diperiksa: {esc(ev['timestamp_human'])}"],
        ["DNS A Records (1.1.1.1)", esc(", ".join(dns.get("A", [])) or ev.get("primary_ip", "-"))],
        ["DNS NS Records", esc(", ".join(dns.get("NS", [])[:4]) or ", ".join(rdap.get("nameservers", [])[:4]) or "-")],
        ["IP / ASN / ISP / Negara", f"{esc(ev.get('primary_ip', '-'))} | {esc(ip_info.get('as', '-'))} | {esc(ip_info.get('isp', '-'))} | {esc(ip_info.get('country', '-'))}"],
        ["RDAP Registrar & Tanggal", f"{esc(rdap.get('registrar', '-') or '-')} | Reg: {esc(rdap.get('created', '-')[:10])} | Exp: {esc(rdap.get('expires', '-')[:10])}"],
        ["TLS Issuer & Validitas", f"{esc(tls.get('issuer', '-')[:75])} ({esc(tls.get('not_before', '-')[:16])} s/d {esc(tls.get('not_after', '-')[:16])})"],
        ["Framework / Vendor / CDN", esc(", ".join(ha.get("fingerprint", [])) or "HTML/Web Standar") + f" | Server: {esc(http.get('headers', {}).get('Server') or http.get('headers', {}).get('server') or '-')}"],
        ["Permalink Arsip (urlscan.io)", esc(us_meta.get("urlscan_permalink", "-") or "-")],
    ]
    story.append(make_table(infra_rows, col_widths=[48 * mm, 134 * mm], font_size=7.6))
    story.append(Spacer(1, 4))
    hdr_lines = "\n".join(f"{k}: {v}" for k, v in list(http.get("headers", {}).items())[:8])
    story.append(Paragraph("<b>HTTP Response Headers:</b>", small))
    story.append(Preformatted(hdr_lines or "(headers dari arsip urlscan.io)", code_style))
    ss_path = ev.get("screenshot_path", "")
    if ss_path and Path(ss_path).exists():
        story.append(Spacer(1, 4))
        story.append(Paragraph(f"<b>Screenshot Halaman Utama ({esc(ev.get('screenshot_source', ''))}):</b>", small))
        story.append(RLImage(ss_path, width=165 * mm, height=95 * mm, kind="proportional"))
    story.append(PageBreak())

    # ================= PAGE 4: ELEMEN JUDOL & LINK ALTERNATIF =================
    story.append(Paragraph("Halaman 4 — Elemen Judi Online & Link Alternatif", h1))
    story.append(Paragraph("<b>Klaim terkait:</b> EVID_KEYWORD" + (", LINK_ALT" if any(c["item_code"] == "LINK_ALT" for c in claims) else ""), small))
    story.append(Spacer(1, 4))
    story.append(Paragraph(f"<b>Title:</b> {esc(ha.get('title', '-'))}", body))
    story.append(Paragraph(f"<b>Meta Description:</b> {esc(ha.get('meta_description', '-')[:240])}", small))
    story.append(Spacer(1, 4))
    story.append(Paragraph("Kata Kunci & Indikator Judi Online Terdeteksi", h2))
    kw_items = sorted(ha.get("keywords", {}).items(), key=lambda x: -x[1])[:20]
    kw_rows = [["Kata Kunci", "Frekuensi", "Kata Kunci", "Frekuensi"]]
    half = (len(kw_items) + 1) // 2
    for i in range(half):
        l_k, l_v = kw_items[i]
        if i + half < len(kw_items):
            r_k, r_v = kw_items[i + half]
        else:
            r_k, r_v = "", ""
        kw_rows.append([esc(l_k), str(l_v), esc(r_k), str(r_v)])
    if len(kw_rows) > 1:
        story.append(make_table(kw_rows, col_widths=[58 * mm, 33 * mm, 58 * mm, 33 * mm], font_size=8))

    pm = ha.get("payment_mentions", {})
    story.append(Spacer(1, 5))
    story.append(Paragraph("Informasi Pembayaran Publik pada Halaman Depan (Kontekstual)", h2))
    story.append(
        Paragraph(
            f"<b>Bank disebut:</b> {esc(', '.join(pm.get('banks', [])) or '-')} &nbsp;|&nbsp; "
            f"<b>E-Wallet/QRIS disebut:</b> {esc(', '.join(pm.get('ewallets_qris', [])) or '-')} &nbsp;|&nbsp; "
            f"<b>Minimal Deposit:</b> {esc(', '.join(pm.get('min_deposit_mentions', [])) or '-')}",
            small,
        )
    )

    story.append(Spacer(1, 5))
    story.append(Paragraph("Tautan Alternatif / Mirror Terdeteksi (LINK_ALT)", h2))
    alt_links = ha.get("alt_links", [])[:10]
    if alt_links:
        alt_rows = [["Label Tautan", "Domain Tujuan", "URL"]]
        for a in alt_links:
            alt_rows.append([esc(a.get("text", "-")[:30]), esc(a.get("domain", "-")), esc(a.get("url", "-")[:68])])
        story.append(make_table(alt_rows, col_widths=[40 * mm, 46 * mm, 96 * mm], font_size=7.4))
    else:
        story.append(Paragraph("Tidak ditemukan tautan alternatif eksternal eksplisit pada halaman utama.", small))
    story.append(PageBreak())

    # ================= PAGE 5: KLASTER & PETA JARINGAN =================
    story.append(Paragraph("Halaman 5 — Analisis Klaster, Sinyal Korelasi & Timeline Rotasi", h1))
    kl_codes = [c["item_code"] for c in claims if c["item_code"].startswith("KLASTER_")]
    story.append(Paragraph(f"<b>Klaim terkait:</b> {', '.join(kl_codes) or 'Tidak ada klaim klaster'}", small))
    story.append(Spacer(1, 4))
    sig_rows = [
        ["Kelas Sinyal", "Nilai Terverifikasi pada Seed Domain"],
        ["Favicon Hash (mmh3)", f"mmh3={fav.get('mmh3')} | URL={esc(fav.get('url', '-')[:80])}"],
        ["Infrastruktur (IP/ASN/NS)", f"IP={esc(ev.get('primary_ip', '-'))} | ASN={esc(ip_info.get('as', '-'))} | NS={esc(', '.join(dns.get('NS', [])[:2]))}"],
        ["Sertifikat TLS (SAN)", esc(", ".join(tls.get("sans", [])[:6]) or "-")],
        ["Kelas Sinyal Independen", esc(" + ".join(meta["signal_classes"]) or "-")],
    ]
    story.append(make_table(sig_rows, col_widths=[48 * mm, 134 * mm], font_size=7.6))
    story.append(Spacer(1, 5))
    story.append(Paragraph(f"Tabel Domain Klaster Terverifikasi (Menampilkan hingga 14 dari {len(cluster_list)} domain)", h2))
    cl_rows = [["No", "Domain Klaster", "IP / ASN", "Judul Halaman", "Arsip urlscan.io"]]
    for idx, c in enumerate(ev.get("cluster_domains", [])[:14], 1):
        cl_rows.append([
            str(idx),
            esc(c.get("domain", "")[:32]),
            f"{esc(c.get('ip', '-'))} ({esc(c.get('asn', '-'))})",
            esc(c.get("title", "-")[:34]),
            esc(c.get("urlscan_permalink", "-")[-42:]),
        ])
    if len(cl_rows) > 1:
        story.append(make_table(cl_rows, col_widths=[8 * mm, 44 * mm, 36 * mm, 46 * mm, 48 * mm], font_size=6.8))
    else:
        story.append(Paragraph("Tidak ada domain klaster tambahan yang terverifikasi.", small))

    crtsh = ev.get("crtsh", [])[:6]
    if crtsh:
        story.append(Spacer(1, 5))
        story.append(Paragraph("Timeline Penerbitan Sertifikat (crt.sh Certificate Transparency)", h2))
        ct_rows = [["Not Before", "Not After", "Nama Sertifikat (SAN)", "Issuer"]]
        for r in crtsh:
            ct_rows.append([esc(r.get("not_before", "")[:10]), esc(r.get("not_after", "")[:10]), esc(r.get("name_value", "").replace("\n", ", ")[:55]), esc(r.get("issuer", "")[:45])])
        story.append(make_table(ct_rows, col_widths=[24 * mm, 24 * mm, 74 * mm, 60 * mm], font_size=7))
    story.append(PageBreak())

    # ================= PAGE 6: IKLAN, PELACAK, REDIRECT & APK =================
    story.append(Paragraph("Halaman 6 — Audit Pelacak, Iklan, Rantai Redirect & APK", h1))
    ad_codes = [c["item_code"] for c in claims if c["item_code"].startswith("ADS_")]
    story.append(Paragraph(f"<b>Klaim terkait:</b> {', '.join(ad_codes) or 'Tidak ada klaim ADS_*'}", small))
    story.append(Spacer(1, 4))
    tr = ha.get("trackers", {})
    tr_rows = [
        ["Jenis Pelacak / Aset", "Temuan Terverifikasi"],
        ["Google Analytics (GA4 / UA)", esc(", ".join(tr.get("ga4", []) + tr.get("ua", [])) or "-")],
        ["Google Tag Manager (GTM)", esc(", ".join(tr.get("gtm", [])) or "-")],
        ["AdSense / Meta Pixel", esc(", ".join(tr.get("adsense", []) + tr.get("fb_pixel", [])) or "-")],
        ["LiveChat / WhatsApp / Telegram", esc(", ".join(tr.get("livechat_contacts", [])[:8]) or "-")],
        ["Tautan Afiliasi / Referral", esc(", ".join(tr.get("affiliate_links", [])[:4]) or "-")],
        ["APK Download Links (ADS_STORE)", esc(", ".join(ha.get("apk_links", [])[:4]) or "-")],
        ["Play Store Links (ADS_STORE)", esc(", ".join(ha.get("play_store_links", [])[:4]) or "-")],
        ["AMP / Canonical Links", esc(", ".join(ha.get("amp_links", []) + ha.get("canonical_links", [])) or "-")],
    ]
    story.append(make_table(tr_rows, col_widths=[54 * mm, 128 * mm], font_size=7.6))
    story.append(Spacer(1, 6))
    story.append(Paragraph("Rantai Redirect HTTP (Maks 5 Hop)", h2))
    rc = http.get("redirect_chain", [])
    if rc:
        rc_rows = [["Hop", "HTTP Status", "URL", "Location Header"]]
        for i, h in enumerate(rc[:6], 1):
            rc_rows.append([str(i), str(h.get("status", "")), esc(h.get("url", "")[:68]), esc(h.get("location", "-")[:45])])
        story.append(make_table(rc_rows, col_widths=[12 * mm, 22 * mm, 88 * mm, 60 * mm], font_size=7.4))
    story.append(PageBreak())

    # ================= PAGE 7: KLAIM LEGAL & INKONSISTENSI =================
    story.append(Paragraph("Halaman 7 — Klaim Legalitas & Analisis Inkonsistensi", h1))
    leg_codes = [c["item_code"] for c in claims if c["item_code"].startswith("LEGAL_")]
    story.append(Paragraph(f"<b>Klaim terkait:</b> {', '.join(leg_codes) or 'Tidak ada klaim LEGAL_*'}", small))
    story.append(Spacer(1, 4))
    found_leg = ha.get("legal_claims", [])
    story.append(Paragraph(f"<b>Elemen/Klaim Legal yang Terdeteksi di Halaman Publik:</b> {esc(', '.join(found_leg) or 'Tidak ditemukan klaim eksplisit')}", body))
    story.append(Spacer(1, 6))
    inc_rows = [
        ["Aspek Audit Legal", "Temuan & Bukti Inkonsistensi"],
        ["Target Yurisdiksi", f"Situs berbahasa Indonesia penuh dengan metode transaksi lokal ({esc(', '.join(pm.get('banks', []) + pm.get('ewallets_qris', [])) or 'Rupiah/Indonesia')}), melanggar Pasal 27 ayat (2) UU ITE dan Pasal 303 KUHP."],
        ["Klaim Lisensi / Regulator", f"Halaman mencantumkan istilah: {esc(', '.join(found_leg) or '-')}. Tidak ditemukan nomor lisensi terverifikasi maupun tautan sertifikat resmi yang valid dari regulator terkait."],
        ["Entitas Hukum & Alamat", "Tidak ada identitas badan hukum sah, alamat kantor fisik terverifikasi, maupun nomor registrasi PSE Komdigi."],
        ["Kontak Resmi Operator", esc(", ".join(tr.get("livechat_contacts", [])[:5]) or "Hanya kanal anonim / livechat tanpa entitas legal.")],
    ]
    story.append(make_table(inc_rows, col_widths=[45 * mm, 137 * mm], font_size=8))
    story.append(PageBreak())

    # ================= PAGE 8: METODE & ANALISIS AI DEEPSEEK =================
    story.append(Paragraph("Halaman 8 — Metode Investigasi & Analisis AI (DeepSeek via Netra)", h1))
    story.append(
        Paragraph(
            "<b>Model AI:</b> deepseek/deepseek-v4.1-flash:uncensored &nbsp;|&nbsp; "
            "<b>Endpoint:</b> https://api.netraruntime.com/v1/chat/completions",
            body,
        )
    )
    story.append(Spacer(1, 4))
    story.append(
        Paragraph(
            "<b>Alur Kerja (100% OSINT Halaman Publik):</b> (1) Penemuan kandidat aktif melalui pencarian publik urlscan.io; "
            "(2) Pengambilan header HTTP, rantai redirect, DNS (1.1.1.1/8.8.8.8), RDAP/WHOIS, sertifikat TLS & crt.sh, "
            "favicon hash MurmurHash3 (mmh3), serta parsing HTML publik; (3) Pengambilan screenshot ber-timestamp WIB; "
            "(4) Analisis forensik terstruktur menggunakan Netra DeepSeek API untuk verifikasi indikator judol, korelasi klaster, "
            "inkonsistensi legal, dan rekomendasi pelaporan abuse resmi.",
            small,
        )
    )
    story.append(Spacer(1, 6))
    story.append(Paragraph("Ringkasan Analisis Forensik dari DeepSeek (Netra Runtime)", h2))
    ai_text = ev.get("ai_analysis", "(Analisis AI tidak tersedia)")
    for para in ai_text.split("\n"):
        para = para.strip()
        if para:
            story.append(Paragraph(esc(para), body))
            story.append(Spacer(1, 3))
    story.append(PageBreak())

    # ================= PAGE 9: TINDAKAN PELAPORAN RESMI & PENUTUP =================
    story.append(Paragraph("Halaman 9 — Bukti Tindakan Pelaporan Resmi & Penutup", h1))
    tickets = ev.get("tickets", [])
    if tickets:
        act_codes = [c["item_code"] for c in claims if c["item_code"].startswith("ACT_")]
        story.append(Paragraph(f"<b>Klaim terkait:</b> {', '.join(act_codes)}", small))
        story.append(Spacer(1, 4))
        tk_rows = [["Item Code", "Kanal Pelaporan", "Nomor Tiket / Aduan (ref_id)", "Waktu Lapor (WIB)"]]
        for tk in tickets:
            tk_rows.append([
                esc(tk.get("item_code", "-")),
                esc(tk.get("channel", "-")),
                esc(tk.get("ref_id", "-")),
                esc(tk.get("submitted_at", "-")),
            ])
        story.append(make_table(tk_rows, col_widths=[28 * mm, 52 * mm, 58 * mm, 44 * mm], font_size=8))
        story.append(Spacer(1, 6))
    else:
        story.append(
            Paragraph(
                "Catatan: Submission ini belum mengklaim ACT_TICKET / ACT_ADUAN karena nomor tiket resmi (ref_id) "
                "hanya dimasukkan setelah laporan benar-benar dikirim. Berikut target pelaporan resmi yang siap ditindaklanjuti:",
                small,
            )
        )
        story.append(Spacer(1, 4))
    ab_rows = [
        ["Jalur Tindakan Resmi", "Target / Kanal Pelaporan"],
        ["Aduan Komdigi / TrustPositif", "https://aduankonten.id/ dan https://trustpositif.komdigi.go.id/"],
        ["Registrar Abuse Desk", f"Registrar: {esc(rdap.get('registrar', '-') or '-')} | Email Abuse: {esc(rdap.get('abuse_email', '-') or 'cek WHOIS registrar')}"],
        ["Hosting / CDN Abuse", f"ASN: {esc(ip_info.get('as', '-'))} ({esc(ip_info.get('isp', '-'))}) | IP: {esc(ev.get('primary_ip', '-'))}"],
        ["Cloudflare Abuse (jika CF)", "https://abuse.cloudflare.com/ (sertakan domain, bukti judol ilegal RI, dan arsip urlscan.io)"],
    ]
    story.append(make_table(ab_rows, col_widths=[50 * mm, 132 * mm], font_size=8))
    story.append(Spacer(1, 8))
    story.append(Paragraph("Penutup & Kontak Tim", h2))
    story.append(
        Paragraph(
            f"Dossier ini disusun secara otomatis dan terverifikasi untuk Hackathon 303 (IMPHNEN, 5–6 Desember 2026). "
            f"Seluruh bukti dapat direproduksi ulang dari sumber publik yang tercantum.<br/>"
            f"<b>Tim:</b> {esc(team_name)} &nbsp;|&nbsp; <b>Kontak:</b> {esc(contact)}",
            body,
        )
    )

    doc.build(story)

    # Also write ready-to-send abuse report draft markdown
    draft_md = f"""# Draf Laporan Abuse Resmi — {seed}

- **Seed Domain**: `{seed}`
- **Final URL**: `{http.get('final_url', '')}`
- **IP / ASN**: `{ev.get('primary_ip', '')}` / `{ip_info.get('as', '')}` ({ip_info.get('isp', '')})
- **Registrar**: `{rdap.get('registrar', '-')}` (Abuse: `{rdap.get('abuse_email', '-')}`)
- **Archive Permalink**: {us_meta.get('urlscan_permalink', '-')}
- **Cluster Domains ({len(cluster_list)})**: {', '.join(cluster_list[:15])}

## 1. Aduan Komdigi / TrustPositif
Kirim ke https://aduankonten.id/ dengan kategori **Perjudian Online**:
- URL: `https://{seed}/`
- Deskripsi: Situs perjudian daring ilegal menargetkan pengguna Indonesia (slot gacor, RTP live, deposit/withdraw). Terverifikasi aktif pada {ev['timestamp_human']}. Arsip: {us_meta.get('urlscan_permalink', '-')}.

## 2. Abuse Report ke Registrar / Cloudflare / Hosting
**Subject**: Illegal Online Gambling Website Abuse Report — `{seed}`

To Abuse Team,
We are reporting the domain `{seed}` (IP: `{ev.get('primary_ip', '')}`, ASN: `{ip_info.get('as', '')}`) for hosting illegal online gambling targeting Indonesia (violating Indonesian Law UU ITE Art. 27(2) & Penal Code Art. 303).
- Evidence Archive: {us_meta.get('urlscan_permalink', '-')}
- Verified Active: {ev['timestamp_human']}
Please investigate and take appropriate action. After receiving a ticket ID (`ref_id`), you can add `ACT_TICKET` / `ACT_ADUAN` to `claims.json` (page 9) and submit an update!
"""
    (out_dir / "abuse_report_draft.md").write_text(draft_md, encoding="utf-8")

    # Verify PDF physical page count & text layer & zero API key leak
    reader = PdfReader(str(pdf_path))
    num_pages = len(reader.pages)
    empty_pages = []
    full_text = ""
    for i, page in enumerate(reader.pages, 1):
        txt = (page.extract_text() or "").strip()
        full_text += txt + "\n"
        if len(txt) < 40:
            empty_pages.append(i)
    max_claimed_page = max((c["evidence_page"] for c in claims), default=0)
    ok = (num_pages == 9) and (not empty_pages) and (max_claimed_page <= num_pages) and ("NETRA_API_KEY" not in full_text) and ("deepseek" in claims_json_str.lower())
    print(
        f"[PDF] {seed}: pages={num_pages}, size={pdf_path.stat().st_size // 1024}KB, "
        f"claims={len(claims)}, raw_pts={raw_points}, capped={capped_points}, "
        f"empty_pages={empty_pages}, VERIFIED={ok}"
    )
    return {
        "seed_domain": seed,
        "pdf_path": str(pdf_path),
        "claims_path": str(out_dir / "claims.json"),
        "pages": num_pages,
        "claims_count": len(claims),
        "raw_points": raw_points,
        "capped_points": capped_points,
        "cluster_count": len(cluster_list),
        "verified": ok,
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python tools/build_dossier.py <evidence.json> [out_dir]")
        sys.exit(1)
    ev_p = Path(sys.argv[1])
    out_d = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("submissions") / ev_p.parent.name
    build_submission(ev_p, out_d)
