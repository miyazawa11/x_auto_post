# dmm_thread_with_sample_print.py
# 目的:
#  - DMM/FANZA API からアイテムを取得（ebook or 同人）
#  - 先頭ツイート：一言コメント + 表紙画像 + 「続きは↓」 + タイトル + リンク
#  - リプライ：サンプル画像を4枚ずつ連結
#  - 追加： sampleImageURL.sample_l のリストを print で表示（存在する場合）
#
# 使い方:
#   1) .env に各種キーを設定（下のコメント参照）
#   2) pip install tweepy python-dotenv requests
#   3) 実行: python dmm_thread_with_sample_print.py
#
# .env 例:
#   DMM_API_ID=あなたのAPI_ID
#   DMM_AFFILIATE_ID=yourname-990
#   X_API_KEY=xxxx
#   X_API_SECRET=xxxx
#   X_ACCESS_TOKEN=xxxx
#   X_ACCESS_SECRET=xxxx

import os
import textwrap
import tempfile
from typing import List, Optional, Dict, Any

import requests
import tweepy
from dotenv import load_dotenv

ITEMLIST_URL = "https://api.dmm.com/affiliate/v3/ItemList"

# ====== 設定 ======
# MODE を "ebook"（DMMブックス・一般） または "doujin"（FANZA同人）から選択
MODE = "ebook"   # "ebook" or "doujin"
# 対象フロア（ebook のときのみ有効。既定: "comic"）
EBOOK_FLOOR = "comic"
# ランキング1位を取得するか（True）、新着順（False）にするか
USE_RANKING = True
# 任意のキーワード絞り込み（不要なら None）
KEYWORD: Optional[str] = None
# 先頭ポストに添える一言
ONE_LINER = "おすすめチェック！"
# サンプル画像の連番表示
SHOW_SAMPLE_INDEX = True


# ====== 共通ユーティリティ ======
def load_env_or_die():
    load_dotenv()
    need = [
        "DMM_API_ID", "DMM_AFFILIATE_ID",
        "X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_SECRET",
    ]
    missing = [k for k in need if not os.getenv(k)]
    if missing:
        raise RuntimeError(f".env の不足: {', '.join(missing)}")


def chunk(lst: List[str], size: int) -> List[List[str]]:
    return [lst[i:i + size] for i in range(0, len(lst), size)]


# ====== DMM/FANZA 取得 ======
def fetch_item_ebook(floor: str = "comic", keyword: Optional[str] = None, use_rank: bool = False) -> Dict[str, Any]:
    """DMM.com / service=ebook / 指定 floor の1件を取得（rank or date）"""
    params = {
        "api_id": os.getenv("DMM_API_ID"),
        "affiliate_id": os.getenv("DMM_AFFILIATE_ID"),
        "site": "DMM.com",   # 一般向け
        "service": "ebook",
        "floor": floor,
        "hits": 1,
        "sort": "rank" if use_rank else "date",
        "output": "json",
    }
    if keyword:
        params["keyword"] = keyword

    r = requests.get(ITEMLIST_URL, params=params, timeout=20)
    print("Request:", r.url.replace(params["api_id"], "****").replace(params["affiliate_id"], "****"))
    r.raise_for_status()
    js = r.json()
    items = js.get("result", {}).get("items", [])
    if not items:
        raise RuntimeError(f"ebook/{floor} でアイテムが見つかりませんでした。keyword={keyword}")
    return items[0]


def fetch_item_doujin(keyword: Optional[str] = None, use_rank: bool = True) -> Dict[str, Any]:
    """FANZA 同人（digital_doujin）の1件を取得（rank or date）"""
    params = {
        "api_id": os.getenv("DMM_API_ID"),
        "affiliate_id": os.getenv("DMM_AFFILIATE_ID"),
        "site": "FANZA",
        "service": "doujin",
        "floor": "digital_doujin",
        "hits": 1,
        "sort": "rank" if use_rank else "date",
        "output": "json",
    }
    if keyword:
        params["keyword"] = keyword

    r = requests.get(ITEMLIST_URL, params=params, timeout=20)
    print("Request:", r.url.replace(params["api_id"], "****").replace(params["affiliate_id"], "****"))
    r.raise_for_status()
    js = r.json()
    items = js.get("result", {}).get("items", [])
    if not items:
        raise RuntimeError("FANZA同人でアイテムが見つかりませんでした。")
    return items[0]


# ====== 画像抽出（ここで sample_l を print） ======
def pick_cover_image(item: Dict[str, Any]) -> Optional[str]:
    img = item.get("imageURL") or {}
    if isinstance(img, dict):
        return img.get("large") or img.get("list") or img.get("small")
    return None


def pick_sample_images(item: Dict[str, Any]) -> List[str]:
    """
    サンプル画像URL 抽出:
      - sampleImageURL.sample_l / sample / sample_s を優先
      - 追加要素に "sample" を含む配列があれば保険で拾う
    さらに、ここで sample_l の中身を print 表示（存在すれば）
    """
    urls: List[str] = []
    simg = item.get("sampleImageURL") or {}

    if isinstance(simg, dict):
        # ★ ここで sample_l のリストを print
        if "sample_l" in simg and isinstance(simg["sample_l"], list):
            print("sample_l:", simg["sample_l"])

        for key in ("sample_l", "sample", "sample_s"):
            val = simg.get(key)
            if isinstance(val, list):
                urls.extend([u for u in val if isinstance(u, str) and u.startswith("http")])

    # 保険（別名の sample 配列）
    if not urls:
        for k, v in item.items():
            if "sample" in str(k).lower() and isinstance(v, list):
                urls.extend([u for u in v if isinstance(u, str) and u.startswith("http")])

    # 重複除去
    seen, uniq = set(), []
    for u in urls:
        if u not in seen:
            seen.add(u)
            uniq.append(u)
    return uniq


def build_aff_url(item: Dict[str, Any]) -> str:
    return item.get("affiliateURL") or item.get("URL") or ""


# ====== X 投稿 ======
def create_clients():
    # v2 書き込み
    client_v2 = tweepy.Client(
        consumer_key=os.getenv("X_API_KEY"),
        consumer_secret=os.getenv("X_API_SECRET"),
        access_token=os.getenv("X_ACCESS_TOKEN"),
        access_token_secret=os.getenv("X_ACCESS_SECRET"),
    )
    # v1.1 メディアアップロード
    auth = tweepy.OAuth1UserHandler(
        os.getenv("X_API_KEY"),
        os.getenv("X_API_SECRET"),
        os.getenv("X_ACCESS_TOKEN"),
        os.getenv("X_ACCESS_SECRET"),
    )
    api_v1 = tweepy.API(auth)
    return client_v2, api_v1


def upload_media_from_url(api_v1: tweepy.API, url: str) -> Optional[int]:
    try:
        resp = requests.get(url, timeout=30)
        resp.raise_for_status()
        suffix = ".jpg"
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "png" in ctype:
            suffix = ".png"
        elif "gif" in ctype:
            suffix = ".gif"
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as f:
            f.write(resp.content)
            f.flush()
            media = api_v1.media_upload(filename=f.name)
            return media.media_id
    except Exception as e:
        print(f"[warn] 画像アップロード失敗: {url} -> {e}")
        return None


def post_thread_for_item(
    item: Dict[str, Any],
    comment: str,
    show_sample_index: bool = True,
):
    title = item.get("title", "タイトル不明")
    aff_url = build_aff_url(item)
    cover = pick_cover_image(item)
    samples = pick_sample_images(item)  # ← ここで sample_l があれば print される

    client_v2, api_v1 = create_clients()

    # 先頭ツイート（280字以内に収める）
    head_text = textwrap.shorten(f"{comment}\n続きは↓\n{title}\n{aff_url}", width=270, placeholder="…")

    media_ids = None
    if cover:
        mid = upload_media_from_url(api_v1, cover)
        if mid:
            media_ids = [mid]

    main = client_v2.create_tweet(text=head_text, media_ids=media_ids)
    parent_id = main.data["id"]
    print(f"先頭投稿 OK: {parent_id}")

    if not samples:
        print("サンプル画像なし：先頭投稿のみで終了。")
        return

    # サンプル画像を4枚ずつリプで連結
    groups = chunk(samples, 4)
    total = len(groups)
    for idx, group in enumerate(groups, start=1):
        mids = []
        for u in group:
            mid = upload_media_from_url(api_v1, u)
            if mid:
                mids.append(mid)
        if not mids:
            print(f"[warn] サンプル画像アップロード失敗（{idx}/{total}）")
            continue

        body = f"サンプル {idx}/{total}" if show_sample_index else ""
        reply = client_v2.create_tweet(
            text=body or None,
            in_reply_to_tweet_id=parent_id,
            media_ids=mids
        )
        parent_id = reply.data["id"]
        print(f"返信 {idx}/{total} OK: {parent_id}")


def main():
    load_env_or_die()

    if MODE == "ebook":
        item = fetch_item_ebook(floor=EBOOK_FLOOR, keyword=KEYWORD, use_rank=USE_RANKING)
    elif MODE == "doujin":
        item = fetch_item_doujin(keyword=KEYWORD, use_rank=USE_RANKING)
    else:
        raise ValueError("MODE は 'ebook' か 'doujin' を指定してください。")

    post_thread_for_item(
        item=item,
        comment=ONE_LINER,
        show_sample_index=SHOW_SAMPLE_INDEX,
    )


if __name__ == "__main__":
    main()
