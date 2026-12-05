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
from pathlib import Path
from urllib.parse import urljoin, urlparse

import dns.resolver
import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont

WIB = datetime.timezone(datetime.timedelta(hours=7))
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
}
CHROME_PATH = r"C:\Program Files\Google\Chrome\Application\chrome.exe"


def load_env():
    env_path = Path(".env")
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
        for link in soup.find_all("link", rel=lambda x: x and "icon" in " ".join(x).lower()):
            href = link.get("href")
            if href:
                candidates.append(urljoin(base_url, href))
    candidates.append(urljoin(base_url, "/favicon.ico"))
    for c in candidates:
        try:
            r = requests.get(c, headers=HEADERS, timeout=10)
            if r.status_code == 200 and len(r.content) > 20:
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

    # Legal claims
    legal_terms = [
        "pagcor", "bmm testlabs", "bmm", "mga", "malta gaming", "curacao",
        "gaming labs", "gli", "itech labs", "18+", "responsible gaming",
        "syarat & ketentuan", "syarat dan ketentuan", "terms", "lisensi resmi", "berlisensi",
    ]
    found_legal = [t for t in legal_terms if t in text_lower or t in html_lower]

    # Trackers & Ads
    ga4 = sorted(set(re.findall(r"\bG-[A-Z0-9]{6,12}\b", html or "")))
    ua = sorted(set(re.findall(r"\bUA-\d{4,10}-\d{1,4}\b", html or "")))
    gtm = sorted(set(re.findall(r"\bGTM-[A-Z0-9]{5,10}\b", html or "")))
    adsense = sorted(set(re.findall(r"\bca-pub-\d{10,20}\b", html or "")))
    fb_pixel = sorted(set(re.findall(r"fbq\(\s*['\"]init['\"]\s*,\s*['\"](\d{8,20})['\"]", html or "")))
    livechat = sorted(set(re.findall(r"(?:tawk\.to|livechatinc\.com|lc\.chat|direct\.lc\.chat|crisp\.chat|t\.me/[A-Za-z0-9_]+|wa\.me/\d+|api\.whatsapp\.com/send\?phone=\d+)", html or "", re.I)))
    affiliates = sorted(set(re.findall(r"https?://[^\s'\"<>]+(?:ref=|referral=|aff=|register\?)", html or "", re.I)))[:10]

    # APK / Play Store
    apk_links = sorted(set(re.findall(r"https?://[^\s'\"<>]+\.apk(?:\?[^\s'\"<>]*)?", html or "", re.I)))
    play_links = sorted(set(re.findall(r"https?://play\.google\.com/store/apps/details\?id=[A-Za-z0-9._]+", html or "", re.I)))

    # External / mirror / alt links
    amp_links = [l.get("href") for l in soup.find_all("link", rel=lambda x: x and "amphtml" in " ".join(x).lower()) if l.get("href")]
    canonical = [l.get("href") for l in soup.find_all("link", rel=lambda x: x and "canonical" in " ".join(x).lower()) if l.get("href")]
    ext_links = []
    alt_links = []
    base_dom = clean_domain(base_url)
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"].strip())
        if not href.startswith("http"):
            continue
        hdom = clean_domain(href)
        atxt = a.get_text(" ", strip=True).lower()
        if any(k in atxt or k in href.lower() for k in ["link alternatif", "alternatif", "daftar", "login", "heylink", "linktr.ee", "rtp", "mirror"]):
            alt_links.append({"text": a.get_text(" ", strip=True)[:60], "url": href, "domain": hdom})
        if hdom and hdom != base_dom:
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
        "trackers": {
            "ga4": ga4,
            "ua": ua,
            "gtm": gtm,
            "adsense": adsense,
            "fb_pixel": fb_pixel,
            "livechat_contacts": livechat[:15],
            "affiliate_links": affiliates,
        },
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

def query_urlscan_cluster(domain: str, ip: str = "", asn: str = "", title: str = "", fav_hash=None) -> dict:
    """Find genuinely related operator domains via urlscan.io (NO shared CDN IPs, NO .sch.id/.go.id/.ac.id)."""
    related = {}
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


def call_netra_deepseek(evidence_summary: dict) -> str:
    """Call Netra DeepSeek API to analyze collected OSINT evidence (required for ai_used & API log)."""
    load_env()
    key = os.environ.get("NETRA_API_KEY", "")
    if not key:
        return "Netra API key tidak ditemukan di .env."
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
            timeout=35,
        )
        if r.status_code == 200:
            return r.json()["choices"][0]["message"]["content"].strip()
        return f"[Netra API HTTP {r.status_code}]"
    except Exception as e:
        return f"[Netra API error: {e}]"


def collect_target(seed_domain: str, initial_url: str = "", urlscan_meta: dict = None, out_dir: Path = None) -> dict:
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
    urlscan_related = query_urlscan_cluster(
        seed,
        ip=primary_ip,
        asn=ip_info.get("as", ""),
        title=html_analysis.get("title", ""),
        fav_hash=fav_data.get("mmh3"),
    )
    crtsh_data = query_crtsh(seed)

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
        "trackers": html_analysis["trackers"],
        "apk_links": html_analysis["apk_links"],
        "payment_mentions": html_analysis["payment_mentions"],
        "favicon_mmh3": fav_data.get("mmh3"),
        "cluster_count": len(cluster_domains),
        "sample_cluster_domains": [c["domain"] for c in cluster_domains[:10]],
    }
    ai_analysis = call_netra_deepseek(ai_input)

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
        "crtsh": crtsh_data,
        "screenshot_path": str(ss_path) if ss_source else "",
        "screenshot_source": ss_source,
        "ai_analysis": ai_analysis,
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
