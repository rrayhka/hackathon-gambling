"""Ekstraksi instrumen pembayaran dari halaman deposit publik.

Hanya mengambil data yang memang dipampang operator (bank, nomor rekening,
nama pemilik, e-wallet, NMID QRIS, prefix VA). Data pribadi pengguna/korban
(NIK, email, nomor HP non-rekening) diredaksi sebelum disimpan.
"""
import re
from urllib.parse import urljoin

BANKS = {
    "BCA": r"\bbca\b",
    "BRI": r"\bbri\b",
    "BNI": r"\bbni\b",
    "MANDIRI": r"\bmandiri\b",
    "CIMB NIAGA": r"\bcimb\b",
    "PERMATA": r"\bpermata\b",
    "DANAMON": r"\bdanamon\b",
    "BSI": r"\bbsi\b|\bbank syariah indonesia\b",
    "SEABANK": r"\bseabank\b",
    "BANK JAGO": r"\bjago\b",
    "BTN": r"\bbtn\b",
    "OCBC": r"\bocbc\b",
    "PANIN": r"\bpanin\b",
    "BTPN": r"\bbtpn\b",
}

EWALLETS = {
    "DANA": r"\bdana\b",
    "OVO": r"\bovo\b",
    "GOPAY": r"\bgo\s?pay\b",
    "LINKAJA": r"\blinkaja\b",
    "SHOPEEPAY": r"\bshopee\s?pay\b",
    "ASTRAPAY": r"\bastrapay\b",
}

GATEWAYS = {
    "Xendit": r"\bxendit\b",
    "Midtrans": r"\bmidtrans\b|\bmidtrans\.com\b",
    "DOKU": r"\bdoku\b",
    "Nicepay": r"\bnicepay\b",
    "Tripay": r"\btripay\b",
    "Duitku": r"\bduitku\b",
    "Winpay": r"\bwinpay\b",
    "iPaymu": r"\bipaymu\b",
    "OY!": r"\boyindonesia\b|\boy!",
    "Faspay": r"\bfaspay\b",
}


def redact(text: str) -> str:
    """Remove victim/user private data before anything is written to the dossier."""
    text = re.sub(r"\b\d{16}\b", "[REDACTED-NIK]", text)  # NIK
    text = re.sub(r"[\w.+-]+@[\w-]+\.[\w.]+", "[REDACTED-EMAIL]", text)
    return text


def _near(text: str, start: int, end: int, radius: int = 180) -> str:
    return text[max(0, start - radius): end + radius]


DIGITS_RE = re.compile(r"(?<![\d.])(\d[\d\s\-]{6,20}\d)(?![\d.])")


def _norm_number(raw: str) -> str:
    return re.sub(r"\D", "", raw)


def _holder_near(chunk: str) -> str:
    m = re.search(
        r"(?:a\.?n\.?|atas nama|nama(?: rekening)?|pemilik)\s*[:.]?\s*([A-Z][A-Za-z' .]{2,40})",
        chunk,
        re.I,
    )
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip()[:40]
    return ""


def pick_payment_url(base_url: str, html: str) -> str:
    """Find the deposit/setor/top-up page linked from the landing page."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    for a in soup.find_all("a", href=True):
        label = (a.get_text(" ", strip=True) + " " + a["href"]).lower()
        if any(k in label for k in ("deposit", "setor", "top up", "topup", "isi saldo")):
            url = urljoin(base_url, a["href"].strip())
            if url.startswith("http"):
                return url
    return urljoin(base_url, "/deposit")


def scan_payment(html: str, page_url: str) -> dict:
    """Extract only instruments the operator displays, with context checks."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html or "", "html.parser")
    flat = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    low = flat.lower()
    out = {
        "page_url": page_url,
        "title": (soup.title.get_text(" ", strip=True) if soup.title else "")[:120],
        "banks": [],
        "ewallets": [],
        "qris": [],
        "va": [],
        "gateways": [],
        "min_deposit": "",
        "hours": "",
    }
    seen = set()

    for name, pat in BANKS.items():
        m = re.search(pat, low)
        if not m:
            continue
        chunk = _near(flat, m.start(), m.end())
        numbers = [n for n in DIGITS_RE.findall(chunk) if 8 <= len(_norm_number(n)) <= 17]
        if not numbers:
            continue
        number = _norm_number(numbers[0])
        holder = _holder_near(chunk)
        key = ("bank", number)
        if key in seen:
            continue
        seen.add(key)
        out["banks"].append({"bank": name, "number": number, "holder": redact(holder), "context": redact(chunk[:220])})

    for name, pat in EWALLETS.items():
        m = re.search(pat, low)
        if not m:
            continue
        chunk = _near(flat, m.start(), m.end())
        numbers = [n for n in DIGITS_RE.findall(chunk) if 10 <= len(_norm_number(n)) <= 15]
        if not numbers:
            continue
        number = _norm_number(numbers[0])
        key = ("ewallet", number)
        if key in seen:
            continue
        seen.add(key)
        out["ewallets"].append({"ewallet": name, "number": number, "holder": redact(_holder_near(chunk))})

    if "qris" in low:
        for nmid in set(re.findall(r"\bID\d{10,16}\b", flat)):
            out["qris"].append({"nmid": nmid, "merchant": ""})
        if not out["qris"]:
            out["qris"].append({"nmid": "", "merchant": "QRIS merchant terpampang tanpa NMID"})

    if "virtual account" in low or re.search(r"\bva\b", low):
        va_nums = [n for n in DIGITS_RE.findall(_near(flat, low.find("virtual account") if "virtual account" in low else 0, len(flat)))
                   if 10 <= len(_norm_number(n)) <= 20]
        for n in va_nums[:4]:
            num = _norm_number(n)
            out["va"].append({"number": num, "prefix": num[:4]})
        out["va"] = out["va"][:4]

    for name, pat in GATEWAYS.items():
        if re.search(pat, low):
            out["gateways"].append(name)

    md = re.search(r"(?:minimal|min\.?)\s*(?:deposit|dp)\s*[:\-]?\s*(?:rp\.?\s*)?([\d.,]+\s*(?:rb|ribu|k|jt|juta)?)", low)
    if md:
        out["min_deposit"] = md.group(1).strip()[:20]
    hrs = re.search(r"(24\s*jam|setiap hari|senin\s*[-–]\s*minggu|\d{2}[.:]\d{2}\s*[-–]\s*\d{2}[.:]\d{2})", low)
    if hrs:
        out["hours"] = hrs.group(1)
    return out
