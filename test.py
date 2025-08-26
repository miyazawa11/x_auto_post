# fanza_doujin_headless_auto.py
# 目的:
# - FANZA 同人（site=FANZA, service=doujin, floor=digital_doujin）を API で取得（ランキング上位N件）
# - 画面を表示せず（ヘッドレス）に各作品ページを開き、
#   タイトル一致 → 0件なら CID(d_123456) 一致で <img> を収集しダウンロード
#
# 事前:
#   conda activate xbot
#   pip install requests pandas beautifulsoup4 selenium webdriver-manager python-dotenv
#
# .env 例（スクリプトと同じフォルダ）:
#   DMM_API_ID=あなたのAPI_ID
#   DMM_AFFILIATE_ID=your-affiliate-990

import os
import re
import time
import unicodedata
from typing import List, Optional
from urllib.parse import urljoin, urlparse

import pandas as pd
import requests
from bs4 import BeautifulSoup
from dotenv import load_dotenv

from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait
from webdriver_manager.chrome import ChromeDriverManager

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")
ITEMLIST_BASE = "https://api.dmm.com/affiliate/v3/ItemList"

# ========= 設定 =========
HITS = 20                 # 取得件数（ランキング上位N件）
USE_RANK = True           # True=ランキング / False=新着
KEYWORD: Optional[str] = None   # 例: "おねしょた"。絞らないなら None
HEADLESS = True           # ← ヘッドレス（画面は表示しない）
SCROLL_STEPS = 6
SCROLL_WAIT = 0.7
REQUEST_TIMEOUT = 20
RECREATE_DRIVER_PER_ITEM = False   # Trueにすると作品ごとにドライバを作り直し安定性UP

# CID は「/d_123456/」だけでなく「d_123456jp-003.jpg」のような形にも出る
CID_RE = re.compile(r"(d_\d{3,})")

# ========= ユーティリティ =========
def safe_filename(name: str) -> str:
    return "".join(c for c in name if c.isalnum() or c in (" ", "_", "-")).strip()[:120]

def ensure_dir(path: str):
    os.makedirs(path, exist_ok=True)

def dedup(seq: List[str]) -> List[str]:
    out, seen = [], set()
    for x in seq:
        if x not in seen:
            seen.add(x); out.append(x)
    return out

def is_image_url(u: str) -> bool:
    return bool(re.search(r"\.(jpg|jpeg|png|gif)(\?.*)?$", u, re.I))

def normalize_title(s: str) -> str:
    """軽めの正規化：NFKC・空白統一・一部記号除去"""
    if not s:
        return ""
    t = unicodedata.normalize("NFKC", s)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"[「」『』（）()\[\]【】]", "", t)
    return t

# ========= API =========
def call_fanza_top_items(hits: int, use_rank: bool, keyword: Optional[str]) -> List[dict]:
    load_dotenv()
    api_id = os.getenv("DMM_API_ID")
    affiliate_id = os.getenv("DMM_AFFILIATE_ID")
    if not api_id or not affiliate_id:
        raise RuntimeError(".env の DMM_API_ID / DMM_AFFILIATE_ID を設定してください。")

    params = {
        "api_id": api_id,
        "affiliate_id": affiliate_id,
        "site": "FANZA",
        "service": "doujin",
        "floor": "digital_doujin",
        "hits": hits,
        "sort": "rank" if use_rank else "date",
        "output": "json",
    }
    if keyword:
        params["keyword"] = keyword

    r = requests.get(ITEMLIST_BASE, params=params, timeout=REQUEST_TIMEOUT, headers={"User-Agent": UA})
    print("Request:", r.url.replace(api_id, "****").replace(affiliate_id, "****"))
    r.raise_for_status()
    js = r.json()
    items = js.get("result", {}).get("items", [])
    if not items:
        raise RuntimeError("APIでアイテムが見つかりませんでした。")
    return items

# ========= Selenium（ヘッドレス安定化） =========
def build_driver(headless: bool = HEADLESS) -> webdriver.Chrome:
    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--lang=ja-JP")
    opts.add_argument(f"--user-agent={UA}")
    service = Service(ChromeDriverManager().install())
    driver = webdriver.Chrome(service=service, options=opts)
    driver.set_page_load_timeout(30)
    driver.set_script_timeout(30)
    driver.set_window_size(1280, 900)
    return driver

def safe_click(driver, locator, tries=2):
    by, sel = locator
    for k in range(tries):
        try:
            el = WebDriverWait(driver, 6).until(EC.element_to_be_clickable((by, sel)))
            el.click()
            time.sleep(0.5)
            return True
        except Exception:
            time.sleep(0.5)
    return False

def try_click_age_yes(driver: webdriver.Chrome):
    """年齢確認の「はい」/同意/ENTER をクリック（出るときだけ）"""
    candidates = [
        (By.LINK_TEXT, "はい"),
        (By.PARTIAL_LINK_TEXT, "はい"),
        (By.XPATH, "//a[contains(.,'はい') or contains(.,'同意') or contains(.,'ENTER')]"),
        (By.XPATH, "//button[contains(.,'はい') or contains(.,'同意') or contains(.,'ENTER')]"),
    ]
    for loc in candidates:
        if safe_click(driver, loc, tries=2):
            return

def switch_to_last_window(driver):
    """新しいタブ/ウィンドウが開いていたら最後のハンドルに切り替え"""
    handles = driver.window_handles
    if len(handles) > 1:
        driver.switch_to.window(handles[-1])

def wait_dom_ready(driver, timeout=15):
    WebDriverWait(driver, timeout).until(
        lambda d: d.execute_script("return document.readyState") == "complete"
    )

def scroll_page(driver: webdriver.Chrome, steps=SCROLL_STEPS, wait=SCROLL_WAIT):
    for _ in range(steps):
        driver.execute_script("window.scrollBy(0, document.body.scrollHeight/6);")
        time.sleep(wait)

def click_sample_like_tabs(driver: webdriver.Chrome):
    """‘サンプル’や‘画像’タブ/ボタンがあれば押す（あればでOK）"""
    candidates = [
        (By.XPATH, "//a[contains(.,'サンプル')]"),
        (By.XPATH, "//button[contains(.,'サンプル')]"),
        (By.XPATH, "//a[contains(.,'画像')]"),
        (By.XPATH, "//button[contains(.,'画像')]"),
    ]
    for loc in candidates:
        if safe_click(driver, loc, tries=2):
            return True
    return False

# ========= タイトル一致 & CIDフォールバック =========
def matches_title(img_tag, title_text: str) -> bool:
    """
    タイトル一致判定を双方向に緩和:
    - API title in img attrs  または  img attrs in API title（3文字以上）
    """
    tnorm = normalize_title(title_text)
    if not tnorm:
        return False
    cand_attrs = ["alt", "title", "aria-label", "data-alt", "data-title", "data-caption"]
    texts = []
    for a in cand_attrs:
        v = img_tag.get(a)
        if v:
            texts.append(normalize_title(v))
    parent = img_tag.parent
    for a in ["title", "aria-label"]:
        v = getattr(parent, "get", lambda _k: None)(a)
        if v:
            texts.append(normalize_title(v))
    for txt in texts:
        if not txt:
            continue
        if (tnorm in txt) or (txt in tnorm and len(txt) >= 3):
            return True
    return False

def collect_imgs_for_title(driver: webdriver.Chrome, landing_url: str, title_text: str) -> List[str]:
    """
    1) アフィリエイトURLを“そのまま”ブラウザで開く（requestsで事前解決しない）
    2) 年齢確認 → 新しいタブに切替 → DOM ready → スクロール
    3) タイトル一致で img を収集（0件なら‘サンプル/画像’タブ押下で再スキャン）
    4) それでも0件なら CID(d_123456) を含む画像URLでフォールバック
    """
    driver.get(landing_url)            # 先に最終URLへ requests で解決しない
    time.sleep(1.0)

    try_click_age_yes(driver)
    switch_to_last_window(driver)
    wait_dom_ready(driver, 15)
    scroll_page(driver)

    def scan_images_from_dom() -> List[str]:
        soup = BeautifulSoup(driver.page_source, "html.parser")
        try:
            final = driver.current_url
        except Exception:
            final = landing_url

        hits: List[str] = []
        for img in soup.find_all("img"):
            src = img.get("src") or img.get("data-src") or img.get("data-original") or img.get("data-lazy")
            if not src:
                continue
            src_abs = urljoin(final, src)
            if not is_image_url(src_abs):
                continue
            if matches_title(img, title_text):
                hits.append(src_abs)
        return dedup(hits)

    # --- A: タイトル一致
    hits = scan_images_from_dom()
    if hits:
        return hits

    # --- B: タブ押下 → 再スキャン
    if click_sample_like_tabs(driver):
        time.sleep(0.6)
        scroll_page(driver, steps=max(6, SCROLL_STEPS), wait=SCROLL_WAIT)
        hits = scan_images_from_dom()
        if hits:
            return hits

    # --- C: CID一致フォールバック
    try:
        final_now = driver.current_url
    except Exception:
        final_now = landing_url
    soup = BeautifulSoup(driver.page_source, "html.parser")
    m = CID_RE.search(final_now)
    cid_key = m.group(1) if m else None
    if cid_key:
        cid_hits: List[str] = []
        for img in soup.find_all("img"):
            src = img.get("src") or img.get("data-src") or img.get("data-original") or img.get("data-lazy")
            if not src:
                continue
            src_abs = urljoin(final_now, src)
            if is_image_url(src_abs) and cid_key in src_abs:
                cid_hits.append(src_abs)
        cid_hits = dedup(cid_hits)
        if cid_hits:
            print(f"[fallback] CID一致で {len(cid_hits)} 件（{cid_key}）")
            return cid_hits

    return []

# ========= ダウンロード =========
def download_image(url: str, outdir: str):
    ensure_dir(outdir)
    try:
        r = requests.get(url, headers={"User-Agent": UA, "Referer": "https://www.dmm.co.jp/"},
                         timeout=30)
        if r.status_code == 200:
            fname = os.path.basename(urlparse(url).path) or f"img_{int(time.time()*1000)}.jpg"
            with open(os.path.join(outdir, fname), "wb") as f:
                f.write(r.content)
            print("  ✔", fname)
        else:
            print("  ✖ DL失敗:", url, r.status_code)
    except Exception as e:
        print("  ✖ 例外:", url, e)

# ========= メイン =========
def process_item(item: dict, out_root: str):
    title = item.get("title", "item")
    folder = os.path.join(out_root, safe_filename(title))
    ensure_dir(folder)

    detail_url = item.get("affiliateURL") or item.get("URL")
    print(f"\n{title}")
    print("URL:", detail_url)

    # ドライバの扱い
    if RECREATE_DRIVER_PER_ITEM:
        driver = build_driver(HEADLESS)
        try:
            imgs = collect_imgs_for_title(driver, detail_url, title)
            if not imgs:
                print("該当imgなし（タイトル一致/CID一致）")
            else:
                print(f"ダウンロード（{len(imgs)}件）:")
                for u in imgs:
                    download_image(u, folder)
                    time.sleep(0.2)
        finally:
            driver.quit()
    else:
        # 共有ドライバを使う（呼び出し側で渡す）
        raise RuntimeError("process_itemを共有ドライバで呼ぶ場合は process_items_shared を使用してください。")

def process_items_shared(items: List[dict], out_root: str):
    driver = build_driver(HEADLESS)
    try:
        for idx, item in enumerate(items, start=1):
            title = item.get("title", f"item_{idx}")
            folder = os.path.join(out_root, safe_filename(title))
            ensure_dir(folder)

            detail_url = item.get("affiliateURL") or item.get("URL")
            print(f"\n[{idx}/{len(items)}] {title}")
            print("URL:", detail_url)

            imgs = collect_imgs_for_title(driver, detail_url, title)
            if not imgs:
                print("該当imgなし（タイトル一致/CID一致）")
            else:
                print(f"ダウンロード（{len(imgs)}件）:")
                for u in imgs:
                    download_image(u, folder)
                    time.sleep(0.2)

            # 連続処理の安定化（軽いセッションリセット）
            driver.delete_all_cookies()
            driver.get("about:blank")
            time.sleep(0.5)
    finally:
        driver.quit()

def main():
    load_dotenv()
    out_root = f"検索結果_{('RANK' if USE_RANK else 'DATE')}_{(KEYWORD or 'ALL')}_TOP{HITS}"
    ensure_dir(out_root)

    print("API 取得中...")
    items = call_fanza_top_items(HITS, USE_RANK, KEYWORD)
    pd.json_normalize(items).to_csv(os.path.join(out_root, "まとめ.csv"), index=False, encoding="utf-8-sig")

    if RECREATE_DRIVER_PER_ITEM:
        for item in items:
            process_item(item, out_root)
    else:
        process_items_shared(items, out_root)

    print("\n完了:", out_root)

if __name__ == "__main__":
    main()
