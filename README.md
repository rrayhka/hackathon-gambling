# Hackathon 303 — OSINT & Dossier Automation CLI

Tool CLI mandiri untuk **Hackathon 303 (IMPHNEN)** yang mengotomatiskan seluruh alur investigasi situs judi online ilegal di Indonesia **dalam 1 perintah**:
1. **Cari & Filter Otomatis** situs judol aktif terbaru lewat `urlscan.io` (bisa pakai kata kunci custom agar jadi *pelapor pertama*).
2. **Kumpulkan Bukti OSINT Halaman Publik** (HTTP headers, redirect chain, DNS `1.1.1.1`/`8.8.8.8`, RDAP/WHOIS, TLS SAN & `crt.sh`, favicon MurmurHash3 `mmh3`, klaster operator tanpa false positive Cloudflare/sekolah, tracker/GA/GTM/AdSense/Pixel, link APK, klaim legalitas, dan screenshot ber-timestamp WIB).
3. **Analisis Forensik dengan Netra DeepSeek API** (`deepseek/deepseek-v4.1-flash:uncensored`) sehingga log pemakaian API key tim tercatat di panitia dan hasil analisis masuk ke dossier.
4. **Generate Paket Siap Upload**: `claims.json`, Dossier PDF 9 halaman ber-*text layer* (bukan gambar scan), dan draf laporan abuse resmi untuk Komdigi / Registrar / Cloudflare.
5. **Verifikasi Otomatis Checklist Playbook** sebelum upload (memastikan `ai_used` menyebut `deepseek`, `evidence_page` tepat, text layer lengkap, dan **0 kebocoran API key**).

---

## 1. Prasyarat

- **Python 3.10 atau lebih baru** (cek dengan `python --version`)
- **Git** (untuk clone repo)
- **Google Chrome** (opsional, untuk screenshot live; jika tidak terpasang, skrip otomatis menggunakan screenshot arsip `urlscan.io`)
- **API Key Netra** dari dashboard tim di `https://imphnen.dev/hackaton-anti-judol/tim`

---

## 2. Setup Awal (Cukup Sekali, ~1 Menit)

### Langkah 1 — Clone repository
```powershell
git clone https://github.com/rrayhka/heketon-judol.git
cd heketon-judol
```

### Langkah 2 — Install library Python
```powershell
pip install -r requirements.txt
```

### Langkah 3 — Buat file `.env`
Salin template `.env.example` menjadi `.env`:
```powershell
copy .env.example .env
```
(Di Linux/macOS gunakan `cp .env.example .env`.)

Buka file `.env` lalu isi sesuai data tim kamu:
```env
NETRA_API_KEY=isi_api_key_netra_dari_dashboard_tim
TEAM_NAME=KDM VS Zeus
TEAM_CONTACT=khyar075@gmail.com
```
> **PENTING:** Jangan pernah membagikan file `.env` ke chat grup, screenshot, atau repo publik. File `.env` sudah otomatis diabaikan oleh `.gitignore`.

---

## 3. Cara Pakai: Sekali Jalan Langsung Dapat (`hunt`)

Cukup jalankan **1 perintah** di terminal (Windows pakai `.\judol`, Linux/macOS pakai `python judol_cli.py`):

### Mode Default (cari 5 situs baru dalam 3 hari terakhir -> langsung jadi PDF & JSON)
```powershell
.\judol hunt --count 5
```

### Mode Kata Kunci Custom (paling ampuh biar jadi Pelapor Pertama!)
```powershell
.\judol hunt --count 5 -q "mahjong ways" "deposit dana" "slot88" "bandar togel" --days 2
```

**Apa yang otomatis terjadi saat `.\judol hunt` dijalankan?**
1. Mencari domain judol aktif di `urlscan.io` sesuai kata kunci & rentang `--days`.
2. Melakukan *probe* live HTTP untuk menyaring situs yang benar-benar aktif (`HTTP 200`), berbahasa Indonesia, dan punya banyak sinyal bukti (kata kunci judol, tracker, APK, klaim legal).
3. Mengambil top `N` domain **yang belum pernah diproses** di folder `submissions/`.
4. Menjalankan OSINT lengkap + memanggil **Netra DeepSeek API** + mengambil screenshot ber-timestamp WIB.
5. Membangun `claims.json`, `dossier-<domain>.pdf` (9 halaman dengan text layer), dan `abuse_report_draft.md`.
6. Menjalankan `verify` otomatis dan menampilkan tabel skor serta status `PASS=True`.

### Mode List Sendiri (`from-file`) — Punya daftar domain sendiri?
Kalau kamu sudah punya file teks berisi daftar domain (misalnya `links-website-haram.txt`, 1 domain per baris), jalankan 1 perintah ini:
```powershell
# Cek paralel 300 kandidat judol -> saring yang BENAR-BENAR LIVE HTTP 200 (bukan parked/blokir) -> langsung buat 5 dossier
.\judol from-file links-website-haram.txt --count 5 --max-check 300

# Atau hanya cek dulu mana saja yang masih LIVE 200 (tanpa bikin PDF dulu):
.\judol from-file links-website-haram.txt --probe-only --max-check 500
```
Hasil situs yang masih LIVE 200 tersimpan otomatis di `live_from_file.json`.

---

## 4. Perintah CLI Lainnya (Lengkap)

| Perintah | Fungsi | Contoh |
|---|---|---|
| `hunt` | **Sekali jalan** (discover + probe + OSINT + AI + PDF + verify) | `.\judol hunt --count 5 -q "slot88" "toto 4d" --days 2` |
| `from-file` | **Dari file list sendiri**: saring LIVE 200 judol paralel -> buat dossier | `.\judol from-file links-website-haram.txt --count 5 --max-check 300` |
| `discover` | Hanya cari & probe kandidat baru (simpan ke `top_live_candidates.json`) | `.\judol discover -q "deposit qris" "rtp live" --days 3` |
| `auto` | Proses `N` kandidat terbaik dari `top_live_candidates.json` yang belum disubmit | `.\judol auto --count 3` |
| `run` | Proses 1 atau beberapa domain spesifik yang kamu temukan sendiri | `.\judol run situs1.com situs2.xyz` |
| `set-team` | Sinkronkan ulang `TEAM_NAME` & `TEAM_CONTACT` dari `.env` ke semua dossier | `.\judol set-team` |
| `revalidate` | **Ambil ulang OSINT + sinyal klaster per domain, lalu rebuild** (menyegarkan `found_at` dan memperkuat bukti klaster) | `.\judol revalidate` atau `.\judol revalidate domain.com` |
| `report` | Buka `aduankonten.id` + auto-copy teks laporan ke clipboard -> simpan `ref_id` ke PDF (+3 poin) | `.\judol report power138login.com` |
| `add-ticket` | Tambahkan nomor tiket resmi (`ref_id`) ke `claims.json` & Halaman 9 PDF (+3 poin) | `.\judol add-ticket power138login.com --type ACT_ADUAN --ref-id "KOMDIGI-12345"` |
| `login` | Buka Chrome (Playwright) untuk login 1x ke `imphnen.dev` (sesi tersimpan lokal) | `.\judol login` |
| `submit` | **Auto-submit** ke `imphnen.dev` (auto-retry 502/504 gateway + tunggu jeda 5 menit) | `.\judol submit` |
| `reset-seen` | Hapus cache domain yang pernah dicek (`seen_domains.json`) | `.\judol reset-seen` |
| `verify` | Audit ulang seluruh checklist playbook & hitung estimasi skor | `.\judol verify` |

---

## 5. Cara Upload Otomatis (Playwright Auto-Submit) & Manual

Karena halaman Submit terkadang lambat atau terkena `502/504 Bad Gateway`, kamu bisa pakai fitur auto-submit berbasis Playwright (tetap patuh jeda resmi 5 menit):

### Langkah A — Login sekali saja (simpan sesi di `.imphnen-profile/`)
```powershell
.\judol login
```
Browser Chrome akan terbuka ke `https://imphnen.dev/hackaton-anti-judol/submit`. Login seperti biasa ke akun IMPHNEN kamu, lalu kembali ke terminal dan tekan **ENTER**.

### Langkah B — Jalankan Auto-Submit Antrean
```powershell
# Submit semua dossier di submissions/ urut dari poin tertinggi (otomatis retry 502/504 & tunggu jeda 5 menit):
.\judol submit

# Atau cek preview dulu tanpa klik kirim (dry-run):
.\judol submit --dry-run

# Atau kirim update untuk domain tertentu:
.\judol submit power138login.com --force
```

### Alternatif Manual
Jika ingin upload manual: buka folder `submissions/<seed_domain>/`, unggah `claims.json` dan `dossier-<seed_domain>.pdf` ke `https://imphnen.dev/hackaton-anti-judol/submit` urut dari poin tertinggi (jeda 5 menit antar submit).

### Tips Tambah +3 Poin (Menuju Cap 20/Klaster)
1. Buka `submissions/<domain>/abuse_report_draft.md`.
2. Kirim laporan resmi ke **Komdigi (`https://aduankonten.id/`)** atau abuse desk registrar/Cloudflare yang tertera di draf tersebut.
3. Setelah mendapat nomor aduan/tiket resmi (`ref_id`), jalankan:
   ```powershell
   .\judol add-ticket <domain> --type ACT_ADUAN --ref-id "<NOMOR_ADUAN>"
   ```
4. Setelah jeda 5 menit selesai, kirim ulang `claims.json` + PDF untuk domain yang sama sebagai **Update** (maks 5 update per seed).

---

## 6. Strategi Skor Maksimal

> **Aturan klaim sekarang ditegakkan ketat.** Generator hanya mengeluarkan item yang memenuhi definisi `CONTEXT.md`:
> `ADS_AUDIT` butuh ≥3 komponen pelacak (GA/GTM/Pixel/Affiliate/Sponsored), `ADS_REDIRECT` butuh hop keluar domain
> atau parameter iklan, `ADS_NETWORK` butuh AdSense/ad-network nyata, `LEGAL_INCONSISTENT` butuh pernyataan lisensi
> eksplisit, dan `KLASTER_SIG2`/`KLASTER_3` butuh ≥2 kelas sinyal yang benar-benar cocok di **domain klaster**
> (favicon mmh3, ID pelacak, NS pair, IP origin, APK, pola seri). `PAY_*` hanya diklaim bila halaman deposit publik
> benar-benar memampang bank/e-wallet/QRIS NMID/VA (NIK, email, nomor HP non-rekening diredaksi otomatis). Jalankan `.\judol verify` — ia kini juga memeriksa
> umur `found_at` ≤24 jam, tidak ada pesan error Netra di PDF, dan jumlah/kode klaim.

- **Kejar Pelapor Pertama:** Gunakan `--days 1` atau `--days 2` dan variasi kata kunci unik (`"slot777"`, `"pg soft"`, `"toto macau"`, `"gates of olympus"`, `"deposit pulsa"`, `"sbobet"`, `"slot gacor hari ini"`) agar menemukan klaster baru yang belum dilaporkan tim lain (poin 100%, bukan kredit konfirmasi 10%).
- **Beda Operator/Klaster:** Jangan submit subdomain dari domain yang sudah disubmit (misal `a.situs.com` lalu `b.situs.com`) karena dihitung 0.
- **Jangan Overclaim:** Skrip ini hanya mengklaim `item_code` yang benar-benar ada bukti teksnya di halaman PDF terkait untuk menghindari penalti `-2 poin` saat audit panitia.

---

## 7. Troubleshooting

| Masalah | Penyebab & Solusi |
|---|---|
| `.\judol` tidak dikenali di PowerShell | Pastikan kamu berada di folder repo, atau jalankan `python judol_cli.py ...` |
| Login Google ditolak: "This browser or app may not be secure" | Sudah diperbaiki: Chrome dijalankan normal lalu Playwright attach via CDP (`--remote-debugging-port`), bukan lewat flag otomasi. Ulangi `.\judol login --browser chrome`, login di jendela Chrome yang muncul, lalu ENTER. |
| `NETRA_API_KEY tidak ditemukan` | Cek file `.env`, pastikan format `NETRA_API_KEY=sk-...` tanpa spasi berlebih |
| `HTTP 429` dari Netra API | Batas laju Netra adalah 30 request/menit; tunggu 1 menit lalu jalankan ulang |
| `Semua kandidat sudah diproses` | Jalankan `.\judol hunt -q "kata kunci baru" --days 3` untuk cari domain baru |
| `pip install` gagal | Pastikan memakai Python 3.10+ dan jalankan `python -m pip install --only-binary=:all: -r requirements.txt` |
