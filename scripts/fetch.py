"""【毎日】リストのアカウントから文スト公式情報を集めて docs/posts.json に追記する。

- 文スト専用アカウント（dedicated）：投稿を全部
- ほかの作品も扱うアカウント（keyword_filtered）：#bungosd が付いた投稿だけ
必要な環境変数: X_BEARER_TOKEN
"""

import os
import sys
from datetime import datetime, timedelta, timezone

from common import (ACCOUNTS_FILE, MAX_QUERY_LEN, POSTS_FILE, STATE_FILE, all_accounts,
                    api_get, load_json, lookup_users, save_json)

MAX_PAGES_PER_QUERY = 5  # 1回の実行で1クエリあたり最大何ページ読むか（使いすぎ防止）
FIRST_RUN_DAYS = 1       # 前回の続きがわからない時（初回・リスト変更後）は過去24時間だけ読む
KEEP_DAYS = 90           # サイトに何日分残すか


def build_queries(accounts):
    """アカウントをまとめて、長さ制限に収まる検索クエリのリストを作る。"""
    tags = " OR ".join(accounts["keywords"])
    keyword_part = f"({tags})" if len(accounts["keywords"]) > 1 else tags
    queries = []

    def make(ids, extra):
        parts = ["(" + " OR ".join(f"from:{i}" for i in ids) + ")"]
        if extra:
            parts.append(extra)
        parts.append("-is:retweet")
        return " ".join(parts)

    def pack(users, extra):
        group = []
        for u in users:
            if group and len(make(group + [u["id"]], extra)) > MAX_QUERY_LEN:
                queries.append(make(group, extra))
                group = []
            group.append(u["id"])
        if group:
            queries.append(make(group, extra))

    pack(accounts["dedicated"], None)
    pack(accounts["keyword_filtered"], keyword_part)
    return queries


def search(query, since_id, token):
    """1つのクエリについて新しい投稿を集める。最新IDも返す。
    ユーザー情報は別料金なので、ここでは author_id だけ受け取る。"""
    params = {"query": query, "max_results": 100, "tweet.fields": "created_at,author_id"}
    if since_id:
        params["since_id"] = since_id
    else:
        start = datetime.now(timezone.utc) - timedelta(days=FIRST_RUN_DAYS)
        params["start_time"] = start.strftime("%Y-%m-%dT%H:%M:%SZ")

    posts, newest_id = [], None
    for _ in range(MAX_PAGES_PER_QUERY):
        data = api_get("/tweets/search/recent", params, token)
        meta = data.get("meta", {})
        if newest_id is None and meta.get("newest_id"):
            newest_id = meta["newest_id"]
        for t in data.get("data", []):
            posts.append({"id": t["id"], "author_id": t["author_id"], "created_at": t["created_at"]})
        if not meta.get("next_token"):
            break
        params["next_token"] = meta["next_token"]
    return posts, newest_id


def collect(queries, info, posts_file, state, token):
    """クエリを順に検索して、結果を posts_file に追記する。"""
    users = state.setdefault("users", {})  # author_id → ユーザー名（一度調べたら覚えておく）
    site = load_json(posts_file, {"updated_at": None, "posts": []})

    found_all = []
    for q in queries:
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
        if newest:
            state["since"][q] = newest
        found_all += found
        print(f"{len(found)}件取得: {q[:60]}…")

    unknown = {p["author_id"] for p in found_all} - set(users)
    if unknown:
        for uid, u in lookup_users(unknown, token).items():
            users[uid] = u["username"]

    known = {p["id"] for p in site["posts"]}
    added = 0
    for p in found_all:
        if p["id"] in known:
            continue
        name = users.get(p["author_id"], "")
        a = info.get(name.lower(), {})
        site["posts"].append({
            "id": p["id"], "user": name, "created_at": p["created_at"],
            "name": a.get("name", name), "group": a.get("group", "その他"),
        })
        known.add(p["id"])
        added += 1

    cutoff = datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)
    site["posts"] = [
        p for p in site["posts"]
        if datetime.fromisoformat(p["created_at"].replace("Z", "+00:00")) >= cutoff
    ]
    site["posts"].sort(key=lambda p: p["created_at"], reverse=True)
    site["updated_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    save_json(posts_file, site)
    print(f"{posts_file.name}: 新しい投稿 {added}件を追加しました（合計 {len(site['posts'])}件）")


def main():
    token = os.environ.get("X_BEARER_TOKEN")
    if not token:
        sys.exit("X_BEARER_TOKEN が設定されていません（GitHubのSecretsを確認してください）")

    accounts = load_json(ACCOUNTS_FILE, None)
    state = load_json(STATE_FILE, {})
    state.setdefault("since", {})

    # 文スト（メインのタブ）
    info = {a["id"].lower(): a for a in all_accounts(accounts)}
    collect(build_queries(accounts), info, POSTS_FILE, state, token)

    # ほかのタブ（にじさんじなど）
    for tab in accounts.get("extra_tabs", []):
        tab_accounts = {
            "keywords": tab.get("keywords", []),
            "dedicated": tab["accounts"],                       # 投稿を全部
            "keyword_filtered": tab.get("keyword_filtered", []),  # キーワードを含む投稿だけ
        }
        info = {a["id"].lower(): a for a in tab["accounts"] + tab_accounts["keyword_filtered"]}
        collect(build_queries(tab_accounts), info, POSTS_FILE.parent / f"posts_{tab['key']}.json", state, token)

    save_json(STATE_FILE, state)


if __name__ == "__main__":
    main()
