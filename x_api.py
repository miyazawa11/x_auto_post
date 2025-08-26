import os
import tweepy
from dotenv import load_dotenv

# .env 読み込み
load_dotenv()

# 認証情報を環境変数から取得
client = tweepy.Client(
    consumer_key=os.getenv("X_API_KEY"),
    consumer_secret=os.getenv("X_API_SECRET"),
    access_token=os.getenv("X_ACCESS_TOKEN"),
    access_token_secret=os.getenv("X_ACCESS_SECRET")
)

# 投稿
main = client.create_tweet(text="毎日9時の定時ツイートです！")
tweet_id = main.data["id"]

# 自動リプライ
client.create_tweet(
    text="（自動リプライ）補足情報はこちら！",
    in_reply_to_tweet_id=tweet_id
)

print("投稿完了:", tweet_id)
