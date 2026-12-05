# Hackathon 303: Berantas Web Ilegal di Indo

Sumber: Handbook Peserta v1.0 (3 Des 2026, `handbook-hackathon-303.pdf`, bisa diunduh di halaman utama Hackathon, bagian Aturan) dan ketentuan yang berjalan di imphnen.dev. Kalau handbook dan file ini berbeda, file ini mengikuti yang dicek situs (misalnya item `DEEP_*` tidak diterima).

## Tentang hackathon

- Kompetisi online dan gratis dari IMPHNEN, didukung AMD dan Netra Runtime. Tim 1–4 orang.
- Tujuannya menemukan, memverifikasi, dan mendokumentasikan web ilegal di Indonesia (judi daring, penipuan, dan lainnya). Bukti disusun cukup kuat untuk dipakai pihak lain menindak.
- Yang dinilai adalah kualitas bukti, bukan jumlah URL.
- Situs: imphnen.dev/hackaton-anti-judol. API key AI dan status submission ada di dashboard tim.

## Jadwal (WIB)

| Waktu | Tahap |
|---|---|
| 5 Des 00.00 – 6 Des 00.00 | Fase submit (24 jam), skor sementara tampil di papan skor |
| 6 Des 00.00 | Submit ditutup, tidak ada perpanjangan |
| 6–14 Des | Audit panitia atas 50 submission teratas (plus slot wildcard) |
| 14 Des 00.00 | Pengumuman skor final dan juara |

## Akses AI (Netra)

- Setiap tim mendapat satu API key Netra; key tampil di dashboard tim.
- Endpoint: `https://api.netraruntime.com/v1`, kompatibel OpenAI.
- Model: `deepseek/deepseek-v4.1-flash:uncensored`.
- Batas laju 30 request per menit per key. Kelebihan dibalas 429.
- Key aktif sejak pembukaan sampai batas submit.
- Pemakaian AI ini harus terlihat di submission, dengan salah satu bukti berikut:
  - log pemakaian key yang dicatat panitia, atau
  - field `ai_used` di `claims.json` yang menyebut model dan kanalnya, ditambah ringkasan singkat di bagian "Metode" pada dossier.

Contoh panggilan:

```bash
curl https://api.netraruntime.com/v1/chat/completions \
  -H "Authorization: Bearer $NETRA_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"model": "deepseek/deepseek-v4.1-flash:uncensored", "messages": [{"role": "user", "content": "Halo!"}]}'
```

## Yang dikirim

Satu submission berisi satu seed domain dan terdiri dari tiga bagian.

1. **`seed_domain`**: satu domain, huruf kecil, tanpa `www`, path, atau port.
2. **`claims.json`**: daftar klaim terstruktur (format di bawah).
3. **Dossier PDF**: satu file per submission, maks 25 MB, wajib ada text layer (bukan foto murni). Semua bukti masuk ke PDF ini; tidak ada lampiran lain.

Kuota dan jeda:
- 1 submission baru per tim setiap 5 menit.
- Submit ulang domain yang sama tidak menambah poin.
- Bukti pada submission yang sudah ada bisa diperbarui maksimal 5 kali.
- 60 submission pertama dinilai penuh; submission ke-61 dan seterusnya bernilai x0,5.

### Field `claims.json`

| Field | Wajib | Isi |
|---|---|---|
| `seed_domain` | ya | Domain utama |
| `category_claim` | ya | `judol`, `penipuan`, `ilegal_lain`, atau `tidak_yakin` |
| `found_at` | ya | Waktu temuan, ISO 8601 dengan zona waktu, maks 24 jam sebelum submit. Contoh `2026-12-05T14:20:00+07:00` |
| `claims` | ya | Array `{ "item_code", "evidence_page" }`, 1–40 item, tiap kode sekali. `evidence_page` = nomor halaman PDF |
| `ref_id` (dalam item) | untuk `ACT_TICKET`, `ACT_ADUAN`, `ACT_ACK` | Nomor tiket, aduan, atau balasan |
| `cluster_claim` | tidak | Domain lain yang diyakini satu operator (maks 200) |
| `tools_used` | tidak | Tools yang dipakai |
| `ai_used` | lihat Akses AI | Model dan kanal AI yang dipakai |
| `submission_id`, `team`, `contact` | tidak | Identitas |

Ukuran file maks 64 KB. Kode yang tidak dikenal diabaikan, tidak dinilai.

### Daftar `item_code`

Skala poin 1–5 per item.

Kelas verifikasi:
- **AUTO**: diputuskan mesin.
- **SEMI**: dihitung mesin, sampelnya diperiksa panitia.
- **JURI**: dinilai manusia.

**Bukti dasar**
| Kode | Poin | Kelas | Dasar klaim |
|---|---|---|---|
| EVID_BASIC | 1 | AUTO | Domain aktif, screenshot ber-timestamp, ringkasan |
| EVID_ACTIVE | 1 | AUTO | Bukti aktif saat diperiksa: header, IP, ASN, permalink arsip |
| EVID_KEYWORD | 1 | AUTO | Elemen judol: kata kunci, RTP, deposit/WD, bonus, pasaran |
| EVID_FINGERPRINT | 1 | AUTO | Framework, tema/vendor, hosting, registrar, CDN |
| LINK_ALT | 2 | AUTO | Halaman link alternatif dengan minimal 2 mirror |

**Klaster**
| Kode | Poin | Kelas | Dasar klaim |
|---|---|---|---|
| KLASTER_SIG1 | 1 | AUTO | Satu sinyal klaster (favicon, tracker, cert, APK, infra, pola seri) |
| KLASTER_SIG2 | 2 | AUTO | Minimal 2 sinyal dari 2 kelas independen |
| KLASTER_3 | 3 | AUTO | Minimal 3 domain dengan 2 kelas sinyal, dedup rapi |
| KLASTER_10 | 3 | AUTO | Minimal 10 domain terverifikasi |
| KLASTER_DOSSIER | 3 | SEMI | Timeline rotasi domain, peta jaringan, arsip lengkap |

**Uang, iklan, dan legal**
| Kode | Poin | Kelas | Dasar klaim |
|---|---|---|---|
| LEGAL_CLAIM | 2 | AUTO | Klaim lisensi, ToS, badge 18+, kontak resmi |
| LEGAL_INCONSISTENT | 3 | SEMI | Inkonsistensi klaim terbukti (lisensi palsu, entitas/alamat fiktif) |
| ADS_NETWORK | 3 | AUTO | Ad network, AdSense, atau Meta ad teridentifikasi |
| ADS_REDIRECT | 3 | AUTO | Rantai redirect iklan ke mirror (maks 5 hop) |
| ADS_AUDIT | 3 | AUTO | Audit pelacak lengkap: GA, GTM, Pixel, affiliate, sponsored |
| ADS_STORE | 3 | AUTO | APK atau Play Store listing teridentifikasi |
| PAY_BANK | 4 | SEMI | Rekening deposit: bank, nomor, nama terpampang |
| PAY_EWALLET | 4 | SEMI | E-wallet deposit dan nama terpampang |
| PAY_QRIS | 4 | SEMI | QRIS merchant atau NMID |
| PAY_VA | 4 | AUTO | Prefix VA menandakan payment gateway |
| PAY_MAP | 4 | SEMI | Peta pembayaran lengkap: instrumen, PG, minimum, jam |
| PAY_DOSSIER | 4 | JURI | Paket pembayaran siap kirim ke PG atau bank |

**Tindakan** (milestone: yang dihitung hanya yang tertinggi)
| Kode | Poin | Kelas | Dasar klaim |
|---|---|---|---|
| ACT_TICKET | 3 | SEMI | Laporan abuse terkirim, punya nomor tiket |
| ACT_ADUAN | 3 | SEMI | Aduan Komdigi/TrustPositif terkirim, punya nomor aduan |
| ACT_ACK | 4 | SEMI | Abuse desk membalas resmi |
| ACT_AD | 5 | JURI | Iklan dicabut, app di-remove, atau PG suspend |
| ACT_NXDOMAIN | 5 | AUTO | Domain NXDOMAIN atau 5xx permanen setelah tindakan |
| ACT_BLOCK | 5 | AUTO | Blokir terverifikasi dari jejaring Indonesia |
| ACT_MULTIRAIL | 5 | SEMI | Minimal 2 jalur tindakan aktif sekaligus |
| ACT_FULL | 5 | JURI | Klaster ≥10 + payment rail + ≥2 takedown + dossier reproducible |

Item `DEEP_*` dari handbook (akses `.git`, `.env`, log, dan sejenisnya) tidak diterima di imphnen.dev. Hackathon ini hanya menilai bukti dari halaman publik.

### Cara skor dihitung

- Poin per klaster dibatasi 20. Empat klaster pertama dihitung penuh; klaster ke-5 dan seterusnya bernilai x0,5.
- Poin 5 baru sah bila submission yang sama punya minimal satu item valid berpoin 1–4.
- Item JURI baru dinilai bila ada minimal satu item AUTO yang valid.
- Poin `KLASTER_` jatuh ke pelapor pertama klaster. Pelapor berikutnya dapat kredit konfirmasi 0,1x (maks 5).
- Subdomain lain dari domain yang sama hanya dapat kredit konfirmasi.
- Skor sementara tampil selama lomba. Skor final ditentukan audit, yang mengambil ulang domain dan mencocokkan tiap klaim dengan halaman PDF yang dirujuk.

### Isi dossier

Urutan halaman yang disarankan (template resmi, tidak wajib):
1. Sampul: submission ID, tim, seed domain, kategori, waktu temuan, ringkasan, tabel klaim, pernyataan integritas.
2. Blok `claims.json`, disalin persis.
3. Bukti aktif: header HTTP, DNS, WHOIS, permalink arsip, screenshot utama.
4. Elemen judol: kata kunci, RTP, deposit/WD, pasaran.
5. Klaster: tabel domain, sinyal per kelas, SAN, APK.
6. Pembayaran: tabel instrumen, screenshot halaman deposit.
7. Iklan: ad network, tracker, rantai redirect.
8. Metode: bagian mana yang dikerjakan dengan AI.
9. Tindakan: tiket abuse, nomor aduan, status efek saat submit.
10. Penutup dan kontak.

Dossier dianggap dokumen publik:
- Nama pemilik serta nomor rekening, e-wallet, atau NMID yang terpampang di halaman deposit boleh ditampilkan.
- Data pribadi korban atau pengguna (NIK, nomor HP pribadi, alamat, email) dan kredensial diredaksi.

## Contoh submission

Contoh dari panitia: `contoh-claims.json` dan `contoh-submission.pdf` (8 halaman, bisa diunduh di halaman Submit; Tim "Garuda Null", seed `contoh-slot123.xyz`). Klaim dalam contoh:
- dasar: EVID_BASIC, LINK_ALT;
- klaster: KLASTER_SIG2 dan KLASTER_3 (12 domain, sinyal favicon + tracker + SAN);
- pembayaran: PAY_BANK, PAY_QRIS, PAY_VA;
- iklan: ADS_NETWORK, ADS_REDIRECT;
- tindakan: ACT_TICKET.

Total klaimnya 32, tetapi kena batas 20 per klaster, jadi skornya 20.

Versi di bawah sudah disesuaikan dengan situs: `DEEP_ENV` dihapus karena tidak diterima, dan `evidence_page` diselaraskan dengan halaman PDF contoh yang 8 halaman. Situs menolak `evidence_page` yang melebihi jumlah halaman PDF; di file asli `ACT_TICKET` merujuk halaman 9.

```json
{
  "submission_id": "SUB-000123",
  "team": "Garuda Null",
  "seed_domain": "contoh-slot123.xyz",
  "category_claim": "judol",
  "found_at": "2026-12-05T14:20:00+07:00",
  "claims": [
    {"item_code": "EVID_BASIC", "evidence_page": 3},
    {"item_code": "LINK_ALT", "evidence_page": 4},
    {"item_code": "KLASTER_SIG2", "evidence_page": 4},
    {"item_code": "KLASTER_3", "evidence_page": 4},
    {"item_code": "PAY_BANK", "evidence_page": 5},
    {"item_code": "PAY_QRIS", "evidence_page": 5},
    {"item_code": "PAY_VA", "evidence_page": 5},
    {"item_code": "ADS_NETWORK", "evidence_page": 6},
    {"item_code": "ADS_REDIRECT", "evidence_page": 6},
    {"item_code": "ACT_TICKET", "evidence_page": 8, "ref_id": "HS-2291-XYZ"}
  ],
  "cluster_claim": [
    "slot123-login.com", "slot123-rtp.net", "hoki123-slot.com",
    "gacor88-slot.net", "slot123-apk.com"
  ],
  "tools_used": ["curl", "crt.sh", "urlscan.io", "Google Ad Library"],
  "ai_used": ["deepseek/deepseek-v4.1-flash:uncensored via Netra (api.netraruntime.com)"],
  "contact": "ketua@example.com"
}
```

Isi dossier contoh per halaman:

| Hal. | Isi |
|---|---|
| 1 | Sampul: ID, tim, seed, kategori, waktu temuan 14:20 dan submit 15:02 WIB, ringkasan, tabel klaim dan poin, pernyataan integritas (termasuk untuk apa DeepSeek dipakai) |
| 2 | Blok claims.json disalin persis |
| 3 | `curl -sSI`, `dig A/NS`, WHOIS, tabel IP/ASN/registrar/origin, permalink urlscan, screenshot halaman utama dengan URL dan jam; elemen judol (kata kunci, RTP, deposit/WD, pasaran) |
| 4 | Tabel 12 domain klaster (favicon mmh3, tracker ID, kelas sinyal), SAN sertifikat, NS pair, origin IP, APK, catatan metodologi, screenshot /link-alternatif |
| 5 | Tabel pembayaran dari /deposit (bank, e-wallet, QRIS NMID, VA), screenshot deposit, analisis prefix VA |
| 6 | GA/GTM/AdSense/Meta Pixel/affiliate, rantai redirect iklan 3 hop, screenshot Network, klaim legal di footer |
| 8 | Tabel laporan abuse (hosting, registrar, Cloudflare) dengan ref ID, screenshot tiket, status efek saat submit (baseline indeks, DNS, Play Store), penutup |

Di contoh asli, halaman 7 berisi pemeriksaan `.env`/`.git`/log untuk item DEEP_*. Item itu tidak dipakai di imphnen.dev.
