"""Cek rekaman baru di semua akun StreamRecorder, kirim ke Telegram.
Repo public: log hanya berisi angka, tanpa nama akun atau streamer."""
import base64
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from urllib.parse import quote

from cryptography.fernet import Fernet
from playwright.sync_api import sync_playwright

DOMAIN = "streamrecorder.io"
CATATAN = "catatan.bin"
PERINGATAN = "⏰ Jangan jalankan multi.bat jam 02.45-05.00 WIB."
ENV = os.environ


class PerluLogin(Exception):
    pass


def http(url, method="GET", body=None, headers=None):
    req = urllib.request.Request(
        url, method=method, data=None if body is None else json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0 cek-rekaman",
                 **(headers or {})})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


def api(path, method="GET", body=None):
    return http(ENV["PANEL_URL"].rstrip("/") + path, method, body,
                {"Authorization": f"Bearer {ENV['PANEL_PASSWORD']}"})


def telegram(teks):
    url = f"https://api.telegram.org/bot{ENV['TELEGRAM_TOKEN']}/sendMessage"
    potongan = ""
    for baris in teks.split("\n") + [None]:
        if baris is None or len(potongan) + len(baris) > 3800:
            if potongan.strip():
                http(url, "POST", {"chat_id": ENV["TELEGRAM_CHAT_ID"], "text": potongan})
                time.sleep(1)
            potongan = ""
        if baris is not None:
            potongan += baris + "\n"


def kunci():
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(ENV["KUNCI_CATATAN"].encode()).digest()))


def baca_catatan():
    if not os.path.exists(CATATAN):
        return {}
    with open(CATATAN, "rb") as f:
        return json.loads(kunci().decrypt(f.read()))


def tulis_catatan(data):
    with open(CATATAN, "wb") as f:
        f.write(kunci().encrypt(json.dumps(data).encode()))


def milik_situs(domain):
    d = domain.lstrip(".").lower()
    return d == DOMAIN or d.endswith("." + DOMAIN)


def pasang(cdp, cookies):
    for c in cookies:
        path = c.get("path") or "/"
        d = {"name": c["name"], "value": c["value"], "path": path,
             "url": f"{'https' if c.get('secure') else 'http'}://{c['domain'].lstrip('.')}{path}",
             "secure": bool(c.get("secure")), "httpOnly": bool(c.get("httpOnly"))}
        if not c.get("hostOnly"):
            d["domain"] = c["domain"]
        sama = {"no_restriction": "None", "lax": "Lax", "strict": "Strict"}.get(c.get("sameSite"))
        if sama:
            d["sameSite"] = sama
        if not c.get("session") and c.get("expirationDate"):
            d["expires"] = c["expirationDate"]
        if isinstance(c.get("partitionKey"), dict) and c["partitionKey"].get("topLevelSite"):
            d["partitionKey"] = c["partitionKey"]
        cdp.send("Network.setCookie", d)


def ambil(cdp):
    hasil = []
    for c in cdp.send("Network.getAllCookies")["cookies"]:
        if not milik_situs(c["domain"]):
            continue
        d = {k: c[k] for k in ("name", "value", "domain", "path", "secure", "httpOnly", "session")}
        d["hostOnly"] = not c["domain"].startswith(".")
        d["sameSite"] = {"None": "no_restriction", "Lax": "lax",
                         "Strict": "strict"}.get(c.get("sameSite"), "unspecified")
        if not c["session"]:
            d["expirationDate"] = c["expires"]
        if c.get("partitionKey"):
            k = c["partitionKey"]
            d["partitionKey"] = k if isinstance(k, dict) else {"topLevelSite": k}
        hasil.append(d)
    return hasil


def baca_rekaman(page, kartu):
    """Buka satu kartu streamer. Hasilkan daftar rekaman, atau None kalau ID tidak terbaca."""
    total = re.search(r"Recordings:\s*([\d.,]+)\s*total", kartu.text_content() or "")
    if total and int(re.sub(r"\D", "", total.group(1)) or 0) == 0:
        return []
    isi = kartu.locator(".recordings-streamer-content")
    if not isi.is_visible():
        kartu.locator(".recordings-streamer-name-text").click(timeout=15000)
    daftar = kartu.locator(".recordings-recording-card[data-recording-id]")
    try:
        daftar.first.wait_for(state="attached", timeout=30000)
    except Exception:
        return None
    page.wait_for_timeout(2000)
    return daftar.evaluate_all("""es => es.map(e => ({
        id: e.dataset.recordingId,
        premium: e.classList.contains('recordings-stats-card')
    }))""")


def cek_akun(browser, a, catatan, baru):
    """Cek satu akun. baru = {akun: {streamer: jumlah}}."""
    jalur = f"/accounts/{quote(a['id'], safe='')}/session"
    cookies = [c for c in api(jalur)["cookies"]
               if milik_situs(c.get("domain", ""))
               and (c.get("session") or not c.get("expirationDate") or c["expirationDate"] > time.time())]
    if not cookies:
        raise PerluLogin()
    versi = browser.version.split(".")[0]
    context = browser.new_context(
        timezone_id="Asia/Jakarta", locale="en-US", viewport={"width": 1366, "height": 900},
        user_agent=("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    f"(KHTML, like Gecko) Chrome/{versi}.0.0.0 Safari/537.36"))
    try:
        page = context.new_page()
        cdp = context.new_cdp_session(page)
        pasang(cdp, cookies)
        page.goto(f"https://{DOMAIN}/userrecordings", wait_until="domcontentloaded", timeout=90000)
        nama = page.locator("#dropdownUser1 .user-menu-name").first
        try:
            nama.wait_for(state="attached", timeout=30000)
        except Exception:
            # dialihkan ke halaman lain atau muncul kolom password = sesi ditolak
            if "userrecordings" not in page.url or page.locator("input[type=password]").count():
                raise PerluLogin()
            raise
        if nama.text_content().strip().lower() != a["account_name"].strip().lower():
            raise PerluLogin()
        page.get_by_text(re.compile("streamers monitored", re.I)).first.wait_for(timeout=60000)
        page.wait_for_timeout(5000)

        h = {"streamer": 0, "gagal": 0, "kosong": 0, "awal": 0, "id": 0}
        for kartu in page.locator("#recordings .recordings-streamer-card").all():
            try:
                target = kartu.get_attribute("data-sr-target") or "?"
                rekaman = baca_rekaman(page, kartu)
            except Exception:
                h["gagal"] += 1
                continue
            if rekaman is None:  # catatan tidak diubah
                h["kosong"] += 1
                continue
            h["streamer"] += 1
            h["id"] += len(rekaman)
            k = f"{a['id']}|{target.lower()}"
            lama = catatan.get(k)
            if lama is None:
                h["awal"] += 1
            else:
                n = sum(1 for r in rekaman if not r["premium"] and r["id"] not in lama)
                if n:
                    milik = baru.setdefault(a["account_name"], {})
                    milik[target] = milik.get(target, 0) + n
            catatan[k] = list(dict.fromkeys([r["id"] for r in rekaman] + (lama or [])))[:300]

        api(jalur, "PUT", {"cookies": ambil(cdp)})
        return h
    finally:
        context.close()


def susun_pesan(baru, total, dicek, perlu_login, gagal_akun):
    baris = [f"🔔 Konten baru di {len(baru)} akun" if baru else "Tidak ada rekaman baru."]
    for nama, daftar in baru.items():
        baris += ["", nama] + [f"- {t}: {n} rekaman" for t, n in daftar.items()]
    baris += ["", f"Dicek: {dicek} akun, {total['streamer']} streamer",
              f"ID terbaca: {total['id']}"]
    if total["awal"]:
        baris.append(f"Catatan awal dibuat untuk {total['awal']} streamer (belum dinotifikasi)")
    if total["kosong"]:
        baris.append(f"⚠️ {total['kosong']} streamer punya rekaman tapi ID tidak terbaca")
    if total["gagal"]:
        baris.append(f"⚠️ {total['gagal']} streamer gagal dibaca")
    if perlu_login:
        baris.append("⚠️ Perlu login ulang: " + ", ".join(perlu_login))
    if gagal_akun:
        baris.append("⚠️ Gagal dicek (coba lagi besok): " + ", ".join(gagal_akun))
    return "\n".join(baris + ["", PERINGATAN])


def jalankan():
    catatan = baca_catatan()
    semua = sorted((a for a in api("/accounts")["accounts"]
                    if a["site"].lower().removeprefix("www.") == DOMAIN),
                   key=lambda a: a["account_name"].lower())
    perlu_login = [a["account_name"] for a in semua if a.get("status") == "expired"]
    akun = [a for a in semua if a.get("status") != "expired"]
    batas = int(ENV.get("BATAS_AKUN") or 0)
    if batas:
        akun = akun[:batas]
    print("Akun dicek:", len(akun))

    baru = {}
    total = {"streamer": 0, "gagal": 0, "kosong": 0, "awal": 0, "id": 0}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        antrean = list(enumerate(akun, 1))
        for putaran in (1, 2):
            ulang = []
            for i, a in antrean:
                try:
                    h = cek_akun(browser, a, catatan, baru)
                    for k in total:
                        total[k] += h[k]
                    print(f"Akun {i}: {h['streamer']} streamer, {h['id']} ID, "
                          f"{h['kosong']} tanpa ID, {h['gagal']} gagal")
                except PerluLogin:
                    perlu_login.append(a["account_name"])
                    print(f"Akun {i}: perlu login ulang")
                except Exception as e:
                    ulang.append((i, a))
                    print(f"Akun {i}: GAGAL ({type(e).__name__}), percobaan {putaran}")
            antrean = ulang
        browser.close()

    gagal_akun = [a["account_name"] for _, a in antrean]
    # catatan baru disimpan hanya kalau pesan terkirim
    telegram(susun_pesan(baru, total, len(akun), perlu_login, gagal_akun))
    tulis_catatan(catatan)
    print(f"Selesai: {len(baru)} akun ada konten baru, {total['id']} ID, "
          f"{len(perlu_login)} perlu login, {len(gagal_akun)} gagal")


if __name__ == "__main__":
    try:
        jalankan()
    except Exception as e:  # pesan asli tidak dicetak karena log repo public
        sys.exit(f"GAGAL ({type(e).__name__})")
