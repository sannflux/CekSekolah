"""Cek prestasi sekolah (SIMT Puspresnas) dan kuota SNBP 2027.

Lokal : pip install -r requirements.txt && playwright install chromium
        streamlit run cek_sekolah.py
Cloud : upload cek_sekolah.py, requirements.txt, dan packages.txt ke GitHub.
"""
from __future__ import annotations

import re
import shutil
import time

import streamlit as st
from playwright.sync_api import Error as BrowserError
from playwright.sync_api import sync_playwright

SIMT_URL = "https://simt.kemendikdasmen.go.id/detail-prestasi-sekolah?npsn={npsn}"
KUOTA_URL = "https://snpmb.id/snbp/kuota-sekolah"
PERSEN = {"A": 40, "B": 30, "C / lainnya": 20}  # ketentuan SNBP 2027
BONUS_ERAPOR = 5
MAKS_SEKOLAH = 20
TUNGGU_MS = 30_000


def angka(teks: str) -> int:
    digit = re.sub(r"\D", "", teks)
    return int(digit) if digit else 0


def hitung_kuota(jurusan: dict[str, int], persen: int) -> dict[str, int]:
    """Bulatkan ke atas per jurusan (pakai bilangan bulat, bukan desimal)."""
    return {nama: (jumlah * persen + 99) // 100 for nama, jumlah in jurusan.items()}


def buka_browser(p):
    return p.chromium.launch(executable_path=shutil.which("chromium"))


def cek_prestasi(page, npsn: str) -> dict:
    """Ambil tabel prestasi per tahun dari halaman sekolah di SIMT."""
    page.goto(SIMT_URL.format(npsn=npsn), timeout=TUNGGU_MS)
    tabel = page.locator("table").filter(has_text="Total").first
    baris = tabel.locator("tbody tr").first
    baris.wait_for(timeout=TUNGGU_MS)

    judul = [t.strip() for t in tabel.locator("thead th").all_inner_texts()]
    isi = [t.strip() for t in baris.locator("td").all_inner_texts()]
    if len(isi) != len(judul) or "Total" not in judul:
        raise ValueError("Tampilan tabel SIMT berbeda dari yang diharapkan.")

    data = dict(zip(judul, isi))
    return {
        "NPSN": npsn,
        "Sekolah": isi[1],
        "Total prestasi": angka(data["Total"]),
        **{k: angka(v) for k, v in data.items() if re.fullmatch(r"20\d\d", k)},
    }


def cek_kuota_resmi(page, npsn: str) -> str:
    """Isi NPSN di halaman kuota SNPMB, klik Cari, kembalikan teks hasilnya."""
    page.goto(KUOTA_URL, timeout=TUNGGU_MS)
    batas = time.time() + TUNGGU_MS / 1000
    while time.time() < batas:
        for frame in page.frames:  # formnya bisa berada di dalam iframe
            tombol = frame.get_by_role("button", name=re.compile("cari", re.I))
            kotak = frame.get_by_role("textbox").or_(frame.get_by_role("spinbutton"))
            if tombol.count() and kotak.count():
                npsn_box = frame.get_by_placeholder(re.compile("npsn", re.I))
                (npsn_box if npsn_box.count() else kotak).first.fill(npsn)
                tombol.first.click()
                page.wait_for_timeout(4000)
                return frame.locator("body").inner_text()
        page.wait_for_timeout(500)
    raise ValueError("Kotak NPSN atau tombol Cari tidak ditemukan.")


def tampilan_cek() -> None:
    teks = st.text_input("NPSN (pisahkan dengan koma untuk membandingkan)", placeholder="20203872")
    if not st.button("Cek", type="primary"):
        return
    daftar = list(dict.fromkeys(re.findall(r"\b[A-Z0-9]{8}\b", teks.upper())))[:MAKS_SEKOLAH]
    if not daftar:
        st.warning("Masukkan NPSN yang 8 karakter.")
        return

    hasil, gagal = [], []
    with st.spinner("Membuka situs resmi..."), sync_playwright() as p:
        try:
            browser = buka_browser(p)
        except BrowserError:
            st.error(
                "Browser tidak ditemukan. Di Streamlit Cloud pastikan packages.txt ikut "
                "diupload; di komputer jalankan: playwright install chromium"
            )
            return
        page = browser.new_page()
        for urutan, npsn in enumerate(daftar):
            if urutan:
                time.sleep(2)  # jangan membebani server
            try:
                hasil.append(cek_prestasi(page, npsn))
            except (BrowserError, ValueError) as exc:
                gagal.append((npsn, str(exc).splitlines()[0]))

        kuota = galat_kuota = ""
        if len(daftar) == 1:
            try:
                kuota = cek_kuota_resmi(page, daftar[0])
            except (BrowserError, ValueError) as exc:
                galat_kuota = str(exc).splitlines()[0]
        browser.close()

    if hasil:
        hasil.sort(key=lambda h: h["Total prestasi"], reverse=True)
        if len(daftar) == 1:
            st.subheader(hasil[0]["Sekolah"])
            st.metric("Total prestasi (SIMT)", hasil[0]["Total prestasi"])
        else:
            st.caption("Peringkat hanya di antara sekolah yang kamu masukkan.")
            for nomor, h in enumerate(hasil, start=1):
                h["Peringkat"] = nomor
        st.dataframe(hasil, hide_index=True)
    for npsn, pesan in gagal:
        st.error(f"Prestasi {npsn} gagal diambil: {pesan}")
        st.link_button("Buka di SIMT", SIMT_URL.format(npsn=npsn))

    if len(daftar) == 1:
        st.subheader("Kuota SNBP resmi")
        if kuota:
            st.text(kuota)
        else:
            st.error(f"Tidak bisa diambil otomatis: {galat_kuota}")
        st.link_button("Buka halaman kuota SNPMB", KUOTA_URL)


def tampilan_hitung() -> None:
    akreditasi = st.radio("Akreditasi", list(PERSEN), horizontal=True)
    erapor = st.checkbox("Tambahan e-Rapor lengkap (+5%)")
    teks = st.text_area("Jurusan dan jumlah siswa, satu per baris", placeholder="Pemasaran = 102")
    jurusan = {
        m[1].strip(): int(m[2])
        for m in re.finditer(r"^(.+?)\s*[=:]\s*(\d+)\s*$", teks, re.MULTILINE)
    }
    if not jurusan:
        return
    persen = PERSEN[akreditasi] + (BONUS_ERAPOR if erapor else 0)
    kuota = hitung_kuota(jurusan, persen)
    st.metric(f"Siswa eligible ({persen}%)", f"{sum(kuota.values())} dari {sum(jurusan.values())}")
    st.dataframe(
        [{"Jurusan": n, "Siswa": jurusan[n], "Eligible": kuota[n]} for n in jurusan],
        hide_index=True,
    )
    st.caption("Perkiraan. Angka resmi tetap yang ada di snpmb.id.")


def main() -> None:
    st.set_page_config(page_title="Cek Sekolah", page_icon="🏫")
    st.title("Cek Sekolah")
    mode = st.radio("Menu", ["Cek data sekolah", "Hitung kuota"], horizontal=True)
    if mode == "Cek data sekolah":
        tampilan_cek()
    else:
        tampilan_hitung()


if __name__ == "__main__":
    main()
