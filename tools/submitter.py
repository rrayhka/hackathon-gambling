"""
Playwright Auto-Submitter untuk Hackathon 303 (imphnen.dev/hackaton-anti-judol/submit).
- Menggunakan profil Chrome persisten (.imphnen-profile/) agar cukup login 1x secara manual.
- Otomatis retry saat halaman lambat / 502 / 503 / 504 Bad Gateway.
- Menghormati jeda resmi 5 menit antar submit (membaca hitung mundur MM:SS di halaman).
- Tidak melewati CAPTCHA atau rate limit; jika perlu login/verifikasi, berhenti dan tunggu user.
"""
import datetime
import json
import os
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright, TimeoutError as PWTimeout

SUBMIT_URL = "https://imphnen.dev/hackaton-anti-judol/submit"
PROFILE_DIR = Path(".imphnen-profile")
SUBMITTED_FILE = Path("submitted_domains.json")


def find_brave_exe() -> str:
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "BraveSoftware/Brave-Browser/Application/brave.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "BraveSoftware/Brave-Browser/Application/brave.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "BraveSoftware/Brave-Browser/Application/brave.exe",
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return ""


def find_brave_user_data() -> str:
    p = Path(os.environ.get("LOCALAPPDATA", "")) / "BraveSoftware/Brave-Browser/User Data"
    return str(p) if p.exists() else ""


def find_chrome_exe() -> str:
    candidates = [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
    ]
    for p in candidates:
        if p.exists():
            return str(p)
    return ""


def launch_chrome_with_cdp(profile_dir: Path, port: int = 9222) -> str:
    """Start a real Chrome (no Playwright automation flags) and return its CDP URL.

    Google blocks sign-in when the browser reports automation, so the login window
    must be a browser we start ourselves, then Playwright attaches over CDP.
    """
    import subprocess
    import time

    import requests

    exe = find_chrome_exe()
    if not exe:
        raise RuntimeError("Google Chrome tidak ditemukan. Pasang Chrome lalu coba lagi.")
    profile_dir.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(
        [
            exe,
            f"--remote-debugging-port={port}",
            f"--user-data-dir={profile_dir.resolve()}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-features=Translate",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    cdp = f"http://127.0.0.1:{port}"
    for _ in range(40):
        try:
            if requests.get(f"{cdp}/json/version", timeout=1).status_code == 200:
                return cdp
        except Exception:
            pass
        time.sleep(0.5)
    raise RuntimeError(f"Chrome dengan CDP port {port} tidak siap. Tutup Chrome lain lalu coba lagi.")


def open_browser_context(p, browser: str = "brave", profile_dir: str = "Default", cdp_url: str = "", headless: bool = False):
    """Buka Brave (default profile yang sudah login), Chrome, atau attach via CDP."""
    if cdp_url:
        print(f"[*] Menyambung ke browser aktif via CDP: {cdp_url}")
        b = p.chromium.connect_over_cdp(cdp_url)
        ctx = b.contexts[0] if b.contexts else b.new_context()
        return ctx, True  # is_cdp=True (jangan close browser user)

    if browser == "brave" and not (find_brave_exe() and find_brave_user_data()):
        print("[!] Brave tidak terpasang; memakai Chrome (profil .imphnen-profile).")
        browser = "chrome"

    if browser == "brave":
        exe = find_brave_exe()
        ud = find_brave_user_data()
        if not exe or not ud:
            raise RuntimeError("Brave Browser atau folder User Data tidak ditemukan. Pakai --browser chrome atau --cdp.")
        print(f"[*] Membuka Brave Browser dengan profil '{profile_dir}' ({ud})...")
        print("    (Pastikan semua jendela Brave sudah ditutup dulu agar profil tidak terkunci!)")
        try:
            ctx = p.chromium.launch_persistent_context(
                ud,
                executable_path=exe,
                headless=headless,
                viewport={"width": 1366, "height": 860},
                args=[f"--profile-directory={profile_dir}"],
            )
            return ctx, False
        except Exception as e:
            raise RuntimeError(
                f"Gagal membuka profil Brave (kemungkinan Brave masih terbuka). "
                f"Tutup semua jendela Brave lalu coba lagi! Detail: {str(e)[:120]}"
            ) from e

    # Chrome: start it ourselves (tanpa flag otomasi Playwright), lalu attach via CDP
    # supaya Google/OAuth tidak menolak login dengan "browser may not be secure".
    if headless:
        PROFILE_DIR.mkdir(exist_ok=True)
        ctx = p.chromium.launch_persistent_context(
            str(PROFILE_DIR.resolve()),
            channel="chrome",
            headless=True,
            viewport={"width": 1366, "height": 860},
        )
        return ctx, False
    port = int(os.environ.get("JUDOL_CDP_PORT", "9222"))
    cdp = launch_chrome_with_cdp(PROFILE_DIR, port=port)
    print(f"[*] Chrome normal berjalan, attach via CDP: {cdp}")
    browser_obj = p.chromium.connect_over_cdp(cdp)
    ctx = browser_obj.contexts[0] if browser_obj.contexts else browser_obj.new_context()
    return ctx, False


def load_submitted() -> dict:
    """Return {domain: {"submissions": n, "last": iso}}. Tolerates the old list format."""
    if not SUBMITTED_FILE.exists():
        return {}
    try:
        raw = json.loads(SUBMITTED_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if isinstance(raw, list):
        now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).isoformat(timespec="seconds")
        return {d: {"submissions": 1, "last": now} for d in raw}
    if isinstance(raw, dict):
        return raw
    return {}


def save_submitted(state: dict):
    SUBMITTED_FILE.write_text(json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8")


def record_submission(state: dict, domain: str):
    now = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7))).isoformat(timespec="seconds")
    entry = state.get(domain) or {"submissions": 0, "last": ""}
    entry["submissions"] = int(entry.get("submissions", 0)) + 1
    entry["last"] = now
    state[domain] = entry


def found_at_age_hours(claims_path: Path) -> float | None:
    """Age of the recorded finding time, in hours (None when unreadable)."""
    try:
        c = json.loads(claims_path.read_text(encoding="utf-8"))
        found = datetime.datetime.fromisoformat(c["found_at"])
        now = datetime.datetime.now(found.tzinfo or datetime.timezone.utc)
        return (now - found).total_seconds() / 3600
    except Exception:
        return None


MAX_FOUND_AGE_HOURS = 24
MAX_UPDATES = 5


def wait_turnstile(page, timeout_s: int = 120) -> bool:
    """Tunggu token Cloudflare Turnstile (invisible). Klik kotak bila perlu."""
    for sec in range(0, timeout_s, 3):
        try:
            tok = page.evaluate(
                "() => { const el = document.querySelector('input[name=\"cf-turnstile-response\"], textarea[name=\"cf-turnstile-response\"]'); return el ? el.value : null; }"
            )
            if tok is None:
                return True  # halaman tidak memakai Turnstile
            if tok:
                return True
            for fr in page.frames:
                if "challenges.cloudflare.com" in fr.url:
                    try:
                        box = fr.locator("input[type=checkbox]").first
                        if box.is_visible():
                            box.click()
                    except Exception:
                        pass
        except Exception:
            pass
        if sec and sec % 30 == 0:
            print(f"  [⏳] Menunggu verifikasi Cloudflare Turnstile ({sec}s)...")
        page.wait_for_timeout(3000)
    return False


def goto_with_gateway_retry(page, url: str, max_retries: int = 12):
    """Buka halaman dengan auto-retry jika kena 502/503/504 Bad Gateway atau timeout."""
    for attempt in range(1, max_retries + 1):
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
            status = resp.status if resp else 0
            body_txt = (page.content() or "")[:4000].lower()
            is_gw_err = (
                status in (500, 502, 503, 504, 520, 522, 524)
                or "bad gateway" in body_txt
                or "502 bad gateway" in body_txt
                or "504 gateway" in body_txt
                or "gateway time-out" in body_txt
            )
            if not is_gw_err:
                return status
            wait_s = min(5 * attempt, 30)
            print(f"  [!] Server gateway/error (HTTP {status}), retry {attempt}/{max_retries} dalam {wait_s} detik...")
            time.sleep(wait_s)
        except PWTimeout:
            wait_s = min(5 * attempt, 30)
            print(f"  [!] Halaman timeout, retry {attempt}/{max_retries} dalam {wait_s} detik...")
            time.sleep(wait_s)
        except Exception as e:
            wait_s = min(5 * attempt, 30)
            print(f"  [!] Error jaringan ({str(e)[:80]}), retry {attempt}/{max_retries} dalam {wait_s} detik...")
            time.sleep(wait_s)
    raise RuntimeError(f"Gagal membuka {url} setelah {max_retries} percobaan (gateway/timeout).")


def wait_cooldown_if_any(page):
    """Jika kotak jeda 5 menit muncul, tunggu otomatis sampai habis lalu reload."""
    while True:
        txt = page.inner_text("body")
        m = re.search(r"dikirim dalam\s+(\d{1,2}):(\d{2})", txt, re.I)
        if not m:
            return
        mins, secs = int(m.group(1)), int(m.group(2))
        total_wait = mins * 60 + secs + 5
        print(f"  [⏳] Jeda resmi 5 menit terdeteksi ({mins:02d}:{secs:02d}). Menunggu {total_wait} detik...")
        time.sleep(total_wait)
        goto_with_gateway_retry(page, SUBMIT_URL)
        time.sleep(2)


def interactive_login(browser: str = "brave", profile_dir: str = "Default", cdp_url: str = ""):
    """Buka browser (default Brave profil Default) agar user cek/login 1x."""
    print(f"[*] Membuka {browser} ({SUBMIT_URL})...")
    with sync_playwright() as p:
        ctx, is_cdp = open_browser_context(p, browser=browser, profile_dir=profile_dir, cdp_url=cdp_url, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        goto_with_gateway_retry(page, SUBMIT_URL)
        input("\n>>> Pastikan halaman Submit tampil (sudah login), lalu tekan ENTER di sini... ")
        if not is_cdp:
            ctx.close()
    print("[+] Selesai! Sekarang jalankan: .\\judol submit")


def plan_submit_queue(domains: list, force: bool = False) -> list:
    """Filter domains against submission rules without opening a browser."""
    submitted = load_submitted()
    queue = []
    for d in domains:
        sub_dir = Path("submissions") / d
        c_path = sub_dir / "claims.json"
        p_path = sub_dir / f"dossier-{d}.pdf"
        if not c_path.exists() or not p_path.exists():
            print(f"  [skip] File tidak lengkap untuk {d}")
            continue
        entry = submitted.get(d) or {}
        count = int(entry.get("submissions", 0))
        if count and not force:
            print(f"  [skip] {d} sudah tercatat terkirim {count}x (pakai --force untuk kirim update).")
            continue
        if count >= 1 + MAX_UPDATES:
            print(f"  [skip] {d} sudah {count} submission; batas update resmi adalah {MAX_UPDATES}x.")
            continue
        age = found_at_age_hours(c_path)
        if age is not None and age > MAX_FOUND_AGE_HOURS:
            print(f"  [skip] found_at {d} berumur {age:.1f} jam (> {MAX_FOUND_AGE_HOURS} jam); jalankan: .\\judol revalidate {d}")
            continue
        queue.append((d, c_path.resolve(), p_path.resolve()))
    return queue

def submit_queue(domains: list, force: bool = False, headless: bool = False, dry_run: bool = False, browser: str = "brave", profile_dir: str = "Default", cdp_url: str = ""):
    """Upload claims.json + dossier PDF satu per satu dengan auto-retry gateway & jeda 5 menit."""
    submitted = load_submitted()
    queue = plan_submit_queue(domains, force)
    if not queue:
        print("Tidak ada antrean domain untuk disubmit.")
        return

    print(f"[*] Memulai antrean auto-submit ({len(queue)} domain): {', '.join(x[0] for x in queue)}")
    with sync_playwright() as p:
        ctx, is_cdp = open_browser_context(p, browser=browser, profile_dir=profile_dir, cdp_url=cdp_url, headless=headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()

        for idx, (dom, c_path, p_path) in enumerate(queue, 1):
            print(f"\n[{idx}/{len(queue)}] Memproses submit: {dom}")
            goto_with_gateway_retry(page, SUBMIT_URL)
            time.sleep(2)

            # Cek apakah masih di halaman login
            body_txt = page.inner_text("body").lower()
            if "pilih claims.json" not in body_txt and "dikirim dalam" not in body_txt:
                if "masuk" in body_txt or "login" in body_txt or "sign in" in body_txt:
                    print("  [!] Kamu belum login! Silakan login dulu di jendela Chrome, lalu tekan ENTER di terminal...")
                    input("  >>> Tekan ENTER setelah login... ")
                    goto_with_gateway_retry(page, SUBMIT_URL)
                    time.sleep(2)

            # Tunggu jeda 5 menit jika sedang aktif
            wait_cooldown_if_any(page)

            # Pilih dua file input (claims.json dan dossier PDF)
            file_inputs = page.locator('input[type="file"]')
            cnt = file_inputs.count()
            if cnt < 2:
                print(f"  [!] Form upload tidak ditemukan (input[type=file]={cnt}). Reload & retry...")
                goto_with_gateway_retry(page, SUBMIT_URL)
                time.sleep(2)
                wait_cooldown_if_any(page)
                file_inputs = page.locator('input[type="file"]')
                cnt = file_inputs.count()

            if cnt < 2:
                print(f"  [ERROR] Tetap gagal menemukan 2 input file untuk {dom}. Lewati.")
                continue

            # Deteksi mana input JSON dan mana input PDF berdasarkan atribut accept
            json_idx, pdf_idx = 0, 1
            for i in range(cnt):
                acc = (file_inputs.nth(i).get_attribute("accept") or "").lower()
                if "json" in acc:
                    json_idx = i
                elif "pdf" in acc:
                    pdf_idx = i

            file_inputs.nth(json_idx).set_input_files(str(c_path))
            time.sleep(1)
            file_inputs.nth(pdf_idx).set_input_files(str(p_path))
            print(f"  [+] File dipilih: {c_path.name} & {p_path.name}")

            # Tunggu preview muncul
            time.sleep(3)
            preview_txt = page.inner_text("body")
            if "diabaikan" in preview_txt.lower():
                print("  [!] PERINGATAN: Ada kotak 'Diabaikan' pada preview! Cek jendela browser.")

            # Cari tombol Kirim submission / Kirim update
            submit_btn = page.locator("button").filter(
                has_text=re.compile(r"Kirim (submission|update)", re.I)
            ).last

            if dry_run:
                print("  [DRY-RUN] Preview siap, tombol tidak diklik karena --dry-run.")
                continue

            # Tunggu tombol benar-benar aktif (jeda 5 menit server / preview belum selesai)
            for sec in range(0, 420, 5):
                try:
                    if submit_btn.is_visible() and not submit_btn.is_disabled():
                        break
                except Exception:
                    pass
                try:
                    body_now = page.inner_text("body").lower()
                    if "belum bisa jalan" in body_now or "coba cek lagi" in body_now:
                        again = page.locator("button").filter(has_text=re.compile(r"Coba cek lagi", re.I)).last
                        if again.is_visible():
                            again.click()
                            print("  [~] Pengecekan claims gagal di server; menekan 'Coba cek lagi'.")
                except Exception:
                    pass
                if sec % 30 == 0 and sec:
                    print(f"  [⏳] Tombol kirim belum aktif, menunggu {sec}s...")
                time.sleep(5)
            sent_ok = False
            for send_try in range(1, 6):
                post_status = []

                def _on_response(resp, _bucket=post_status):
                    try:
                        if resp.request.method.upper() != "POST":
                            return
                        url = resp.url.lower()
                        if "submit" in url or "hackat" in url or "submission" in url:
                            _bucket.append(resp.status)
                    except Exception:
                        pass

                page.on("response", _on_response)
                try:
                    submit_btn.wait_for(state="visible", timeout=15000)
                    if submit_btn.is_disabled():
                        print("  [!] Tombol kirim masih nonaktif, menunggu 3 detik...")
                        time.sleep(3)
                    submit_btn.click()
                    print(f"  [>] Mengirim submission (percobaan {send_try}/5)...")
                    # Tunggu respons POST atau penanda sukses eksplisit (maks 60 detik)
                    for _ in range(30):
                        time.sleep(2)
                        now_txt = page.inner_text("body").lower()
                        if any(200 <= s < 400 for s in post_status):
                            sent_ok = True
                            break
                        if re.search(r"submission\s*(id|#)|berhasil|sukses|terkirim|telah masuk|skor sementara|update ke-", now_txt):
                            sent_ok = True
                            break
                        if "bad gateway" in now_txt or "502" in now_txt or "504" in now_txt or "gagal" in now_txt:
                            print("  [!] Terjadi error/gateway saat kirim, coba ulang...")
                            break
                    if sent_ok:
                        break
                except Exception as e:
                    print(f"  [!] Error saat klik kirim: {str(e)[:100]}")
                    time.sleep(5)
                finally:
                    try:
                        page.remove_listener("response", _on_response)
                    except Exception:
                        pass

            if sent_ok:
                print(f"  [OK] Submission {dom} berhasil dikonfirmasi server.")
                record_submission(submitted, dom)
                save_submitted(submitted)
                if idx < len(queue):
                    print("  [⏳] Menunggu jeda 5 menit 10 detik sebelum domain berikutnya...")
                    time.sleep(310)
            else:
                print(f"  [!] Belum terkonfirmasi masuk untuk {dom}. Cek jendela browser atau jalankan ulang.")
                try:
                    page.screenshot(path=str(Path("submissions") / dom / "submit_failed.png"), full_page=False)
                    Path("submissions", dom, "submit_failed.txt").write_text(page.inner_text("body")[:4000], encoding="utf-8")
                    print("  [i] Bukti layar disimpan: submissions/<domain>/submit_failed.png")
                except Exception:
                    pass

        if not is_cdp:
            ctx.close()
    print("\n[+] Antrean submit selesai!")
