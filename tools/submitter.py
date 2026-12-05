"""
Playwright Auto-Submitter untuk Hackathon 303 (imphnen.dev/hackaton-anti-judol/submit).
- Menggunakan profil Chrome persisten (.imphnen-profile/) agar cukup login 1x secara manual.
- Otomatis retry saat halaman lambat / 502 / 503 / 504 Bad Gateway.
- Menghormati jeda resmi 5 menit antar submit (membaca hitung mundur MM:SS di halaman).
- Tidak melewati CAPTCHA atau rate limit; jika perlu login/verifikasi, berhenti dan tunggu user.
"""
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


def open_browser_context(p, browser: str = "brave", profile_dir: str = "Default", cdp_url: str = "", headless: bool = False):
    """Buka Brave (default profile yang sudah login), Chrome, atau attach via CDP."""
    if cdp_url:
        print(f"[*] Menyambung ke browser aktif via CDP: {cdp_url}")
        b = p.chromium.connect_over_cdp(cdp_url)
        ctx = b.contexts[0] if b.contexts else b.new_context()
        return ctx, True  # is_cdp=True (jangan close browser user)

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

    # Fallback: Chrome dengan profil lokal .imphnen-profile/
    PROFILE_DIR.mkdir(exist_ok=True)
    ctx = p.chromium.launch_persistent_context(
        str(PROFILE_DIR.resolve()),
        channel="chrome",
        headless=headless,
        viewport={"width": 1366, "height": 860},
    )
    return ctx, False


def load_submitted() -> set:
    if SUBMITTED_FILE.exists():
        try:
            return set(json.loads(SUBMITTED_FILE.read_text(encoding="utf-8")))
        except Exception:
            pass
    return set()


def save_submitted(s: set):
    SUBMITTED_FILE.write_text(json.dumps(sorted(s), indent=2), encoding="utf-8")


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


def submit_queue(domains: list, force: bool = False, headless: bool = False, dry_run: bool = False, browser: str = "brave", profile_dir: str = "Default", cdp_url: str = ""):
    """Upload claims.json + dossier PDF satu per satu dengan auto-retry gateway & jeda 5 menit."""
    submitted = load_submitted()
    queue = []
    for d in domains:
        if not force and d in submitted:
            print(f"  [skip] {d} sudah tercatat di submitted_domains.json (pakai --force untuk kirim update).")
            continue
        sub_dir = Path("submissions") / d
        c_path = sub_dir / "claims.json"
        p_path = sub_dir / f"dossier-{d}.pdf"
        if not c_path.exists() or not p_path.exists():
            print(f"  [skip] File tidak lengkap untuk {d}")
            continue
        queue.append((d, c_path.resolve(), p_path.resolve()))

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

            # Klik kirim dengan retry jika terkena gateway error saat POST
            sent_ok = False
            for send_try in range(1, 6):
                try:
                    submit_btn.wait_for(state="visible", timeout=15000)
                    if submit_btn.is_disabled():
                        print("  [!] Tombol kirim masih nonaktif, menunggu 3 detik...")
                        time.sleep(3)
                    submit_btn.click()
                    print(f"  [>] Mengirim submission (percobaan {send_try}/5)...")
                    # Tunggu hasil masuk atau kotak jeda muncul (maks 60 detik karena server kadang lambat)
                    for _ in range(30):
                        time.sleep(2)
                        now_txt = page.inner_text("body").lower()
                        if (
                            "submission" in now_txt and "masuk" in now_txt
                        ) or "dikirim dalam" in now_txt or "skor sementara" in now_txt and "update ke-" not in now_txt:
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

            if sent_ok:
                print(f"  [OK] Submission {dom} BERHASIL MASUK!")
                submitted.add(dom)
                save_submitted(submitted)
                if idx < len(queue):
                    print("  [⏳] Menunggu jeda 5 menit 10 detik sebelum domain berikutnya...")
                    time.sleep(310)
            else:
                print(f"  [!] Belum terkonfirmasi masuk untuk {dom}. Cek jendela browser atau jalankan ulang.")

        if not is_cdp:
            ctx.close()
    print("\n[+] Antrean submit selesai!")
