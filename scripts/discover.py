"""【週1回】#bungosd を付けて投稿している、まだリストにないアカウントを探す。

- 企業・団体の認証マーク（金・グレーのチェック）があるアカウント → 自動でリストに追加
- それ以外でフォロワーが多いアカウント → 「候補」としてページに表示（追加するかは人が決める）
必要な環境変数: X_BEARER_TOKEN
"""

import os
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone

from common import (ACCOUNTS_FILE, CANDIDATES_FILE, MAX_QUERY_LEN, STATE_FILE, all_accounts,
                    api_get, load_json, lookup_users, save_accounts, save_json)

TAG = "#bungosd"
DAYS = 7
MAX_PAGES = 2           # 最大200件まで読む（使いすぎ防止）
MAX_LOOKUPS = 20        # アカウント情報を調べるのは最大20件まで
MIN_FOLLOWERS = 3000    # 候補として表示するフォロワー数の下限
AUTO_ADD_TYPES = {"business", "government"}  # 自動で追加する認証の種類


def build_query(listed_ids):
    """リスト済みのアカウントは検索から外す（長さ制限に入る分だけ）。"""
    q = f"{TAG} -is:retweet"
    for i in listed_ids:
        trial = f"{q} -from:{i}"
        if len(trial) > MAX_QUERY_LEN:
            break
        q = trial
    return q


def main():
    token = os.environ.get("X_BEARER_TOKEN")
    if not token:
        sys.exit("X_BEARER_TOKEN が設定されていません（GitHubのSecretsを確認してください）")

    accounts = load_json(ACCOUNTS_FILE, None)
    listed = {a["id"].lower() for a in all_accounts(accounts)}
    ignored = {i.lower() for i in accounts.get("ignored", [])}
    state = load_json(STATE_FILE, {})
    users = state.setdefault("users", {})

    params = {
        "query": build_query([a["id"] for a in all_accounts(accounts)]),
        "max_results": 100,
        "tweet.fields": "author_id",
        "start_time": (datetime.now(timezone.utc) - timedelta(days=DAYS)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    counts = Counter()
    for _ in range(MAX_PAGES):
        data = api_get("/tweets/search/recent", params, token)
        counts.update(t["author_id"] for t in data.get("data", []))
        nxt = data.get("meta", {}).get("next_token")
        if not nxt:
            break
        params["next_token"] = nxt
    print(f"{TAG} の投稿 {sum(counts.values())}件、投稿者 {len(counts)}人")

    # 名前がわかっていて、リスト済み・除外済みの人は調べない
    targets = [
        uid for uid, _ in counts.most_common()
        if users.get(uid, "").lower() not in listed | ignored
    ][:MAX_LOOKUPS]
    profiles = lookup_users(
        targets, token,
        fields="username,name,verified,verified_type,description,public_metrics",
    ) if targets else {}

    added, candidates = [], []
    for uid, u in profiles.items():
        users[uid] = u["username"]
        name_l = u["username"].lower()
        if name_l in listed or name_l in ignored:
            continue
        followers = u.get("public_metrics", {}).get("followers_count", 0)
        entry = {
            "id": u["username"], "name": u.get("name", ""),
            "description": u.get("description", "")[:120],
            "followers": followers, "posts_with_tag": counts[uid],
            "verified_type": u.get("verified_type", "none"),
        }
        if u.get("verified_type") in AUTO_ADD_TYPES:
            accounts["keyword_filtered"].append(
                {"id": u["username"], "name": u.get("name", u["username"]), "group": "自動追加"})
            listed.add(name_l)
            added.append(entry)
        elif followers >= MIN_FOLLOWERS:
            candidates.append(entry)

    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    report = load_json(CANDIDATES_FILE, {"checked_at": None, "added": [], "candidates": []})
    for e in added:
        e["added_on"] = today
    report["added"] = (added + report.get("added", []))[:30]
    report["candidates"] = sorted(candidates, key=lambda e: -e["followers"])
    report["checked_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    save_accounts(accounts)
    save_json(CANDIDATES_FILE, report)
    save_json(STATE_FILE, state)
    print(f"自動で追加 {len(added)}件、候補 {len(candidates)}件")
    for e in added:
        print(f"  追加: @{e['id']} {e['name']}")
    for e in candidates:
        print(f"  候補: @{e['id']} {e['name']}（フォロワー {e['followers']}）")


if __name__ == "__main__":
    main()
