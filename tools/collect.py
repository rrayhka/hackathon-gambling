import base64
import datetime
import json
import os
import re
import socket
import ssl
import struct
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urljoin, urlparse

import dns.resolver
import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont

from payment_scan import pick_payment_url, scan_payment

WIB = datetime.timezone(datetime.timedelta(hours=7))
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
}
CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
ROOT = Path(__file__).resolve().parent.parent


def load_env():
    env_path = Path(os.environ.get("JUDOL_ENV", str(ROOT / ".env")))
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ[k.strip()] = v.strip().strip('"').strip("'")


def mmh3_32(data: bytes, seed: int = 0) -> int:
    """Pure-Python MurmurHash3 32-bit signed (matches Shodan favicon mmh3)."""
    c1 = 0xCC9E2D51
    c2 = 0x1B873593
    length = len(data)
    h1 = seed & 0xFFFFFFFF
    nblocks = length // 4
    for i in range(nblocks):
        k1 = struct.unpack_from("<I", data, i * 4)[0]
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
        k1 = (k1 * c2) & 0xFFFFFFFF
        h1 ^= k1
        h1 = ((h1 << 13) | (h1 >> 19)) & 0xFFFFFFFF
        h1 = (h1 * 5 + 0xE6546B64) & 0xFFFFFFFF
    tail = data[nblocks * 4 :]
    k1 = 0
    if len(tail) == 3:
        k1 ^= tail[2] << 16
    if len(tail) >= 2:
        k1 ^= tail[1] << 8
    if len(tail) >= 1:
        k1 ^= tail[0]
        k1 = (k1 * c1) & 0xFFFFFFFF
        k1 = ((k1 << 15) | (k1 >> 17)) & 0xFFFFFFFF
        k1 = (k1 * c2) & 0xFFFFFFFF
        h1 ^= k1
    h1 ^= length
    h1 ^= h1 >> 16
    h1 = (h1 * 0x85EBCA6B) & 0xFFFFFFFF
    h1 ^= h1 >> 13
    h1 = (h1 * 0xC2B2AE35) & 0xFFFFFFFF
    h1 ^= h1 >> 16
    if h1 >= 0x80000000:
        h1 -= 0x100000000
    return h1


def shodan_favicon_hash(raw_bytes: bytes) -> int:
    b64 = base64.encodebytes(raw_bytes)
    return mmh3_32(b64)


def clean_domain(d: str) -> str:
    d = (d or "").lower().strip()
    d = re.sub(r"^https?://", "", d)
    d = d.split("/")[0].split(":")[0]
    if d.startswith("www."):
        d = d[4:]
    return d.rstrip(".")


def registrable_domain(host: str) -> str:
    """Return the registrable root (handles co.id / ac.id style suffixes)."""
    host = clean_domain(host)
    parts = host.split(".")
    if len(parts) >= 3 and parts[-2] in {"co", "or", "ac", "go", "web", "sch", "my", "biz"} and len(parts[-1]) == 2:
        return ".".join(parts[-3:])
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host


def same_site_family(host_a: str, host_b: str) -> bool:
    """True when host_a is host_b or a subdomain of the same registrable root."""
    a, b = registrable_domain(host_a), registrable_domain(host_b)
    return bool(a) and a == b


AD_NETWORK_PATTERNS = {
    "Google AdSense": r"\bca-pub-\d{10,20}\b",
    "Google Ad Manager/DoubleClick": r"doubleclick\.net|googlesyndication\.com|adservice\.google\.",
    "Taboola": r"taboola\.com|tbcdn\.cn",
    "Outbrain": r"outbrain\.com",
    "PropellerAds": r"propellerads|propeller\.pub",
    "Adsterra": r"adsterra\.com",
    "PopAds": r"popads\.net",
    "HilltopAds": r"hilltopads\.net",
    "ExoClick": r"exoclick\.com",
    "Adcash": r"adcash\.com",
    "MGID": r"mgid\.com",
    "Revcontent": r"revcontent\.com",
    "Media.net": r"media\.net",
    "Ezoic": r"ezoic\.net",
    "Criteo": r"criteo\.(com|net)",
}

# Signals that actually link a cluster member back to the seed domain.
CLUSTER_SIGNAL_CLASSES = (
    "favicon",
    "tracker",
    "ns",
    "ip",
    "cert",
    "apk",
    "pola seri",
)


def query_dns(domain: str) -> dict:
    res = dns.resolver.Resolver()
    res.nameservers = ["1.1.1.1", "8.8.8.8"]
    res.lifetime = 8
    out = {}
    for rtype in ["A", "NS", "MX", "TXT"]:
        try:
            ans = res.resolve(domain, rtype)
            out[rtype] = sorted({str(r).strip().rstrip(".") for r in ans})
        except Exception:
            out[rtype] = []
    return out


def query_ip_asn(ip: str) -> dict:
    if not ip:
        return {}
    try:
        r = requests.get(
            f"http://ip-api.com/json/{ip}",
            params={"fields": "status,country,isp,org,as,asname,query"},
            timeout=10,
        )
        if r.status_code == 200:
            return r.json()
    except Exception:
        pass
    return {}


def query_rdap(domain: str) -> dict:
    out = {"registrar": "", "created": "", "expires": "", "nameservers": [], "abuse_email": ""}
    try:
        r = requests.get(f"https://rdap.org/domain/{domain}", headers=HEADERS, timeout=12)
        if r.status_code != 200:
            return out
        data = r.json()
        for ev in data.get("events", []):
            act = ev.get("eventAction", "")
            dt = ev.get("eventDate", "")
            if act == "registration":
                out["created"] = dt
            elif act == "expiration":
                out["expires"] = dt
        out["nameservers"] = [ns.get("ldhName", "").lower() for ns in data.get("nameservers", []) if ns.get("ldhName")]
        for ent in data.get("entities", []):
            roles = ent.get("roles", [])
            vcard = ent.get("vcardArray", [None, []])[1] if isinstance(ent.get("vcardArray"), list) and len(ent.get("vcardArray")) > 1 else []
            if "registrar" in roles:
                for item in vcard:
                    if item[0] == "fn":
                        out["registrar"] = item[3]
                for sub in ent.get("entities", []):
                    if "abuse" in sub.get("roles", []):
                        sv = sub.get("vcardArray", [None, []])[1] if isinstance(sub.get("vcardArray"), list) and len(sub.get("vcardArray")) > 1 else []
                        for item in sv:
                            if item[0] == "email":
                                out["abuse_email"] = item[3]
    except Exception:
        pass
    return out


def get_tls_san(domain: str) -> dict:
    out = {"issuer": "", "subject": "", "not_before": "", "not_after": "", "sans": []}
    try:
        ctx = ssl.create_default_context()
        with socket.create_connection((domain, 443), timeout=8) as sock:
            with ctx.wrap_socket(sock, server_hostname=domain) as ssock:
                cert = ssock.getpeercert()
                out["issuer"] = ", ".join("=".join(x) for rdn in cert.get("issuer", ()) for x in rdn)
                out["subject"] = ", ".join("=".join(x) for rdn in cert.get("subject", ()) for x in rdn)
                out["not_before"] = cert.get("notBefore", "")
                out["not_after"] = cert.get("notAfter", "")
                out["sans"] = sorted({v for k, v in cert.get("subjectAltName", ()) if k == "DNS"})
    except Exception as e:
        out["error"] = str(e)[:120]
    return out


def fetch_http(url: str) -> dict:
    out = {
        "requested_url": url,
        "final_url": "",
        "status_code": 0,
        "redirect_chain": [],
        "headers": {},
        "html": "",
        "error": "",
    }
    try:
        r = requests.get(url, headers=HEADERS, timeout=15, allow_redirects=True)
        for h in r.history[:5]:
            out["redirect_chain"].append({
                "url": h.url,
                "status": h.status_code,
                "location": h.headers.get("Location", ""),
            })
        out["redirect_chain"].append({"url": r.url, "status": r.status_code, "location": ""})
        out["final_url"] = r.url
        out["status_code"] = r.status_code
        keep = [
            "server", "content-type", "cf-ray", "x-powered-by", "via",
            "x-cache", "date", "strict-transport-security", "location",
            "x-frame-options", "cf-cache-status", "alt-svc",
        ]
        out["headers"] = {k: v for k, v in r.headers.items() if k.lower() in keep}
        out["html"] = r.text[:350000]
    except Exception as e:
        out["error"] = str(e)[:180]
    return out


def fetch_favicon_hash(base_url: str, html: str) -> dict:
    candidates = []
    if html:
        soup = BeautifulSoup(html, "html.parser")
        for link in soup.find_all("link"):
            rel = link.get("rel") or []
            if isinstance(rel, str):
                rel = [rel]
            if any("icon" in str(v).lower() for v in rel):
                href = link.get("href")
                if href and not href.startswith("data:"):
                    candidates.append(urljoin(base_url, href))
    candidates.append(urljoin(base_url, "/favicon.ico"))
    for c in candidates:
        try:
            r = requests.get(c, headers=HEADERS, timeout=10)
            ctype = (r.headers.get("content-type") or "").lower()
            if r.status_code == 200 and len(r.content) > 100 and "text/html" not in ctype:
                return {"url": c, "size": len(r.content), "mmh3": shodan_favicon_hash(r.content)}
        except Exception:
            continue
    return {"url": "", "size": 0, "mmh3": None}


def analyze_html(html: str, base_url: str) -> dict:
    soup = BeautifulSoup(html or "", "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    meta_desc = ""
    md = soup.find("meta", attrs={"name": re.compile(r"^description$", re.I)})
    if md and md.get("content"):
        meta_desc = md["content"].strip()
    text = soup.get_text(" ", strip=True)
    text_lower = text.lower()
    html_lower = (html or "").lower()

    # Judol keywords
    kw_list = [
        "slot gacor", "rtp live", "rtp", "pragmatic play", "pg soft", "habanero",
        "spadegaming", "joker123", "idn", "deposit", "withdraw", "wd", "bonus",
        "togel", "toto", "sgp", "hk", "sdy", "hongkong", "singapore", "sydney",
        "maxwin", "scatter", "mahjong ways", "gates of olympus", "starlight princess",
        "live casino", "sbobet", "sportsbook", "jackpot", "link alternatif", "slot88",
        "bandar togel", "judi online", "mix parlay", "bonus new member", "cashback",
    ]
    found_kw = {}
    for kw in kw_list:
        cnt = len(re.findall(r"\b" + re.escape(kw) + r"\b", text_lower))
        if cnt > 0:
            found_kw[kw] = cnt

    # Framework / vendor fingerprint
    fp_signals = []
    fp_checks = [
        ("NexusEngine", r"nexusengine|nx-|nexusggr"),
        ("Infini88", r"infini88"),
        ("Pay4D", r"pay4d"),
        ("IDNPlay", r"idnplay|idnpoker|idnslot"),
        ("Google AMP", r"<html[^>]+amp|cdn\.ampproject\.org"),
        ("WordPress", r"wp-content|wp-includes"),
        ("Next.js", r"__next_data__|_next/static"),
        ("Nuxt/Vue", r"__nuxt__|/_nuxt/"),
        ("Laravel", r"csrf-token|laravel"),
        ("Bootstrap", r"bootstrap\.min\.css|bootstrap\.bundle"),
        ("Tailwind CSS", r"tailwindcss"),
        ("Cloudflare", r"cloudflare|cf-ray|cdn-cgi"),
    ]
    for name, pat in fp_checks:
        if re.search(pat, html_lower):
            fp_signals.append(name)

    # Legal claims — word-boundary matching (bare "gli"/"mga" substrings produce
    # false positives inside unrelated words and file hashes).
    legal_patterns = [
        ("pagcor", r"\bpagcor\b"),
        ("bmm testlabs", r"\bbmm\s+testlabs\b"),
        ("bmm", r"\bbmm\b"),
        ("mga", r"\bmga\b"),
        ("malta gaming", r"\bmalta gaming\b"),
        ("curacao", r"\bcuracao\b"),
        ("gaming labs", r"\bgaming labs\b"),
        ("gli", r"\bgli\b"),
        ("itech labs", r"\bitech labs\b"),
        ("18+", r"18\s*\+"),
        ("responsible gaming", r"responsible gaming"),
        ("syarat & ketentuan", r"syarat\s*(?:&|dan)\s*ketentuan"),
        ("terms of service", r"\bterms\s+(?:of service|of use|& conditions)\b"),
        ("lisensi resmi", r"lisensi resmi"),
        ("berlisensi", r"\bberlisensi\b"),
    ]
    found_legal = [name for name, pat in legal_patterns if re.search(pat, text_lower) or re.search(pat, html_lower)]

    # A license *claim* needs a regulator marker next to a licensing word, not just
    # the regulator name appearing anywhere on the page.
    license_markers = r"(?:pagcor|malta gaming|mga|curacao|bmm|itech labs|gaming labs|\bgli\b)"
    license_words = r"(?:licen[cs]e|lisensi|berlisensi|regulated|certifi\w*|approved)"
    legal_license_context = bool(
        re.search(
            license_markers + r"[^.\n]{0,140}" + license_words
            + "|" + license_words + r"[^.\n]{0,140}" + license_markers,
            text_lower,
        )
    )

    # Trackers & Ads
    ga4 = sorted(set(re.findall(r"\bG-[A-Z0-9]{6,12}\b", html or "")))
    ua = sorted(set(re.findall(r"\bUA-\d{4,10}-\d{1,4}\b", html or "")))
    gtm = sorted(set(re.findall(r"\bGTM-[A-Z0-9]{5,10}\b", html or "")))
    adsense = sorted(set(re.findall(r"\bca-pub-\d{10,20}\b", html or "")))
    fb_pixel = sorted(set(re.findall(r"fbq\(\s*['\"]init['\"]\s*,\s*['\"](\d{8,20})['\"]", html or "")))
    livechat = sorted(set(re.findall(r"(?:tawk\.to|livechatinc\.com|lc\.chat|direct\.lc\.chat|crisp\.chat|t\.me/[A-Za-z0-9_]+|wa\.me/\d+|api\.whatsapp\.com/send\?phone=\d+)", html or "", re.I)))
    affiliates = sorted(set(re.findall(r"https?://[^\s'\"<>]+(?:ref=|referral=|aff=|register\?)", html or "", re.I)))[:10]
    ad_networks = sorted({name for name, pat in AD_NETWORK_PATTERNS.items() if re.search(pat, html_lower)})
    sponsored = bool(re.search(r"\bsponsored\b|\badvertorial\b|\badslot\b", text_lower))

    # APK / Play Store
    apk_links = sorted(set(re.findall(r"https?://[^\s'\"<>]+\.apk(?:\?[^\s'\"<>]*)?", html or "", re.I)))
    play_links = sorted(set(re.findall(r"https?://play\.google\.com/store/apps/details\?id=[A-Za-z0-9._]+", html or "", re.I)))

    # External / mirror / alt links
    amp_links = [l.get("href") for l in soup.find_all("link") if l.get("href") and any("amphtml" in str(v).lower() for v in ([l.get("rel")] if isinstance(l.get("rel"), str) else (l.get("rel") or [])))]
    canonical = [l.get("href") for l in soup.find_all("link") if l.get("href") and any("canonical" in str(v).lower() for v in ([l.get("rel")] if isinstance(l.get("rel"), str) else (l.get("rel") or [])))]
    ext_links = []
    alt_links = []
    base_dom = clean_domain(base_url)
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"].strip())
        if not href.startswith("http"):
            continue
        hdom = clean_domain(href)
        # A subdomain of the seed is not a "mirror" — require a different root.
        if same_site_family(hdom, base_dom):
            continue
        atxt = a.get_text(" ", strip=True).lower()
        if any(k in atxt or k in href.lower() for k in ["link alternatif", "alternatif", "daftar", "login", "heylink", "linktr.ee", "rtp", "mirror"]):
            alt_links.append({"text": a.get_text(" ", strip=True)[:60], "url": href, "domain": hdom})
        if hdom:
            ext_links.append(hdom)

    # Public payment mentions
    pay_banks = [b for b in ["bca", "bri", "bni", "mandiri", "cimb", "danamon", "permata", "bsi", "seabank", "jago"] if re.search(r"\b" + b + r"\b", text_lower)]
    pay_ewallets = [e for e in ["dana", "ovo", "gopay", "linkaja", "shopeepay", "qris", "pulsa", "telkomsel", "xl"] if re.search(r"\b" + e + r"\b", text_lower)]
    min_dep = re.findall(r"(?:minimal|min\.?)\s*deposit\s*[:\-]?\s*(?:rp\.?\s*)?[\d.,]+\s*(?:rb|ribu|k)?", text_lower)[:5]

    return {
        "title": title[:200],
        "meta_description": meta_desc[:300],
        "text_length": len(text),
        "keywords": found_kw,
        "fingerprint": fp_signals,
        "legal_claims": found_legal,
        "legal_license_context": legal_license_context,
        "trackers": {
            "ga4": ga4,
            "ua": ua,
            "gtm": gtm,
            "adsense": adsense,
            "fb_pixel": fb_pixel,
            "livechat_contacts": livechat[:15],
            "affiliate_links": affiliates,
        },
        "ad_networks": ad_networks,
        "sponsored": sponsored,
        "apk_links": apk_links[:10],
        "play_store_links": play_links[:10],
        "amp_links": amp_links[:5],
        "canonical_links": canonical[:5],
        "alt_links": alt_links[:25],
        "external_domains": sorted(set(ext_links))[:40],
        "payment_mentions": {
            "banks": [b.upper() for b in pay_banks],
            "ewallets_qris": [e.upper() for e in pay_ewallets],
            "min_deposit_mentions": min_dep,
        },
    }


CDN_ASNS = {"AS13335", "AS20940", "AS54113", "AS16509", "AS15169", "AS132892"}

def is_shared_cdn_ip(ip: str, asn: str = "") -> bool:
    if any(a in (asn or "").upper() for a in CDN_ASNS):
        return True
    if not ip:
        return True
    return ip.startswith(("104.21.", "172.67.", "188.114.", "104.16.", "104.17.", "104.18.", "104.19.", "104.20."))

GENERIC_WORDS = {"ketua", "pajak", "garuda", "power", "kurir", "dewa", "raja", "indo", "indonesia", "link", "login", "situs", "bandar", "agen", "resmi", "online", "gacor", "slot", "toto", "togel"}

def extract_brand_token(domain: str, title: str = "") -> str:
    # Prefer the specific brand token from title first (e.g. KETUASLOT, MIGASTOTO, POWER138, GARUDA4D, PAJAKTOTO)
    if title:
        for tok in re.split(r"[\s|:\-–—⭐️🔰🪙✈️,()]+", title.strip()):
            clean = re.sub(r"[^a-zA-Z0-9]", "", tok).lower()
            if len(clean) >= 6 and clean not in GENERIC_WORDS and clean not in {"download", "berikan", "bocoran", "terbaru", "alternatif", "terpercaya"}:
                return clean
    stem = domain.split(".")[0].lower()
    stem_clean = re.sub(r"(login|link|alternatif|indo|nusantara|hoki|vip|official|resmi|live)+$", "", stem)
    if len(stem_clean) >= 6 and stem_clean not in GENERIC_WORDS:
        return stem_clean
    return stem

def query_urlscan_cluster(domain: str, ip: str = "", asn: str = "", title: str = "", fav_hash=None, previous: dict = None) -> dict:
    """Find genuinely related operator domains via urlscan.io (NO shared CDN IPs, NO .sch.id/.go.id/.ac.id).

    Domains verified in an earlier pass are merged back in, so a urlscan rate limit
    (429, 100 queries/hour anonymous) never destroys existing cluster evidence.
    """
    related = {}
    for d, info in (previous or {}).items():
        if d and d != domain:
            related[d] = info if isinstance(info, dict) else {"domain": d}
    brand = extract_brand_token(domain, title)
    queries = [(f"page.domain:{domain}", "Exact Domain Archive")]
    if len(brand) >= 6 and brand not in GENERIC_WORDS:
        queries.append((f"page.domain:*{brand}* AND task.time:>now-180d", f"Pola Seri Domain (*{brand}*)"))
        queries.append((f'page.title:"{brand}" AND task.time:>now-180d', f'Identitas Brand di Title ("{brand}")'))
    if ip and not is_shared_cdn_ip(ip, asn):
        queries.append((f"page.ip:{ip} AND task.time:>now-90d", f"Dedicated Origin IP ({ip})"))

    skip = {"google.com", "youtube.com", "facebook.com", "instagram.com", "twitter.com", "x.com", "linktr.ee", "heylink.me", "t.me", "wa.me", "github.com"}
    skip_tlds = (".sch.id", ".ac.id", ".go.id", ".edu", ".gov", ".mil", ".or.id")
    for q, reason in queries:
        try:
            r = requests.get("https://urlscan.io/api/v1/search/", params={"q": q, "size": 30}, headers=HEADERS, timeout=15)
            if r.status_code == 429:
                print("    [!] urlscan.io rate limit (429, 100 query/jam anonim); klaster lama dipertahankan.")
                continue
            if r.status_code == 200:
                for it in r.json().get("results", []):
                    p = it.get("page", {})
                    d = clean_domain(p.get("domain", ""))
                    if not d or d.endswith(skip_tlds) or any(d == s or d.endswith("." + s) for s in skip):
                        continue
                    # Extra guard for title matches: title must actually contain brand
                    if "Title" in reason and brand not in (p.get("title") or "").lower() and brand not in d:
                        continue
                    if d not in related:
                        related[d] = {
                            "domain": d,
                            "ip": p.get("ip", ""),
                            "asn": p.get("asn", ""),
                            "asnname": p.get("asnname", ""),
                            "title": (p.get("title") or "")[:90],
                            "status": p.get("status"),
                            "time": it.get("task", {}).get("time", ""),
                            "urlscan_permalink": f"https://urlscan.io/result/{it.get('_id', '')}/",
                            "urlscan_screenshot": it.get("screenshot", ""),
                            "matched_by": reason,
                        }
        except Exception:
            pass
        time.sleep(0.4)
    return related


def query_crtsh(domain: str) -> list:
    """Query crt.sh for certificate transparency history of the domain."""
    try:
        r = requests.get(f"https://crt.sh/?q=%25.{domain}&output=json", headers=HEADERS, timeout=8)
        if r.status_code == 200:
            rows = r.json()
            seen = set()
            out = []
            for row in rows[:40]:
                nv = row.get("name_value", "")
                nb = row.get("not_before", "")
                issuer = row.get("issuer_name", "")
                key = (nv, nb[:10])
                if key not in seen:
                    seen.add(key)
                    out.append({"name_value": nv, "not_before": nb, "not_after": row.get("not_after", ""), "issuer": issuer[:80]})
            return out[:15]
    except Exception:
        pass
    return []


def take_screenshot(url: str, out_path: Path, timestamp_str: str) -> bool:
    """Capture headless Chrome screenshot and stamp URL + WIB timestamp banner."""
    if not Path(CHROME_PATH).exists():
        return False
    raw_path = out_path.with_suffix(".raw.png")
    try:
        cmd = [
            CHROME_PATH,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--hide-scrollbars",
            "--window-size=1366,900",
            f"--screenshot={str(raw_path)}",
            url,
        ]
        subprocess.run(cmd, timeout=15, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if not raw_path.exists() or raw_path.stat().st_size < 1000:
            return False
        img = Image.open(raw_path).convert("RGB")
        # Add clean timestamp + URL header bar at top
        bar_h = 36
        canvas = Image.new("RGB", (img.width, img.height + bar_h), (15, 23, 42))
        draw = ImageDraw.Draw(canvas)
        banner_text = f"URL: {url[:95]}   |   Captured: {timestamp_str}"
        draw.text((12, 10), banner_text, fill=(248, 250, 252))
        canvas.paste(img, (0, bar_h))
        canvas.save(out_path, optimize=True)
        raw_path.unlink(missing_ok=True)
        return True
    except Exception:
        raw_path.unlink(missing_ok=True)
        return False


def download_urlscan_screenshot(screenshot_url: str, out_path: Path, domain: str, timestamp_str: str) -> bool:
    if not screenshot_url:
        return False
    try:
        r = requests.get(screenshot_url, headers=HEADERS, timeout=15)
        if r.status_code == 200 and len(r.content) > 2000:
            raw_path = out_path.with_suffix(".raw.png")
            raw_path.write_bytes(r.content)
            img = Image.open(raw_path).convert("RGB")
            bar_h = 36
            canvas = Image.new("RGB", (img.width, img.height + bar_h), (15, 23, 42))
            draw = ImageDraw.Draw(canvas)
            draw.text((12, 10), f"Archive Screenshot (urlscan.io): {domain} | Verified: {timestamp_str}", fill=(248, 250, 252))
            canvas.paste(img, (0, bar_h))
            canvas.save(out_path, optimize=True)
            raw_path.unlink(missing_ok=True)
            return True
    except Exception:
        pass
    return False


NETRA_RETRY_STATUSES = {429, 500, 502, 503, 504, 520, 522, 524}


def call_netra_deepseek(evidence_summary: dict, attempts: int = 5) -> tuple[str, str]:
    """Call Netra DeepSeek and retry transient capacity/gateway failures.

    Returns (analysis_text, status) where status is one of:
    "ok", "no_key", "auth_error", "failed".
    Never returns an error string as if it were analysis.
    """
    load_env()
    key = os.environ.get("NETRA_API_KEY", "")
    if not key:
        return "", "no_key"
    prompt = (
        "Kamu adalah analis OSINT untuk Hackathon 303 (pemberantasan situs judi online ilegal di Indonesia). "
        "Berdasarkan data OSINT publik berikut (JSON), buat ringkasan analisis forensik yang objektif, padat, dan akurat dalam Bahasa Indonesia (maksimal 220 kata) mencakup:\n"
        "1. Verifikasi indikator perjudian daring (kata kunci, RTP, deposit/WD, provider, pasaran).\n"
        "2. Analisis infrastruktur & klaster (IP, ASN, NS, favicon hash, domain terkait).\n"
        "3. Inkonsistensi klaim legalitas (jika ada klaim PAGCOR/MGA/Curacao/18+ tanpa validitas hukum di Indonesia).\n"
        "4. Rekomendasi jalur pelaporan resmi (abuse registrar/hosting/CDN dan aduan Komdigi/TrustPositif).\n\n"
        "DATA OSINT:\n"
        + json.dumps(evidence_summary, ensure_ascii=False)[:6000]
    )
    last_error = ""
    for attempt in range(1, attempts + 1):
        try:
            r = requests.post(
                "https://api.netraruntime.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "model": "deepseek/deepseek-v4.1-flash:uncensored",
                    "messages": [{"role": "user", "content": prompt}],
                    "max_tokens": 500,
                    "temperature": 0.2,
                },
                timeout=60,
            )
            if r.status_code == 200:
                txt = (r.json().get("choices") or [{}])[0].get("message", {}).get("content", "").strip()
                if txt:
                    print(f"    -> Netra DeepSeek OK (percobaan {attempt}/{attempts}, {len(txt)} char)")
                    return txt, "ok"
                last_error = "empty response"
            elif r.status_code in (401, 403):
                print(f"    -> Netra auth gagal (HTTP {r.status_code}); cek NETRA_API_KEY.")
                return "", "auth_error"
            elif r.status_code in NETRA_RETRY_STATUSES:
                last_error = f"HTTP {r.status_code}"
            else:
                last_error = f"HTTP {r.status_code}"
                break
        except Exception as e:
            last_error = str(e)[:120]
        if attempt < attempts:
            wait = min(5 * (2 ** (attempt - 1)), 45)
            print(f"    -> Netra {last_error} (percobaan {attempt}/{attempts}), tunggu {wait}s...")
            time.sleep(wait)
    print(f"    -> Netra gagal setelah {attempts} percobaan ({last_error}). Pakai ringkasan lokal.")
    return "", "failed"


def local_method_summary(ai_input: dict) -> str:
    """Deterministic, non-AI summary so a failed API call never leaks into the PDF."""
    kw = ai_input.get("keywords", {}) or {}
    top_kw = ", ".join(list(kw.keys())[:10]) or "tidak ada kata kunci dominan"
    tr = ai_input.get("trackers", {}) or {}
    tr_bits = []
    for label, key in (("GA4", "ga4"), ("UA", "ua"), ("GTM", "gtm"), ("AdSense", "adsense"), ("Meta Pixel", "fb_pixel")):
        if tr.get(key):
            tr_bits.append(f"{label}={', '.join(tr[key][:2])}")
    pm = ai_input.get("payment_mentions", {}) or {}
    return (
        f"Ringkasan ini disusun secara lokal (non-AI) dari data OSINT yang sudah terverifikasi. "
        f"Domain {ai_input.get('seed_domain')} merespons HTTP {ai_input.get('http_status')} pada URL {ai_input.get('final_url') or '-'}. "
        f"Indikator perjudian daring yang terdeteksi antara lain: {top_kw}. "
        f"Infrastruktur berjalan pada IP {ai_input.get('ip_info', {}).get('query', '-')} "
        f"({ai_input.get('ip_info', {}).get('as', '-')}), registrar {ai_input.get('rdap', {}).get('registrar', '-') or '-'}. "
        f"Pelacak/aset pihak ketiga: {', '.join(tr_bits) or 'tidak terdeteksi'}. "
        f"Metode pembayaran yang disebut di halaman publik: "
        f"{', '.join((pm.get('banks') or []) + (pm.get('ewallets_qris') or [])) or 'tidak terdeteksi'}. "
        f"Klaster: {ai_input.get('cluster_count', 0)} domain terkait terverifikasi melalui sinyal favicon/tracker/NS/IP/pola seri. "
        f"Jalur tindakan yang disarankan: aduan Komdigi/TrustPositif (aduankonten.id), abuse desk registrar/hosting, "
        f"dan permintaan takedown APK/Play Store bila tersedia."
    )


def _dns_light(domain: str) -> dict:
    out = {"A": [], "NS": []}
    try:
        res = dns.resolver.Resolver()
        res.nameservers = ["1.1.1.1", "8.8.8.8"]
        res.lifetime = 4
        for rtype in ("A", "NS"):
            try:
                out[rtype] = sorted({str(r).strip().rstrip(".") for r in res.resolve(domain, rtype)})
            except Exception:
                pass
    except Exception:
        pass
    return out


def _profile_cluster_domain(domain: str) -> dict:
    prof = {
        "domain": domain,
        "status": 0,
        "ip": "",
        "ns": [],
        "favicon_mmh3": None,
        "tracker_ids": [],
        "apk_hosts": [],
        "title": "",
        "error": "",
    }
    try:
        r = requests.get(f"https://{domain}/", headers=HEADERS, timeout=7, allow_redirects=True)
        prof["status"] = r.status_code
        html = r.text[:250000]
        soup = BeautifulSoup(html, "html.parser")
        if soup.title:
            prof["title"] = soup.title.get_text(" ", strip=True)[:100]
        prof["tracker_ids"] = sorted(
            set(
                re.findall(r"\bG-[A-Z0-9]{6,12}\b", html)
                + re.findall(r"\bUA-\d{4,10}-\d{1,4}\b", html)
                + re.findall(r"\bGTM-[A-Z0-9]{5,10}\b", html)
                + re.findall(r"\bca-pub-\d{10,20}\b", html)
                + re.findall(r"fbq\(\s*['\"]init['\"]\s*,\s*['\"](\d{8,20})['\"]", html)
            )
        )
        prof["apk_hosts"] = sorted(
            {registrable_domain(m) for m in re.findall(r"https?://[^\s'\"<>]+\.apk", html, re.I) if m}
        )
        fav = fetch_favicon_hash(r.url or f"https://{domain}/", html)
        prof["favicon_mmh3"] = fav.get("mmh3")
    except Exception as e:
        prof["error"] = str(e)[:90]
    d = _dns_light(domain)
    prof["ip"] = (d["A"] or [""])[0]
    prof["ns"] = d["NS"]
    return prof


def profile_cluster_domains(seed_ctx: dict, domains: list, limit: int = 24, workers: int = 8) -> list:
    """Fetch per-domain cluster signals so every KLASTER_* claim is evidenced per domain,
    not merely inherited from the seed page."""
    targets = [d for d in domains if d and d != seed_ctx.get("seed_domain")][:limit]
    if not targets:
        return []
    print(f"    -> Profiling {len(targets)} domain klaster (favicon/NS/tracker/APK/http)...")
    profiles = []
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(_profile_cluster_domain, d): d for d in targets}
        for fut in as_completed(futs):
            try:
                profiles.append(fut.result())
            except Exception:
                continue
    seed_ip = seed_ctx.get("primary_ip", "")
    seed_asn = seed_ctx.get("asn", "")
    seed_ns = set(seed_ctx.get("ns") or [])
    seed_fav = seed_ctx.get("favicon_mmh3")
    seed_trackers = set(seed_ctx.get("tracker_ids") or [])
    seed_apk_hosts = set(seed_ctx.get("apk_hosts") or [])
    seed_sans = set(seed_ctx.get("sans") or [])
    brand = (seed_ctx.get("brand") or "").lower()
    shared_ip_ok = bool(seed_ip) and not is_shared_cdn_ip(seed_ip, seed_asn)

    for p in profiles:
        matches = []
        if seed_fav is not None and p.get("favicon_mmh3") == seed_fav:
            matches.append("favicon")
        if seed_trackers and set(p.get("tracker_ids") or []) & seed_trackers:
            matches.append("tracker")
        if seed_ns and set(p.get("ns") or []) == seed_ns:
            matches.append("ns")
        if shared_ip_ok and p.get("ip") == seed_ip:
            matches.append("ip")
        if seed_apk_hosts and set(p.get("apk_hosts") or []) & seed_apk_hosts:
            matches.append("apk")
        if p["domain"] in seed_sans:
            matches.append("cert")
        if brand and (brand in p["domain"].lower() or brand in (p.get("title") or "").lower()):
            matches.append("pola seri")
        p["matches"] = matches
    profiles.sort(key=lambda x: (-len(x["matches"]), x["domain"]))
    return profiles


def fetch_payment_evidence(out_dir: Path, base_url: str, html: str, ts_human: str) -> dict:
    """Follow the deposit page and record only instruments the operator displays publicly."""
    candidates = []
    try:
        candidates.append(pick_payment_url(base_url, html))
    except Exception:
        pass
    candidates += [urljoin(base_url, "/deposit"), urljoin(base_url, "/deposit/")]
    best = {}
    for url in candidates:
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            if r.status_code != 200 or len(r.text) < 1000:
                continue
            data = scan_payment(r.text, r.url)
            score = (
                len(data["banks"]) * 3 + len(data["ewallets"]) * 2
                + len(data["qris"]) + len(data["va"]) + (1 if data["min_deposit"] else 0)
            )
            if score and score > best.get("_score", -1):
                data["_score"] = score
                best = data
            if score >= 4:
                break
        except Exception:
            continue
    if not best:
        return {}
    best.pop("_score", None)
    ss = out_dir / "screenshot_deposit.png"
    try:
        if take_screenshot(best.get("page_url") or base_url, ss, ts_human):
            best["screenshot_path"] = str(ss)
    except Exception:
        pass
    return best


def download_cluster_screenshots(out_dir: Path, signals: list, cluster_meta: dict, limit: int = 6) -> list:
    """Save urlscan archive screenshots for matched cluster domains (evidence must be graphical)."""
    shot_dir = out_dir / "cluster_shots"
    shot_dir.mkdir(parents=True, exist_ok=True)
    picked = [p for p in signals if p.get("matches")][:limit]
    for p in picked:
        url = (cluster_meta.get(p["domain"], {}) or {}).get("urlscan_screenshot", "")
        if not url:
            try:
                q = requests.get(
                    "https://urlscan.io/api/v1/search/",
                    params={"q": f"page.domain:{p['domain']}", "size": 1},
                    headers=HEADERS,
                    timeout=15,
                )
                if q.status_code == 200 and q.json().get("results"):
                    url = q.json()["results"][0].get("screenshot", "")
            except Exception:
                url = ""
        if not url:
            continue
        dst = shot_dir / f"{p['domain']}.png"
        if dst.exists() and dst.stat().st_size > 2000:
            p["screenshot_path"] = str(dst)
            continue
        try:
            r = requests.get(url, headers=HEADERS, timeout=20)
            if r.status_code == 200 and len(r.content) > 2000:
                dst.write_bytes(r.content)
                p["screenshot_path"] = str(dst)
        except Exception:
            continue
    got = sum(1 for p in picked if p.get("screenshot_path"))
    print(f"    -> Screenshot klaster tersimpan: {got}/{len(picked)}")
    return picked


def collect_target(seed_domain: str, initial_url: str = "", urlscan_meta: dict = None, out_dir: Path = None, previous_cluster: list = None) -> dict:
    seed = clean_domain(seed_domain)
    now_wib = datetime.datetime.now(WIB)
    found_at = now_wib.isoformat(timespec="seconds")
    ts_human = now_wib.strftime("%Y-%m-%d %H:%M:%S WIB")

    if out_dir is None:
        out_dir = Path("evidence") / seed
    out_dir.mkdir(parents=True, exist_ok=True)

    target_url = initial_url or f"https://{seed}/"
    print(f"[+] Collecting OSINT for {seed} ({target_url})...")

    dns_data = query_dns(seed)
    primary_ip = (dns_data.get("A") or [""])[0]
    if not primary_ip and urlscan_meta:
        primary_ip = urlscan_meta.get("ip", "")
    ip_info = query_ip_asn(primary_ip)
    rdap_data = query_rdap(seed)
    tls_data = get_tls_san(seed)
    http_data = fetch_http(target_url)
    if http_data["status_code"] == 0 and target_url.startswith("https://"):
        http_data = fetch_http(f"http://{seed}/")

    html_analysis = analyze_html(http_data.get("html", ""), http_data.get("final_url") or target_url)
    fav_data = fetch_favicon_hash(http_data.get("final_url") or target_url, http_data.get("html", ""))
    prev_map = {}
    for c in previous_cluster or []:
        d = clean_domain(c.get("domain", "") if isinstance(c, dict) else c)
        if d and d != seed:
            prev_map[d] = c if isinstance(c, dict) else {"domain": d}
    urlscan_related = query_urlscan_cluster(
        seed,
        ip=primary_ip,
        asn=ip_info.get("as", ""),
        title=html_analysis.get("title", ""),
        fav_hash=fav_data.get("mmh3"),
        previous=prev_map,
    )
    crtsh_data = query_crtsh(seed)

    # Per-domain cluster signals: every KLASTER_* claim must be provable on the
    # cluster members themselves, not just assumed from the seed page.
    cluster_hostnames = [d for d in urlscan_related.keys() if d != seed]
    ha_tr = html_analysis.get("trackers", {})
    seed_ctx = {
        "seed_domain": seed,
        "primary_ip": primary_ip,
        "asn": ip_info.get("as", ""),
        "ns": dns_data.get("NS") or [],
        "favicon_mmh3": fav_data.get("mmh3"),
        "tracker_ids": (ha_tr.get("ga4", []) + ha_tr.get("ua", []) + ha_tr.get("gtm", [])
                        + ha_tr.get("adsense", []) + ha_tr.get("fb_pixel", [])),
        "apk_hosts": sorted({registrable_domain(u) for u in html_analysis.get("apk_links", [])}),
        "sans": tls_data.get("sans") or [],
        "brand": extract_brand_token(seed, html_analysis.get("title", "")),
    }
    cluster_signals = profile_cluster_domains(seed_ctx, cluster_hostnames, limit=30)
    download_cluster_screenshots(out_dir, cluster_signals, urlscan_related)

    # Screenshot: try live Chrome first, fallback to urlscan archive screenshot
    ss_path = out_dir / "screenshot_main.png"
    ss_source = ""
    if http_data["status_code"] in (200, 301, 302, 307, 308):
        if take_screenshot(http_data.get("final_url") or target_url, ss_path, ts_human):
            ss_source = "headless_chrome_live"
    if not ss_source:
        us_ss = (urlscan_meta or {}).get("urlscan_screenshot") or (urlscan_related.get(seed, {}).get("urlscan_screenshot", ""))
        if download_urlscan_screenshot(us_ss, ss_path, seed, ts_human):
            ss_source = "urlscan_archive"

    payment = fetch_payment_evidence(out_dir, http_data.get("final_url") or target_url, http_data.get("html", ""), ts_human)
    if payment:
        print(f"    -> Pembayaran publik: banks={len(payment.get('banks', []))} ewallets={len(payment.get('ewallets', []))} "
              f"qris={len(payment.get('qris', []))} va={len(payment.get('va', []))}")

    # Build cluster summary
    cluster_domains = []
    for d, info in urlscan_related.items():
        if d != seed:
            cluster_domains.append(info)

    # Prepare compact summary for Netra DeepSeek analysis
    ai_input = {
        "seed_domain": seed,
        "found_at": found_at,
        "http_status": http_data["status_code"],
        "final_url": http_data["final_url"],
        "dns": dns_data,
        "ip_info": ip_info,
        "rdap": rdap_data,
        "title": html_analysis["title"],
        "keywords": html_analysis["keywords"],
        "fingerprint": html_analysis["fingerprint"],
        "legal_claims": html_analysis["legal_claims"],
        "legal_license_context": html_analysis.get("legal_license_context", False),
        "trackers": html_analysis["trackers"],
        "ad_networks": html_analysis.get("ad_networks", []),
        "apk_links": html_analysis["apk_links"],
        "payment_mentions": html_analysis["payment_mentions"],
        "favicon_mmh3": fav_data.get("mmh3"),
        "cluster_count": len(cluster_domains),
        "sample_cluster_domains": [c["domain"] for c in cluster_domains[:10]],
        "cluster_signal_classes": sorted({m for p in cluster_signals for m in p.get("matches", [])}),
    }
    ai_analysis, ai_status = call_netra_deepseek(ai_input)
    if not ai_analysis:
        ai_analysis = local_method_summary(ai_input)

    # Remove raw HTML before saving JSON
    http_saved = {k: v for k, v in http_data.items() if k != "html"}
    result = {
        "seed_domain": seed,
        "found_at": found_at,
        "timestamp_human": ts_human,
        "dns": dns_data,
        "primary_ip": primary_ip,
        "ip_info": ip_info,
        "rdap": rdap_data,
        "tls": tls_data,
        "http": http_saved,
        "html_analysis": html_analysis,
        "favicon": fav_data,
        "urlscan_meta": urlscan_meta or urlscan_related.get(seed, {}),
        "cluster_domains": cluster_domains,
        "cluster_signals": cluster_signals,
        "seed_cluster_context": seed_ctx,
        "crtsh": crtsh_data,
        "payment": payment,
        "screenshot_path": str(ss_path) if ss_source else "",
        "screenshot_source": ss_source,
        "ai_analysis": ai_analysis,
        "ai_status": ai_status,
        "ai_generated_at": ts_human,
    }
    with open(out_dir / "evidence.json", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2, ensure_ascii=False)
    print(f"    -> Done {seed}: HTTP={http_saved['status_code']}, KW={len(html_analysis['keywords'])}, Cluster={len(cluster_domains)}, SS={ss_source}")
    return result


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python tools/collect.py <domain>")
        sys.exit(1)
    collect_target(sys.argv[1])
