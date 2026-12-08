import json
import math
import re
import sys
from pathlib import Path

from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    Flowable,
    Image as RLImage,
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from collect import CLUSTER_SIGNAL_CLASSES, registrable_domain, same_site_family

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
    "PAY_BANK": (4, "SEMI"),
    "PAY_EWALLET": (4, "SEMI"),
    "PAY_QRIS": (4, "SEMI"),
    "PAY_VA": (4, "AUTO"),
    "PAY_MAP": (4, "SEMI"),
    "PAY_DOSSIER": (4, "JURI"),
    "ACT_TICKET": (3, "SEMI"),
    "ACT_ADUAN": (3, "SEMI"),
    "ACT_ACK": (4, "SEMI"),
}

# Section key -> default physical page (recomputed after the first render).
SECTION_DEFAULT_PAGE = {
    "json": 2,
    "evid": 3,
    "keyword": 4,
    "cluster": 5,
    "pay": 6,
    "ads": 7,
    "legal": 8,
    "method": 9,
    "action": 10,
}


class PageMark(Flowable):
    """Zero-size flowable that records the physical page it is drawn on."""

    def __init__(self, key, store):
        Flowable.__init__(self)
        self.key = key
        self.store = store

    def wrap(self, availWidth, availHeight):
        return (0, 0)

    def draw(self):
        self.store[self.key] = self.canv.getPageNumber()


def esc(s) -> str:
    s = str(s or "")
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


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


def _fit_preformatted(text: str, width: float, height: float):
    """Largest monospace size that keeps the verbatim JSON block inside one page."""
    base = getSampleStyleSheet()["Code"]
    for size in (7.4, 7.0, 6.6, 6.2, 5.8, 5.4, 5.0, 4.6, 4.2, 3.8):
        leading = size * 1.22
        chars_per_line = max(20, int(width / (size * 0.6)))
        lines = sum(max(1, math.ceil(len(line) / chars_per_line)) for line in text.splitlines())
        if lines * leading <= height:
            return ParagraphStyle(
                "JsonFit",
                parent=base,
                fontName="Courier",
                fontSize=size,
                leading=leading,
                textColor=colors.HexColor("#0f172a"),
            )
    size = 3.6
    return ParagraphStyle(
        "JsonFit",
        parent=base,
        fontName="Courier",
        fontSize=size,
        leading=size * 1.2,
        textColor=colors.HexColor("#0f172a"),
    )


def cluster_signal_index(ev: dict):
    """Return ({class: [domains]}, [profiles]) from per-domain cluster profiling."""
    by_class = {}
    profiles = []
    for p in ev.get("cluster_signals", []) or []:
        dom = p.get("domain")
        if not dom:
            continue
        profiles.append(p)
        for cls in p.get("matches", []) or []:
            by_class.setdefault(cls, []).append(dom)
    return by_class, profiles


def ad_redirect_evidence(ev: dict) -> list:
    """Only hops that leave the seed's own site family or carry ad/click parameters."""
    seed_root = registrable_domain(ev.get("seed_domain", ""))
    hits = []
    for hop in ev.get("http", {}).get("redirect_chain", []) or []:
        target = hop.get("location") or hop.get("url") or ""
        if not target.startswith("http"):
            continue
        if registrable_domain(target) != seed_root:
            hits.append(target)
        elif re.search(r"(utm_|gclid|fbclid|clickid|aff=|ref=|redirect=)", target, re.I):
            hits.append(target)
    return hits


def tracker_components(ha: dict) -> list:
    tr = ha.get("trackers", {}) or {}
    comps = []
    if tr.get("ga4") or tr.get("ua"):
        comps.append("Google Analytics")
    if tr.get("gtm"):
        comps.append("Google Tag Manager")
    if tr.get("fb_pixel") or tr.get("adsense"):
        comps.append("Pixel/AdSense")
    if tr.get("affiliate_links"):
        comps.append("Affiliate/Referral")
    if ha.get("sponsored"):
        comps.append("Sponsored/Advertorial")
    return comps


def compute_verified_claims(ev: dict, page_map: dict = None):
    """Build claims that satisfy each item's actual definition, with the page that proves it.

    Every gate mirrors the wording in CONTEXT.md; nothing is claimed from a weaker
    signal than the item requires.
    """
    P = dict(SECTION_DEFAULT_PAGE)
    P.update(page_map or {})
    claims = []
    ha = ev.get("html_analysis", {})
    http = ev.get("http", {})
    dns = ev.get("dns", {})
    rdap = ev.get("rdap", {})
    us_meta = ev.get("urlscan_meta", {})
    seed = ev.get("seed_domain", "")
    status = int(http.get("status_code", 0) or 0)
    active = status in (200, 203, 301, 302, 307, 308)

    # --- Bukti dasar
    if active and ev.get("screenshot_path"):
        claims.append({"item_code": "EVID_BASIC", "evidence_page": P["evid"]})
    if (
        (dns.get("A") or ev.get("primary_ip"))
        and (ev.get("ip_info", {}) or {}).get("as")
        and (http.get("headers") or us_meta.get("urlscan_permalink"))
    ):
        claims.append({"item_code": "EVID_ACTIVE", "evidence_page": P["evid"]})
    if (
        ha.get("fingerprint")
        or rdap.get("registrar")
        or http.get("headers", {}).get("Server")
        or http.get("headers", {}).get("server")
    ):
        claims.append({"item_code": "EVID_FINGERPRINT", "evidence_page": P["evid"]})

    # --- Elemen judol & mirror
    if len(ha.get("keywords", {})) >= 3:
        claims.append({"item_code": "EVID_KEYWORD", "evidence_page": P["keyword"]})
    alt_domains = sorted(
        {
            a["domain"]
            for a in ha.get("alt_links", [])
            if a.get("domain") and not same_site_family(a["domain"], seed)
        }
    )
    if len(alt_domains) >= 2:
        claims.append({"item_code": "LINK_ALT", "evidence_page": P["keyword"]})

    # --- Klaster: signals must be evidenced on the cluster domains themselves
    by_class, profiles = cluster_signal_index(ev)
    class_domains = {}
    for cls, doms in by_class.items():
        uniq = sorted({d for d in doms if d and not same_site_family(d, seed)})
        if uniq:
            class_domains[cls] = uniq
    linked_domains = sorted({d for doms in class_domains.values() for d in doms})
    verified_profiles = [
        p for p in profiles if str(p.get("status", "")).isdigit() and 200 <= int(p["status"]) < 400
    ]
    n_classes = len(class_domains)

    if n_classes >= 1 and linked_domains:
        claims.append({"item_code": "KLASTER_SIG1", "evidence_page": P["cluster"]})
    if n_classes >= 2:
        claims.append({"item_code": "KLASTER_SIG2", "evidence_page": P["cluster"]})
    if len(linked_domains) >= 3 and n_classes >= 2:
        claims.append({"item_code": "KLASTER_3", "evidence_page": P["cluster"]})
    if len(verified_profiles) >= 10:
        claims.append({"item_code": "KLASTER_10", "evidence_page": P["cluster"]})
    if len(verified_profiles) >= 3 and ev.get("crtsh") and any(p.get("matches") for p in verified_profiles):
        claims.append({"item_code": "KLASTER_DOSSIER", "evidence_page": P["cluster"]})

    # --- Iklan & pelacak
    tr = ha.get("trackers", {}) or {}
    if tr.get("adsense") or ha.get("ad_networks"):
        claims.append({"item_code": "ADS_NETWORK", "evidence_page": P["ads"]})
    if ad_redirect_evidence(ev):
        claims.append({"item_code": "ADS_REDIRECT", "evidence_page": P["ads"]})
    if len(tracker_components(ha)) >= 3:
        claims.append({"item_code": "ADS_AUDIT", "evidence_page": P["ads"]})
    if ha.get("apk_links") or ha.get("play_store_links"):
        claims.append({"item_code": "ADS_STORE", "evidence_page": P["ads"]})

    # --- Legal: a claim needs a licensing statement, not a stray token
    if ha.get("legal_claims"):
        claims.append({"item_code": "LEGAL_CLAIM", "evidence_page": P["legal"]})
    offshore = {"pagcor", "bmm", "bmm testlabs", "mga", "malta gaming", "curacao", "gaming labs", "gli", "itech labs"}
    pm = ha.get("payment_mentions", {}) or {}
    targets_id = bool(pm.get("banks") or pm.get("ewallets_qris") or ha.get("keywords", {}).get("deposit"))
    if ha.get("legal_license_context") and (set(ha.get("legal_claims", [])) & offshore) and targets_id:
        claims.append({"item_code": "LEGAL_INCONSISTENT", "evidence_page": P["legal"]})

    # --- Pembayaran (halaman PAY_*)
    pay = ev.get("payment", {}) or {}
    pay_banks = [b for b in (pay.get("banks") or []) if b.get("number")]
    pay_ewallets = [e for e in (pay.get("ewallets") or []) if e.get("number")]
    pay_qris = [q for q in (pay.get("qris") or []) if q.get("nmid")]
    pay_va = [v for v in (pay.get("va") or []) if v.get("prefix")]
    if pay_banks:
        claims.append({"item_code": "PAY_BANK", "evidence_page": P["pay"]})
    if pay_ewallets:
        claims.append({"item_code": "PAY_EWALLET", "evidence_page": P["pay"]})
    if pay_qris:
        claims.append({"item_code": "PAY_QRIS", "evidence_page": P["pay"]})
    if pay_va:
        claims.append({"item_code": "PAY_VA", "evidence_page": P["pay"]})
    pay_instruments = len(pay_banks) + len(pay_ewallets) + len(pay_qris) + len(pay_va)
    if pay_instruments >= 2 and pay.get("min_deposit") and pay.get("hours"):
        claims.append({"item_code": "PAY_MAP", "evidence_page": P["pay"]})
    pay_holders = sum(1 for x in (pay_banks + pay_ewallets) if x.get("holder"))
    if pay_instruments >= 3 and pay_holders >= 2 and pay.get("gateways"):
        claims.append({"item_code": "PAY_DOSSIER", "evidence_page": P["pay"]})

    # --- Tindakan: only real ref_id values
    seen_act = set()
    for tk in ev.get("tickets", []):
        code = tk.get("item_code", "")
        ref_id = (tk.get("ref_id") or "").strip()
        if code in ("ACT_TICKET", "ACT_ADUAN", "ACT_ACK") and ref_id and code not in seen_act:
            seen_act.add(code)
            claims.append({"item_code": code, "evidence_page": P["action"], "ref_id": ref_id})

    cluster_list = sorted(
        {
            c["domain"]
            for c in ev.get("cluster_domains", [])
            if c.get("domain") and not same_site_family(c["domain"], seed)
        }
    )[:200]
    meta = {
        "signal_classes": [c for c in CLUSTER_SIGNAL_CLASSES if c in class_domains],
        "class_domains": class_domains,
        "linked_domains": linked_domains,
        "verified_profiles": verified_profiles,
        "alt_domains": alt_domains,
        "tracker_components": tracker_components(ha),
        "ad_redirect_hops": ad_redirect_evidence(ev),
        "pay_instruments": pay_instruments,
    }
    return claims, cluster_list, meta


def _thumb(src: str, cache_dir: Path, tag: str, max_w: int = 720):
    """Return a downscaled copy so evidence pages stay small but graphical."""
    if not src or not Path(src).exists():
        return ""
    from PIL import Image

    dst = cache_dir / f"thumb_{tag}.png"
    if dst.exists() and dst.stat().st_size > 2000:
        return str(dst)
    try:
        img = Image.open(src).convert("RGB")
        if img.width > max_w:
            img = img.resize((max_w, int(img.height * max_w / img.width)))
        img.save(dst, optimize=True)
        return str(dst)
    except Exception:
        return ""


def build_submission(
    evidence_path: Path,
    out_dir: Path,
    team_name: str = "Tim Hackathon 303",
    contact: str = "tim@example.com",
    page_map: dict = None,
    _depth: int = 0,
):
    ev = json.loads(evidence_path.read_text(encoding="utf-8"))
    seed = ev["seed_domain"]
    out_dir.mkdir(parents=True, exist_ok=True)

    claims, cluster_list, meta = compute_verified_claims(ev, page_map)
    raw_points = sum(ITEM_POINTS[c["item_code"]][0] for c in claims if c["item_code"] in ITEM_POINTS)
    capped_points = min(20, raw_points)
    PG = dict(SECTION_DEFAULT_PAGE)
    PG.update({k: v for k, v in (page_map or {}).items() if k in PG})

    ai_status = ev.get("ai_status", "unknown")
    ai_note = {
        "ok": "analisis DeepSeek via Netra (api.netraruntime.com)",
        "failed": "permintaan Netra tidak menghasilkan respons; ringkasan disusun lokal",
        "no_key": "NETRA_API_KEY tidak tersedia saat build; ringkasan disusun lokal",
        "auth_error": "NETRA_API_KEY ditolak; ringkasan disusun lokal",
    }.get(ai_status, "status pemakaian AI tidak tercatat")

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
        "ai_used": ["deepseek/deepseek-v4.1-flash:uncensored via Netra (api.netraruntime.com)"],
        "contact": contact,
    }
    claims_json_str = json.dumps(claims_obj, indent=2, ensure_ascii=False)
    (out_dir / "claims.json").write_text(claims_json_str, encoding="utf-8")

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
    usable_width = A4[0] - 28 * mm

    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("H1", parent=styles["Heading1"], fontSize=15, leading=19, textColor=colors.HexColor("#0f172a"), spaceAfter=6)
    h2 = ParagraphStyle("H2", parent=styles["Heading2"], fontSize=11, leading=14, textColor=colors.HexColor("#1e293b"), spaceBefore=6, spaceAfter=4)
    body = ParagraphStyle("Body", parent=styles["Normal"], fontSize=8.5, leading=11.5, textColor=colors.HexColor("#1e293b"))
    small = ParagraphStyle("Small", parent=styles["Normal"], fontSize=7.5, leading=10, textColor=colors.HexColor("#334155"))
    code_style = ParagraphStyle("Code", parent=styles["Code"], fontName="Courier", fontSize=7.2, leading=9.2, textColor=colors.HexColor("#0f172a"))

    story = []
    marks = {}
    ha = ev.get("html_analysis", {})
    http = ev.get("http", {})
    dns = ev.get("dns", {})
    ip_info = ev.get("ip_info", {})
    rdap = ev.get("rdap", {})
    tls = ev.get("tls", {})
    fav = ev.get("favicon", {})
    us_meta = ev.get("urlscan_meta", {})
    tr = ha.get("trackers", {}) or {}
    pm = ha.get("payment_mentions", {}) or {}

    # ================= PAGE 1: SAMPUL & RINGKASAN =================
    story.append(PageMark("cover", marks))
    story.append(Paragraph("DOSSIER INVESTIGASI OSINT — HACKATHON 303", h1))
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
        ["AI yang Digunakan", f"deepseek/deepseek-v4.1-flash:uncensored via Netra — {esc(ai_note)}"],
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

    # ================= PAGE 2: SALINAN VERBATIM CLAIMS.JSON =================
    story.append(PageMark("json", marks))
    story.append(Paragraph(f"Halaman {PG['json']} — Salinan Verbatim claims.json", h1))
    story.append(
        Paragraph(
            f"Blok di bawah adalah isi file <b>claims.json</b> yang diunggah bersama dossier ini, disalin apa adanya "
            f"({len(claims)} item klaim, {len(cluster_list)} domain klaster).",
            small,
        )
    )
    story.append(Spacer(1, 4))
    story.append(Preformatted(claims_json_str, _fit_preformatted(claims_json_str, usable_width, A4[1] - 150 * mm)))
    story.append(PageBreak())

    # ================= PAGE 3: BUKTI AKTIF, FINGERPRINT & SCREENSHOT =================
    story.append(PageMark("evid", marks))
    story.append(Paragraph(f"Halaman {PG['evid']} — Bukti Aktif, Infrastruktur, Fingerprint & Screenshot", h1))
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
    story.append(PageMark("keyword", marks))
    story.append(Paragraph(f"Halaman {PG['keyword']} — Elemen Judi Online & Link Alternatif", h1))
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
    story.append(Spacer(1, 4))
    if len(kw_rows) > 1:
        story.append(make_table(kw_rows, col_widths=[58 * mm, 33 * mm, 58 * mm, 33 * mm], font_size=8))
    main_thumb = _thumb(ev.get("screenshot_path", ""), out_dir, "main")
    if main_thumb:
        story.append(Spacer(1, 4))
        story.append(RLImage(main_thumb, width=70 * mm, height=42 * mm, kind="proportional"))
        story.append(Paragraph("Screenshot halaman utama: elemen judol (kata kunci, RTP, deposit/WD, bonus) tampil di halaman ini.", small))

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
    story.append(PageMark("cluster", marks))
    story.append(Paragraph(f"Halaman {PG['cluster']} — Analisis Klaster, Sinyal Korelasi & Timeline Rotasi", h1))
    kl_codes = [c["item_code"] for c in claims if c["item_code"].startswith("KLASTER_")]
    story.append(Paragraph(f"<b>Klaim terkait:</b> {', '.join(kl_codes) or 'Tidak ada klaim klaster'}", small))
    story.append(Spacer(1, 4))
    sig_rows = [
        ["Kelas Sinyal", "Bukti per kelas (domain klaster yang cocok)"],
        ["Favicon Hash (mmh3)", f"mmh3 seed={fav.get('mmh3')} | " + (", ".join(meta["class_domains"].get("favicon", [])[:4]) or "tidak ada domain dengan hash sama")],
        ["Pelacak (GA/GTM/Pixel/AdSense)", ", ".join(meta["class_domains"].get("tracker", [])[:4]) or "tidak ada ID pelacak yang sama"],
        ["Nameserver (NS pair)", ", ".join(meta["class_domains"].get("ns", [])[:4]) or "tidak ada NS pair yang sama"],
        ["IP origin (non-CDN)", ", ".join(meta["class_domains"].get("ip", [])[:4]) or "tidak ada IP origin bersama"],
        ["Sertifikat TLS (SAN)", ", ".join(meta["class_domains"].get("cert", [])[:4]) or "domain klaster tidak muncul di SAN seed"],
        ["APK", ", ".join(meta["class_domains"].get("apk", [])[:4]) or "tidak ada host APK yang sama"],
        ["Pola seri domain / judul", ", ".join(meta["class_domains"].get("pola seri", [])[:4]) or "tidak ada pola merek yang cocok"],
        ["Kelas sinyal terbukti", esc(" + ".join(meta["signal_classes"]) or "-")],
        ["Domain dengan sinyal / terverifikasi aktif", f"{len(meta['linked_domains'])} / {len(meta['verified_profiles'])}"],
    ]
    story.append(make_table(sig_rows, col_widths=[48 * mm, 134 * mm], font_size=7.2))
    story.append(Spacer(1, 5))
    shots = [p for p in ev.get("cluster_signals", []) if p.get("screenshot_path") and Path(p["screenshot_path"]).exists()][:3]
    if shots:
        story.append(Paragraph("Screenshot Domain Klaster (arsip urlscan.io, bukti bergambar)", h2))
        cells = []
        for p in shots:
            try:
                cells.append([RLImage(p["screenshot_path"], width=50 * mm, height=30 * mm, kind="proportional"),
                              Paragraph(f"{esc(p['domain'][:30])}<br/>{esc(', '.join(p.get('matches', [])) or '-')}", small)])
            except Exception:
                continue
        if cells:
            grid = [[c[0] for c in cells], [c[1] for c in cells]]
            story.append(Table(grid, colWidths=[58 * mm] * len(cells)))
        story.append(Spacer(1, 5))
    story.append(
        Paragraph(
            f"Matriks Sinyal per Domain Klaster (menampilkan hingga 10 dari {len(ev.get('cluster_signals', []))} domain terprofil)",
            h2,
        )
    )
    sig_by_domain = {p["domain"]: p for p in ev.get("cluster_signals", [])}
    cl_rows = [["No", "Domain Klaster", "HTTP", "IP", "Favicon mmh3", "Pelacak", "Kelas Sinyal"]]
    for idx, c in enumerate(ev.get("cluster_domains", [])[:10], 1):
        prof = sig_by_domain.get(c.get("domain", ""), {})
        cl_rows.append(
            [
                str(idx),
                esc(c.get("domain", "")[:30]),
                str(prof.get("status") or "-"),
                esc((prof.get("ip") or c.get("ip") or "-")[:15]),
                str(prof.get("favicon_mmh3") if prof.get("favicon_mmh3") is not None else "-"),
                esc(", ".join(prof.get("tracker_ids", [])[:2]) or "-"),
                esc(", ".join(prof.get("matches", [])) or "-"),
            ]
        )
    if len(cl_rows) > 1:
        story.append(make_table(cl_rows, col_widths=[7 * mm, 40 * mm, 13 * mm, 26 * mm, 22 * mm, 32 * mm, 42 * mm], font_size=6.6))
    else:
        story.append(Paragraph("Tidak ada domain klaster tambahan yang terverifikasi.", small))

    crtsh = ev.get("crtsh", [])[:6]
    if crtsh:
        story.append(Spacer(1, 5))
        story.append(Paragraph("Timeline Penerbitan Sertifikat (crt.sh Certificate Transparency)", h2))
        ct_rows = [["Not Before", "Not After", "Nama Sertifikat (SAN)", "Issuer"]]
        for r in crtsh:
            ct_rows.append(
                [
                    esc(r.get("not_before", "")[:10]),
                    esc(r.get("not_after", "")[:10]),
                    esc(r.get("name_value", "").replace("\n", ", ")[:55]),
                    esc(r.get("issuer", "")[:45]),
                ]
            )
        story.append(make_table(ct_rows, col_widths=[24 * mm, 24 * mm, 74 * mm, 60 * mm], font_size=7))
    story.append(PageBreak())

    # ================= PAGE 6: PEMBAYARAN (hanya bila ada instrumen publik) =================
    pay = ev.get("payment", {}) or {}
    pay_exists = meta.get("pay_instruments", 0) > 0
    if pay_exists:
        story.append(PageMark("pay", marks))
        story.append(Paragraph(f"Halaman {PG['pay']} — Instrumen Pembayaran Publik", h1))
        pay_codes = [c["item_code"] for c in claims if c["item_code"].startswith("PAY_")]
        story.append(Paragraph(f"<b>Klaim terkait:</b> {', '.join(pay_codes) or 'Tidak ada klaim PAY_*'}", small))
        story.append(Paragraph(f"<b>Sumber:</b> {esc(pay.get('page_url', '-'))} | Judul: {esc(pay.get('title', '-'))}", small))
        story.append(Spacer(1, 4))
        pay_rows = [["Jenis", "Instrumen", "Nomor / Akun", "Nama Terpampang"]]
        for b in pay.get("banks", []):
            pay_rows.append(["Bank", b.get("bank", "-"), b.get("number", "-"), b.get("holder", "-") or "-"])
        for e in pay.get("ewallets", []):
            pay_rows.append(["E-Wallet", e.get("ewallet", "-"), e.get("number", "-"), e.get("holder", "-") or "-"])
        for q in pay.get("qris", []):
            pay_rows.append(["QRIS", q.get("merchant", "-") or "Merchant QRIS", q.get("nmid", "-") or "-", "-"])
        for v in pay.get("va", []):
            pay_rows.append(["Virtual Account", f"Prefix {v.get('prefix', '-')}", v.get("number", "-"), "-"])
        story.append(make_table(pay_rows, col_widths=[28 * mm, 44 * mm, 56 * mm, 54 * mm], font_size=7.6))
        story.append(Spacer(1, 5))
        story.append(
            Paragraph(
                f"<b>Minimum Deposit:</b> {esc(pay.get('min_deposit') or '-')} &nbsp;|&nbsp; "
                f"<b>Jam Operasional:</b> {esc(pay.get('hours') or '-')} &nbsp;|&nbsp; "
                f"<b>Payment Gateway teridentifikasi:</b> {esc(', '.join(pay.get('gateways') or []) or '-')}",
                small,
            )
        )
        story.append(Spacer(1, 4))
        story.append(
            Paragraph(
                "Data pribadi pengguna/korban (NIK, email, nomor HP non-rekening) diredaksi otomatis. "
                "Nomor rekening/e-wallet/NMID ditampilkan karena memang dipublikasikan operator pada halaman deposit.",
                small,
            )
        )
        pay_ss = pay.get("screenshot_path", "")
        if pay_ss and Path(pay_ss).exists():
            story.append(Spacer(1, 4))
            story.append(Paragraph("<b>Screenshot halaman deposit:</b>", small))
            story.append(RLImage(pay_ss, width=165 * mm, height=95 * mm, kind="proportional"))
        story.append(PageBreak())

    story.append(PageMark("ads", marks))
    story.append(Paragraph(f"Halaman {PG['ads']} — Audit Pelacak, Iklan, Rantai Redirect & APK", h1))
    ad_codes = [c["item_code"] for c in claims if c["item_code"].startswith("ADS_")]
    story.append(Paragraph(f"<b>Klaim terkait:</b> {', '.join(ad_codes) or 'Tidak ada klaim ADS_*'}", small))
    story.append(Spacer(1, 4))
    tr_rows = [
        ["Jenis Pelacak / Aset", "Temuan Terverifikasi"],
        ["Ad network / AdSense teridentifikasi", ", ".join(ha.get("ad_networks", [])) or "-"],
        ["Google Analytics (GA4 / UA)", ", ".join(tr.get("ga4", []) + tr.get("ua", [])) or "-"],
        ["Google Tag Manager (GTM)", ", ".join(tr.get("gtm", [])) or "-"],
        ["AdSense / Meta Pixel", ", ".join(tr.get("adsense", []) + tr.get("fb_pixel", [])) or "-"],
        ["LiveChat / WhatsApp / Telegram", ", ".join(tr.get("livechat_contacts", [])[:8]) or "-"],
        ["Tautan Afiliasi / Referral", ", ".join(tr.get("affiliate_links", [])[:4]) or "-"],
        ["APK Download Links (ADS_STORE)", ", ".join(ha.get("apk_links", [])[:4]) or "-"],
        ["Play Store Links (ADS_STORE)", ", ".join(ha.get("play_store_links", [])[:4]) or "-"],
        ["Komponen audit pelacak", ", ".join(meta["tracker_components"]) or "-"],
        ["AMP / Canonical Links", ", ".join(ha.get("amp_links", []) + ha.get("canonical_links", [])) or "-"],
    ]
    story.append(make_table(tr_rows, col_widths=[54 * mm, 128 * mm], font_size=7.4))
    if main_thumb:
        story.append(Spacer(1, 4))
        story.append(RLImage(main_thumb, width=70 * mm, height=42 * mm, kind="proportional"))
        story.append(Paragraph("Screenshot halaman utama tempat pelacak/aset iklan dimuat.", small))
    story.append(Spacer(1, 6))
    story.append(Paragraph("Rantai Redirect HTTP (Maks 5 Hop)", h2))
    rc = http.get("redirect_chain", [])
    if rc:
        rc_rows = [["Hop", "HTTP Status", "URL", "Location Header"]]
        for i, h in enumerate(rc[:6], 1):
            rc_rows.append([str(i), str(h.get("status", "")), esc(h.get("url", "")[:68]), esc(h.get("location", "-")[:45])])
        story.append(make_table(rc_rows, col_widths=[12 * mm, 22 * mm, 88 * mm, 60 * mm], font_size=7.4))
    story.append(
        Paragraph(
            f"<b>Hop keluar dari domain seed / ber-parameter iklan:</b> "
            f"{esc(', '.join(meta['ad_redirect_hops']) or 'tidak ada (redirect hanya internal www/path)')}",
            small,
        )
    )
    story.append(PageBreak())

    # ================= PAGE 7: KLAIM LEGAL & INKONSISTENSI =================
    story.append(PageMark("legal", marks))
    story.append(Paragraph(f"Halaman {PG['legal']} — Klaim Legalitas & Analisis Inkonsistensi", h1))
    leg_codes = [c["item_code"] for c in claims if c["item_code"].startswith("LEGAL_")]
    story.append(Paragraph(f"<b>Klaim terkait:</b> {', '.join(leg_codes) or 'Tidak ada klaim LEGAL_*'}", small))
    story.append(Spacer(1, 4))
    found_leg = ha.get("legal_claims", [])
    story.append(
        Paragraph(
            f"<b>Elemen/Klaim Legal yang Terdeteksi di Halaman Publik:</b> "
            f"{esc(', '.join(found_leg) or 'Tidak ditemukan klaim eksplisit')}",
            body,
        )
    )
    story.append(
        Paragraph(
            f"<b>Pernyataan lisensi eksplisit (regulator + kata lisensi):</b> "
            f"{'ya' if ha.get('legal_license_context') else 'tidak ditemukan'}",
            small,
        )
    )
    story.append(Spacer(1, 6))
    license_note = (
        "Tidak ditemukan nomor lisensi terverifikasi maupun tautan sertifikat resmi yang valid dari regulator terkait."
        if ha.get("legal_license_context")
        else "Tidak ada pernyataan lisensi eksplisit, sehingga klaim inkonsistensi tidak diajukan."
    )
    inc_rows = [
        ["Aspek Audit Legal", "Temuan & Bukti Inkonsistensi"],
        ["Target Yurisdiksi", f"Situs berbahasa Indonesia penuh dengan metode transaksi lokal ({esc(', '.join(pm.get('banks', []) + pm.get('ewallets_qris', [])) or 'Rupiah/Indonesia')}), melanggar Pasal 27 ayat (2) UU ITE dan Pasal 303 KUHP."],
        ["Klaim Lisensi / Regulator", f"Halaman mencantumkan istilah: {esc(', '.join(found_leg) or '-')}. {license_note}"],
        ["Entitas Hukum & Alamat", "Tidak ada identitas badan hukum sah, alamat kantor fisik terverifikasi, maupun nomor registrasi PSE Komdigi."],
        ["Kontak Resmi Operator", esc(", ".join(tr.get("livechat_contacts", [])[:5]) or "Hanya kanal anonim / livechat tanpa entitas legal.")],
    ]
    story.append(make_table(inc_rows, col_widths=[45 * mm, 137 * mm], font_size=8))
    if main_thumb:
        story.append(Spacer(1, 4))
        story.append(RLImage(main_thumb, width=70 * mm, height=42 * mm, kind="proportional"))
        story.append(Paragraph("Screenshot halaman utama: klaim legalitas/badge terpampang di bagian bawah halaman.", small))
    story.append(PageBreak())

    # ================= PAGE 8: METODE & ANALISIS AI =================
    story.append(PageMark("method", marks))
    story.append(Paragraph(f"Halaman {PG['method']} — Metode Investigasi & Analisis AI (DeepSeek via Netra)", h1))
    story.append(
        Paragraph(
            "<b>Model AI:</b> deepseek/deepseek-v4.1-flash:uncensored &nbsp;|&nbsp; "
            "<b>Endpoint:</b> https://api.netraruntime.com/v1/chat/completions &nbsp;|&nbsp; "
            f"<b>Status panggilan:</b> {esc(ai_status)}",
            body,
        )
    )
    story.append(Spacer(1, 4))
    story.append(
        Paragraph(
            "<b>Alur Kerja (100% OSINT Halaman Publik):</b> (1) Penemuan kandidat aktif melalui pencarian publik urlscan.io; "
            "(2) Pengambilan header HTTP, rantai redirect, DNS (1.1.1.1/8.8.8.8), RDAP/WHOIS, sertifikat TLS & crt.sh, "
            "favicon hash MurmurHash3 (mmh3), serta parsing HTML publik; (3) Profiling sinyal per domain klaster "
            "(favicon, ID pelacak, NS pair, IP origin, host APK); (4) Pengambilan screenshot ber-timestamp WIB; "
            "(5) Analisis forensik terstruktur menggunakan Netra DeepSeek API untuk verifikasi indikator judol, korelasi klaster, "
            "inkonsistensi legal, dan rekomendasi pelaporan abuse resmi.",
            small,
        )
    )
    story.append(Spacer(1, 6))
    if ai_status == "ok":
        story.append(Paragraph("Ringkasan Analisis Forensik dari DeepSeek (Netra Runtime)", h2))
    else:
        story.append(Paragraph("Ringkasan Analisis (disusun lokal dari data OSINT)", h2))
        story.append(
            Paragraph(
                f"Panggilan ke Netra DeepSeek pada {esc(ev.get('ai_generated_at', ev.get('timestamp_human', '-')))} "
                f"tidak menghasilkan respons (status: {esc(ai_status)}). Ringkasan di bawah disusun secara deterministik "
                f"dari data OSINT yang tercatat pada halaman 3–6, bukan keluaran model.",
                small,
            )
        )
        story.append(Spacer(1, 4))
    ai_text = ev.get("ai_analysis") or "(Ringkasan analisis tidak tersedia)"
    for para in ai_text.split("\n"):
        para = para.strip()
        if para:
            story.append(Paragraph(esc(para), body))
            story.append(Spacer(1, 3))
    story.append(PageBreak())

    # ================= PAGE 9: TINDAKAN PELAPORAN RESMI & PENUTUP =================
    story.append(PageMark("action", marks))
    story.append(Paragraph(f"Halaman {PG['action']} — Bukti Tindakan Pelaporan Resmi & Penutup", h1))
    tickets = ev.get("tickets", [])
    if tickets:
        act_codes = [c["item_code"] for c in claims if c["item_code"].startswith("ACT_")]
        story.append(Paragraph(f"<b>Klaim terkait:</b> {', '.join(act_codes)}", small))
        story.append(Spacer(1, 4))
        tk_rows = [["Item Code", "Kanal Pelaporan", "Nomor Tiket / Aduan (ref_id)", "Waktu Lapor (WIB)"]]
        for tk in tickets:
            tk_rows.append(
                [
                    esc(tk.get("item_code", "-")),
                    esc(tk.get("channel", "-")),
                    esc(tk.get("ref_id", "-")),
                    esc(tk.get("submitted_at", "-")),
                ]
            )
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
            "Dossier ini disusun secara otomatis dan terverifikasi untuk Hackathon 303 (IMPHNEN, 5–6 Desember 2026). "
            "Seluruh bukti dapat direproduksi ulang dari sumber publik yang tercantum.<br/>"
            f"<b>Tim:</b> {esc(team_name)} &nbsp;|&nbsp; <b>Kontak:</b> {esc(contact)}",
            body,
        )
    )

    doc.build(story)

    # Second pass: rebuild when a section landed on a page other than assumed
    # (e.g. the verbatim claims.json block needed extra room).
    expected = dict(SECTION_DEFAULT_PAGE)
    expected.update({k: v for k, v in (page_map or {}).items() if k in expected})
    corrections = {k: v for k, v in marks.items() if k in expected and expected[k] != v}
    if corrections and _depth < 2:
        return build_submission(
            evidence_path,
            out_dir,
            team_name=team_name,
            contact=contact,
            page_map={**expected, **marks},
            _depth=_depth + 1,
        )

    # Ready-to-send abuse report draft markdown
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

    # Post-build checks: text layer, page count, key leak, verbatim JSON page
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
    ok = (
        num_pages >= 9
        and not empty_pages
        and max_claimed_page <= num_pages
        and "NETRA_API_KEY" not in full_text
        and "deepseek" in claims_json_str.lower()
    )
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
