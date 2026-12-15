"""文スト公式情報を X API から集めて docs/posts.json に追記するスクリプト。

GitHub Actions から毎日1回動かす想定。
必要な環境変数: X_BEARER_TOKEN
標準ライブラリだけで動く（追加インストール不要）。
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACCOUNTS_FILE = ROOT / "accounts.json"
POSTS_FILE = ROOT / "docs" / "posts.json"
STATE_FILE = ROOT / "data" / "state.json"

SEARCH_URL = "https://api.x.com/2/tweets/search/recent"
MAX_QUERY_LEN = 512      # 検索クエリの長さの上限（安全側）
MAX_PAGES_PER_QUERY = 5  # 1回の実行で1クエリあたり最大何ページ読むか（使いすぎ防止）
FIRST_RUN_DAYS = 3       # 初回は何日前までさかのぼるか
KEEP_DAYS = 90           # サイトに何日分残すか


def build_queries(accounts):
    """アカウントをまとめて、長さ制限に収まる検索クエリのリストを作る。"""
    kw = " OR ".join(f'"{k}"' if " " in k else k for k in accounts["keywords"])
    keyword_part = f"({kw})"
    suffix = "-is:retweet"

    queries = []

    def pack(users, extra):
        group = []
        for u in users:
            trial = group + [u["id"]]
            q = make(trial, extra)
            if len(q) > MAX_QUERY_LEN and group:
                queries.append(make(group, extra))
                group = [u["id"]]
            else:
                group = trial
        if group:
            queries.append(make(group, extra))

    def make(ids, extra):
        froms = " OR ".join(f"from:{i}" for i in ids)
        parts = [f"({froms})"]
        if extra:
            parts.append(extra)
        parts.append(suffix)
        return " ".join(parts)

    pack(accounts["dedicated"], None)        # 文スト専用アカウント：全部の投稿
    pack(accounts["keyword_filtered"], keyword_part)  # 他作品も扱うアカウント：文ストの話題だけ
    return queries


def api_get(params, token):
    url = SEARCH_URL + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as res:
                return json.loads(res.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            if e.code == 429 and attempt < 2:
                print("混み合っているので60秒待ちます…")
                time.sleep(60)
                continue
            raise RuntimeError(f"X APIエラー {e.code}: {body}") from e
    raise RuntimeError("X APIに接続できませんでした")


def search(query, since_id, token):
    """1つのクエリについて新しい投稿を集める。最新IDも返す。"""
    params = {
        "query": query,
        "max_results": 100,
        "tweet.fields": "created_at,author_id",
        "expansions": "author_id",
        "user.fields": "username",
    }
    if since_id:
        params["since_id"] = since_id
    else:
        start = datetime.now(timezone.utc) - timedelta(days=FIRST_RUN_DAYS)
        params["start_time"] = start.strftime("%Y-%m-%dT%H:%M:%SZ")

    posts, newest_id = [], None
    for _ in range(MAX_PAGES_PER_QUERY):
        data = api_get(params, token)
        meta = data.get("meta", {})
        if newest_id is None and meta.get("newest_id"):
            newest_id = meta["newest_id"]
        users = {u["id"]: u["username"] for u in data.get("includes", {}).get("users", [])}
        for t in data.get("data", []):
            posts.append({
                "id": t["id"],
                "user": users.get(t["author_id"], ""),
                "created_at": t["created_at"],
            })
        token_next = meta.get("next_token")
        if not token_next:
            break
        params["next_token"] = token_next
    return posts, newest_id


def load_json(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def main():
    token = os.environ.get("X_BEARER_TOKEN")
    if not token:
        sys.exit("X_BEARER_TOKEN が設定されていません（GitHubのSecretsを確認してください）")

    accounts = load_json(ACCOUNTS_FILE, None)
    info = {a["id"].lower(): a for a in accounts["dedicated"] + accounts["keyword_filtered"]}
    state = load_json(STATE_FILE, {"since": {}})
    site = load_json(POSTS_FILE, {"updated_at": None, "posts": []})

    known = {p["id"] for p in site["posts"]}
    added = 0
    for q in build_queries(accounts):
        since_id = state["since"].get(q)
        try:
            found, newest = search(q, since_id, token)
        except RuntimeError as e:
            # since_id が古すぎる（7日より前）とエラーになるので、その時は期間指定でやり直す
            if since_id and "since_id" in str(e):
                print("前回から日が空いたので、期間指定で取り直します")
                found, newest = search(q, None, token)
            else:
                raise
        for p in found:
            if p["id"] in known:
                continue
            a = info.get(p["user"].lower(), {})
            p["name"] = a.get("name", p["user"])
            p["group"] = a.get("group", "その他")
            site["posts"].append(p)
            known.add(p["id"])
            added += 1
        if newest:
            state["since"][q] = newest
        print(f"{len(found)}件取得: {q[:60]}…")

    cutoff = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
    site["posts"] = [
        p for p in site["posts"]
        if datetime.fromisoformat(p["created_at"].replace("Z", "+00:00")) >= cutoff
    ]
    site["posts"].sort(key=lambda p: p["created_at"], reverse=True)
    site["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    POSTS_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    POSTS_FILE.write_text(json.dumps(site, ensure_ascii=False, indent=1), encoding="utf-8")
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"新しい投稿 {added}件を追加しました（合計 {len(site['posts'])}件）")


if __name__ == "__main__":
    main()
