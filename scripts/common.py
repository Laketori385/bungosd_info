"""巡回スクリプトで共通に使う部品。"""

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ACCOUNTS_FILE = ROOT / "accounts.json"
POSTS_FILE = ROOT / "docs" / "posts.json"
CANDIDATES_FILE = ROOT / "docs" / "candidates.json"
STATE_FILE = ROOT / "data" / "state.json"

API = "https://api.x.com/2"
MAX_QUERY_LEN = 512  # 検索クエリの長さの上限（安全側）


def api_get(path, params, token):
    url = f"{API}{path}?" + urllib.parse.urlencode(params)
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


def lookup_users(ids, token, fields="username"):
    """ユーザーIDからアカウント情報を引く（1人あたり課金されるので必要な分だけ呼ぶ）。"""
    found = {}
    ids = list(ids)
    for i in range(0, len(ids), 100):
        data = api_get("/users", {"ids": ",".join(ids[i:i + 100]), "user.fields": fields}, token)
        for u in data.get("data", []):
            found[u["id"]] = u
    return found


def load_json(path, default):
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    return default


def save_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def save_accounts(accounts):
    """accounts.json を「1アカウント1行」の読みやすい形で保存する。"""
    def line(a):
        return "    " + json.dumps(a, ensure_ascii=False)
    out = ["{"]
    out.append('  "keywords": ' + json.dumps(accounts["keywords"], ensure_ascii=False) + ",")
    out.append('  "ignored": ' + json.dumps(accounts.get("ignored", []), ensure_ascii=False) + ",")
    for key in ("dedicated", "keyword_filtered"):
        out.append(f'  "{key}": [')
        out.append(",\n".join(line(a) for a in accounts[key]))
        out.append("  ],")
    out.append('  "extra_tabs": ' + json.dumps(accounts.get("extra_tabs", []), ensure_ascii=False, indent=2).replace("\n", "\n  "))
    out.append("}")
    ACCOUNTS_FILE.write_text("\n".join(out) + "\n", encoding="utf-8")


def all_accounts(accounts):
    return accounts["dedicated"] + accounts["keyword_filtered"]
