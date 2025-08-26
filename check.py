# check_env.py
from dotenv import load_dotenv
import os
load_dotenv()
keys = ["X_API_KEY","X_API_SECRET","X_ACCESS_TOKEN","X_ACCESS_TOKEN_SECRET",
        "TWITTER_API_KEY","TWITTER_API_SECRET","TWITTER_ACCESS_TOKEN","TWITTER_ACCESS_TOKEN_SECRET"]
for k in keys:
    v = os.getenv(k)
    print(f"{k}: {'OK' if v else 'MISSING'}")
