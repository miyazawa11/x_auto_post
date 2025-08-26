# x_post_fanza_images.py
# 使い方:
#   1) pip install tweepy python-dotenv natsort
#   2) .env に X の認証情報を設定（下記参照）
#   3) ROOT_DIR を、作品ごとのフォルダが入っている親ディレクトリに合わせる
#   4) python x_post_fanza_images.py
#
# 投稿ルール:
#   - 作品フォルダ名を「タイトル」として使用
#   - 各フォルダ内の「ファイル名に 'jp' を含む」画像だけ抽出（jpg/jpeg/png/gif）
#   - 4枚ずつに分割して投稿
#   - 1つ目の投稿は本文: 「「タイトル」\n続きは↓」
#   - 5枚目以降は、直前ツイートに紐づく「返信」として画像のみ連投
#   - 投稿順は "自然順" ソート（001, 002, 010 の順に正しく並ぶ）

import os
import time
from typing import List, Tuple
from dataclasses import dataclass

import tweepy
from dotenv import load_dotenv
from natsort import natsorted

# ========= 設定 =========
ROOT_DIR = "検索結果_RANK_ALL_TOP20"   # ← 作品フォルダが並んでいる親ディレクトリ名に合わせてください
SLEEP_SEC_BETWEEN_TWEETS = 3.0        # API制限＆アップロード安定のための待機

VALID_EXTS = {".jpg", ".jpeg", ".png", ".gif"}

@dataclass
class XAuth:
    api_key: str
    api_secret: str
    access_token: str
    access_secret: str

def load_auth() -> XAuth:
    load_dotenv()
    api_key = os.getenv("X_API_KEY")
    api_secret = os.getenv("X_API_SECRET")
    access_token = os.getenv("X_ACCESS_TOKEN")
    access_secret = os.getenv("X_ACCESS_TOKEN_SECRET")

    missing = [k for k, v in {
        "X_API_KEY": api_key,
        "X_API_SECRET": api_secret,
        "X_ACCESS_TOKEN": access_token,
        "X_ACCESS_TOKEN_SECRET": access_secret,
    }.items() if not v]
    if missing:
        raise RuntimeError(f".env の認証値が不足: {', '.join(missing)}")

    return XAuth(api_key, api_secret, access_token, access_secret)

def make_clients(auth: XAuth) -> Tuple[tweepy.Client, tweepy.API]:
    # v1.1（メディアアップロード用）
    oauth1 = tweepy.OAuth1UserHandler(auth.api_key, auth.api_secret, auth.access_token, auth.access_secret)
    api_v1 = tweepy.API(oauth1, wait_on_rate_limit=True)

    # v2（ツイート投稿用）
    client_v2 = tweepy.Client(
        consumer_key=auth.api_key,
        consumer_secret=auth.api_secret,
        access_token=auth.access_token,
        access_token_secret=auth.access_secret,
        wait_on_rate_limit=True,
    )
    return client_v2, api_v1

def list_title_folders(root: str) -> List[str]:
    if not os.path.isdir(root):
        raise RuntimeError(f"フォルダが見つかりません: {root}")
    # 直下のディレクトリのみ（各作品フォルダ）
    entries = [os.path.join(root, d) for d in os.listdir(root)]
    folders = [p for p in entries if os.path.isdir(p)]
    return natsorted(folders)

def pick_jp_images(folder: str) -> List[str]:
    files = []
    for fn in os.listdir(folder):
        path = os.path.join(folder, fn)
        if not os.path.isfile(path):
            continue
        lower = fn.lower()
        _, ext = os.path.splitext(lower)
        if ("jp" in lower) and (ext in VALID_EXTS):
            files.append(path)
    return natsorted(files)

def chunk_four(seq: List[str]) -> List[List[str]]:
    return [seq[i:i+4] for i in range(0, len(seq), 4)]

def upload_media_batch(api_v1: tweepy.API, paths: List[str]) -> List[str]:
    media_ids = []
    for p in paths:
        try:
            media = api_v1.media_upload(p)
            media_ids.append(media.media_id_string)
            print(f"  [upload ok] {os.path.basename(p)} -> media_id={media.media_id_string}")
        except Exception as e:
            print(f"  [upload NG] {p}: {e}")
        time.sleep(0.8)  # 連続アップロードに少し余裕を
    return media_ids

def post_thread_for_work(client_v2: tweepy.Client, api_v1: tweepy.API, title: str, image_paths: List[str]):
    if not image_paths:
        print(f"[skip] 画像なし: {title}")
        return

    groups = chunk_four(image_paths)
    print(f"[post] {title} | groups={len(groups)}")

    # 1投稿目（本文あり）
    text = f"「{title}」\n続きは↓"
    media_ids = upload_media_batch(api_v1, groups[0])
    if not media_ids:
        print(f"[skip] 最初のメディア取得に失敗: {title}")
        return

    try:
        res = client_v2.create_tweet(text=text, media_ids=media_ids)
        tweet_id = res.data["id"]
        print(f"  [tweet] root posted: id={tweet_id}")
    except Exception as e:
        print(f"  [tweet NG] root: {e}")
        return

    time.sleep(SLEEP_SEC_BETWEEN_TWEETS)

    # 2投稿目以降（画像のみ／前のツイートに返信）
    prev_id = tweet_id
    for idx, group in enumerate(groups[1:], start=2):
        media_ids = upload_media_batch(api_v1, group)
        if not media_ids:
            print(f"  [skip] group {idx} のメディア取得に失敗")
            continue
        try:
            res = client_v2.create_tweet(in_reply_to_tweet_id=prev_id, media_ids=media_ids)
            prev_id = res.data["id"]
            print(f"  [reply] part {idx} posted: id={prev_id}")
        except Exception as e:
            print(f"  [reply NG] part {idx}: {e}")
        time.sleep(SLEEP_SEC_BETWEEN_TWEETS)

def main():
    auth = load_auth()
    client_v2, api_v1 = make_clients(auth)

    folders = list_title_folders(ROOT_DIR)
    if not folders:
        print(f"[info] 対象フォルダなし: {ROOT_DIR}")
        return

    for folder in folders:
        title = os.path.basename(folder)  # 作品タイトルはフォルダ名を使用
        images = pick_jp_images(folder)
        print(f"\n=== {title} ===")
        print(f"画像数（'jp'を含む）: {len(images)}")
        if images:
            post_thread_for_work(client_v2, api_v1, title, images)
        else:
            print("[skip] 'jp' を含む画像が見つかりませんでした")

if __name__ == "__main__":
    main()
