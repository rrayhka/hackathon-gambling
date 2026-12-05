# Hackathon 303 — OSINT & Dossier CLI

Pipeline CLI mandiri untuk menemukan, memverifikasi, dan mendokumentasikan situs judi online ilegal di Indonesia (100% OSINT halaman publik + analisis **Netra DeepSeek API**) menjadi paket siap unggah (`claims.json`, Dossier PDF ber-*text layer*, dan draf laporan abuse resmi) untuk **Hackathon 303 (IMPHNEN)**.

## Prasyarat
- **Python 3.10+**
- **Google Chrome** (opsional, untuk screenshot halaman langsung; jika tidak tersedia otomatis fallback ke screenshot arsip `urlscan.io`)
- **API Key Netra** dari dashboard tim di `imphnen.dev/hackaton-anti-judol/tim`

## Setup Cepat (1 Menit)

### 1. Install dependensi Python
```powershell
pip install -r requirements.txt
```

### 2. Konfigurasi `.env`
Salin `.env.example` menjadi `.env`, lalu isi `NETRA_API_KEY`, `TEAM_NAME`, dan `TEAM_CONTACT`:
```powershell
copy .env.example .env
```
Isi `.env`:
```env
NETRA_API_KEY=isi_api_key_netra_dari_dashboard_tim
TEAM_NAME=KDM VS Zeus
TEAM_CONTACT=email_kamu@gmail.com
```
> **Catatan keamanan:** Jangan pernah membagikan file `.env` atau menempelkan API key ke repo publik/screenshot. File `.env` sudah masuk di `.gitignore`.

## Cara Pakai CLI

Di Windows bisa langsung pakai `.\judol` (atau `python judol_cli.py` di Windows/Linux/macOS). Semua perintah otomatis membaca `TEAM_NAME` dan `TEAM_CONTACT` dari `.env`.

### 1. Cari kandidat situs judol aktif baru
```powershell
.\judol discover
```
Mencari domain aktif terbaru lewat `urlscan.io` lalu otomatis melakukan *probe* dan menyimpan kandidat terbaik ke `top_live_candidates.json`.

### 2. Generate paket submission otomatis (N klaster baru)
```powershell
.\judol auto --count 5
```
Otomatis mengambil 5 kandidat terbaik yang belum pernah diproses, mengumpulkan bukti OSINT publik (DNS, RDAP/WHOIS, header HTTP, TLS/crt.sh, favicon `mmh3`, klaster `urlscan.io`, screenshot), memanggil **Netra DeepSeek API**, membuat `claims.json` + Dossier PDF 9 halaman + draf laporan abuse, lalu menjalankan verifikasi checklist.

### 3. Generate untuk domain tertentu
```powershell
.\judol run contoh1.com contoh2.xyz
```

### 4. Sinkronkan nama tim & email dari `.env` ke semua dossier
Jika kamu baru saja mengganti `TEAM_NAME` atau `TEAM_CONTACT` di `.env`:
```powershell
.\judol set-team
```
(Atau override manual: `.\judol set-team --team "Nama Lain" --contact "lain@gmail.com"`.)

### 5. Verifikasi checklist playbook & estimasi skor
```powershell
.\judol verify
```
Memastikan semua file di `submissions/` lolos checklist:
- `seed_domain` valid (huruf kecil, tanpa `www`/path/port)
- `ai_used` menyebut `deepseek`
- Semua 9 halaman PDF memiliki *selectable text layer*
- Semua `evidence_page` menunjuk halaman fisik PDF yang tepat
- Ukuran file sesuai batas (`claims.json` < 64 KB, PDF < 25 MB)
- 0 kebocoran `NETRA_API_KEY` di JSON maupun PDF

### 6. Tambah `ref_id` laporan resmi (+3 poin)
Setelah mengirim laporan ke Komdigi (`aduankonten.id`) atau abuse desk registrar/Cloudflare menggunakan draf di `submissions/<domain>/abuse_report_draft.md`, tambahkan nomor tiketnya:
```powershell
.\judol add-ticket power138login.com --type ACT_ADUAN --ref-id "KOMDIGI-12345"
```

## Struktur Output
Setiap domain yang selesai diproses tersimpan di `submissions/<seed_domain>/`:
- `claims.json` — file klaim siap unggah
- `dossier-<seed_domain>.pdf` — dossier PDF 9 halaman dengan *text layer*
- `abuse_report_draft.md` — draf laporan resmi untuk Komdigi / Registrar / Hosting / Cloudflare

Unggah `claims.json` dan `dossier-<seed_domain>.pdf` di `imphnen.dev/hackaton-anti-judol/submit` (jeda 5 menit antar submit).
