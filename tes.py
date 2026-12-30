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
ENV = os.environ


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
    """Buka satu kartu streamer, hasilkan daftar rekamannya."""
    if (kartu.get_attribute("data-sr-latest-recording") or "0") == "0":
        return []
    isi = kartu.locator(".recordings-streamer-content")
    if not isi.is_visible():
        kartu.locator(".recordings-streamer-name-text").click(timeout=15000)
    daftar = isi.locator(".recordings-recording-card[data-recording-id]")
    daftar.first.wait_for(state="attached", timeout=30000)
    page.wait_for_timeout(2000)
    return daftar.evaluate_all("""es => es.map(e => ({
        id: e.dataset.recordingId,
        premium: e.classList.contains('recordings-stats-card'),
        teks: e.textContent.replace(/\\s+/g, ' ')
    }))""")


def rincian(teks):
    tanggal = re.search(r"\d\d/\d\d/\d{4} \d\d:\d\d(:\d\d)? ?[AP]M", teks)
    durasi = re.search(r"(?<![\d:])\d{1,2}:\d\d:\d\d(?![\d:]| ?[AP]M)", teks)
    hapus = re.search(r"\d+p in (\d+[dhm] ?)+", teks)
    bagian = [tanggal and tanggal.group(), durasi and durasi.group(),
              hapus and "dihapus: " + hapus.group().strip()]
    return " · ".join(b for b in bagian if b)


def cek_akun(browser, a, catatan, baru):
    """Hasilkan (jumlah streamer terbaca, jumlah streamer gagal, jumlah streamer pertama kali)."""
    jalur = f"/accounts/{quote(a['id'], safe='')}/session"
    cookies = [c for c in api(jalur)["cookies"]
               if milik_situs(c.get("domain", ""))
               and (c.get("session") or not c.get("expirationDate") or c["expirationDate"] > time.time())]
    if not cookies:
        raise RuntimeError("cookies kedaluwarsa")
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
        nama.wait_for(state="attached", timeout=30000)
        if nama.text_content().strip().lower() != a["account_name"].strip().lower():
            raise RuntimeError("nama akun tidak cocok")
        page.get_by_text(re.compile("streamers monitored", re.I)).first.wait_for(timeout=60000)
        page.wait_for_timeout(5000)

        baik = gagal = awal = 0
        for kartu in page.locator("#recordings .recordings-streamer-card").all():
            try:
                target = kartu.get_attribute("data-sr-target") or "?"
                rekaman = baca_rekaman(page, kartu)
            except Exception:
                gagal += 1
                continue
            baik += 1
            k = f"{a['id']}|{target.lower()}"
            lama = catatan.get(k)
            if lama is None:
                awal += 1
            else:
                baru += [(a["account_name"], target, rincian(r["teks"]))
                         for r in rekaman if not r["premium"] and r["id"] not in lama]
            catatan[k] = list(dict.fromkeys([r["id"] for r in rekaman] + (lama or [])))[:300]

        api(jalur, "PUT", {"cookies": ambil(cdp)})
        return baik, gagal, awal
    finally:
        context.close()


def jalankan():
    catatan = baca_catatan()
    akun = sorted((a for a in api("/accounts")["accounts"]
                   if a["site"].lower().removeprefix("www.") == DOMAIN and a.get("status") != "expired"),
                  key=lambda a: a["account_name"].lower())
    batas = int(ENV.get("BATAS_AKUN") or 0)
    if batas:
        akun = akun[:batas]
    print("Akun dicek:", len(akun))

    baru, akun_gagal = [], []
    baik = gagal = awal = 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for i, a in enumerate(akun, 1):
            try:
                x, y, z = cek_akun(browser, a, catatan, baru)
                baik, gagal, awal = baik + x, gagal + y, awal + z
                print(f"Akun {i}: {x} streamer terbaca, {y} gagal")
            except Exception as e:
                akun_gagal.append(a["account_name"])
                print(f"Akun {i}: GAGAL ({type(e).__name__})")
        browser.close()

    baris = [f"🔔 {len(baru)} rekaman baru" if baru else "Tidak ada rekaman baru."]
    terakhir = None
    for nama, target, info in baru:
        if (nama, target) != terakhir:
            baris += ["", f"{nama} · {target}"]
            terakhir = (nama, target)
        baris.append(f"- {info or 'rekaman baru'}")
    baris += ["", f"Dicek: {len(akun)} akun, {baik} streamer"]
    if awal:
        baris.append(f"Catatan awal dibuat untuk {awal} streamer (belum dinotifikasi)")
    if gagal:
        baris.append(f"⚠️ {gagal} streamer gagal dibaca")
    if akun_gagal:
        baris.append("⚠️ Akun gagal: " + ", ".join(akun_gagal))

    telegram("\n".join(baris))  # catatan baru disimpan hanya kalau pesan terkirim
    tulis_catatan(catatan)
    print(f"Selesai: {len(baru)} baru, {awal} catatan awal, {len(akun_gagal)} akun gagal")


if __name__ == "__main__":
    try:
        jalankan()
    except Exception as e:  # pesan asli tidak dicetak karena log repo public
        sys.exit(f"GAGAL ({type(e).__name__})")
