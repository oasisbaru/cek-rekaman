"""Tes: bisakah server GitHub login ke StreamRecorder? Log tanpa nama akun/streamer."""
import json
import os
import re
import time
import urllib.request
from urllib.parse import quote

from playwright.sync_api import sync_playwright

API = os.environ["PANEL_URL"].rstrip("/")
SANDI = os.environ["PANEL_PASSWORD"]
DOMAIN = "streamrecorder.io"
langkah = "mulai"


def api(path, method="GET", body=None):
    req = urllib.request.Request(
        API + path, method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {SANDI}", "Content-Type": "application/json",
                 "User-Agent": "Mozilla/5.0 cek-rekaman"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read() or b"{}")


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


def tes():
    global langkah
    langkah = "ambil daftar akun dari panel"
    akun = sorted((a for a in api("/accounts")["accounts"]
                   if a["site"].lower().removeprefix("www.") == DOMAIN and a.get("status") != "expired"),
                  key=lambda a: a["account_name"].lower())
    print("Akun aktif:", len(akun))

    langkah = "ambil sesi"
    jalur = f"/accounts/{quote(akun[0]['id'], safe='')}/session"
    cookies = [c for c in api(jalur)["cookies"]
               if milik_situs(c.get("domain", ""))
               and (c.get("session") or not c.get("expirationDate") or c["expirationDate"] > time.time())]
    print("Cookies berlaku:", len(cookies))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        versi = browser.version.split(".")[0]
        context = browser.new_context(user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            f"(KHTML, like Gecko) Chrome/{versi}.0.0.0 Safari/537.36"))
        page = context.new_page()
        minta = []  # permintaan data yang dibuat halaman
        page.on("request", lambda r: minta.append((r.method, r.url))
                if r.resource_type in ("xhr", "fetch") and DOMAIN in r.url else None)
        cdp = context.new_cdp_session(page)

        langkah = "pasang cookies"
        pasang(cdp, cookies)

        langkah = "buka halaman Recordings"
        jawab = page.goto(f"https://{DOMAIN}/userrecordings",
                          wait_until="domcontentloaded", timeout=90000)
        print("Kode HTTP:", jawab.status if jawab else "?")
        if re.search("just a moment|attention required", page.title(), re.I):
            print("Halaman verifikasi bot muncul.")

        langkah = "cek login"
        page.locator("#dropdownUser1 .user-menu-name").first.wait_for(state="attached", timeout=30000)
        print("LOGIN BERHASIL")

        langkah = "simpan sesi terbaru"
        api(jalur, "PUT", {"cookies": ambil(cdp)})

        langkah = "baca kartu streamer"
        page.get_by_text(re.compile("streamers monitored", re.I)).first.wait_for(timeout=60000)
        page.wait_for_timeout(8000)
        kartu = page.locator("#recordings .recordings-streamer-card")
        teks = [k.text_content() or "" for k in kartu.all()]
        total = [m.group(1) for t in teks if (m := re.search(r"(\d+)\s*total", t, re.I))]
        print("Kartu streamer:", len(teks))
        print("Kartu dengan jumlah rekaman:", len(total), "| jumlah:", sum(map(int, total)))
        print("ID rekaman terbaca:", sum(len(re.findall(r"\d{8,}\s*\(\d+\)", t)) for t in teks))

        langkah = "buka kartu pertama"
        nama = {(k.get_attribute("data-sr-target") or "").lstrip("@").lower() for k in kartu.all()} - {""}

        def samarkan(x):
            for n in nama:
                x = re.sub(re.escape(n), "X", x, flags=re.I)
            return re.sub(r"\d+", "N", x)

        pertama = kartu.first
        pertama.evaluate("e => e.scrollIntoView()")
        page.wait_for_timeout(5000)
        pola = re.compile(r"\d{8,}\s*\(\d+\)")

        def susunan(judul):
            # hanya nama tag, kelas, dan nama atribut, tanpa isi
            baris = pertama.evaluate("""k => [k, ...k.querySelectorAll('*')].map(e => {
                const buka = e.getAttribute('data-bs-toggle');
                return e.tagName.toLowerCase() + '.' + [...e.classList].join('.')
                    + ' [' + [...e.attributes].map(a => a.name).filter(n => n !== 'class').join(' ') + ']'
                    + (buka ? ' toggle=' + buka : '');
            })""")
            unik = list(dict.fromkeys(baris))
            print(f"--- {judul}: {len(baris)} elemen ---")
            for b in unik[:120]:
                print(samarkan(b))

        susunan("sebelum dibuka")
        tombol = pertama.locator('[data-bs-toggle="collapse"]').filter(visible=True)
        print("Tombol buka terlihat:", tombol.count())
        if tombol.count() and not pola.search(pertama.text_content() or ""):
            try:
                tombol.last.click(timeout=10000)
                page.wait_for_timeout(8000)
                susunan("sesudah dibuka")
            except Exception as e:
                print("Gagal klik:", type(e).__name__)
        print("ID setelah dicoba:", len(pola.findall(pertama.text_content() or "")))
        for metode, url in dict.fromkeys(minta):
            jalur, _, query = url.split(DOMAIN, 1)[1].partition("?")
            kunci = " ".join(q.split("=")[0] for q in query.split("&") if q)
            print("Data:", metode, samarkan(jalur), samarkan(kunci))
        browser.close()


try:
    tes()
    print("Tes selesai.")
except Exception as e:  # pesan asli tidak dicetak karena log repo public
    raise SystemExit(f"GAGAL di langkah '{langkah}' ({type(e).__name__})")
