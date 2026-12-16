"""コーディングベンチマーク: pi ハーネス (https://github.com/earendil-works/pi) に
プロファイルのサーバー (OpenAI 互換 API) でバックエンド / フロントエンドを作らせ、
実装を履歴として保存して 2 件並べて比較できる機能。

流れ:
  1. 起動プロファイルを選択 (未起動なら自動起動) → health 待ち → model 解決
  2. 実行ディレクトリ data/coding/runs/<rid>/ を用意
     - workspace/   … pi がコードを書く場所 (AGENTS.md をコピー)
     - pi-home/     … PI_CODING_AGENT_DIR (models.json で launcher のサーバーを指す)
     - sessions/    … pi のセッション JSONL (backend / frontend で同じセッションを継続)
     - logs/        … pi の JSONL 生ログ +  readable ダイジェスト + stderr
  3. pi --mode json を backend プロンプト → frontend プロンプトの順に実行
     (bubblewrap サンドボックス内。ファイルアクセスは実行ディレクトリと
      スキルフォルダのみに制限。ネットワークはモデルサーバーへ届くよう共有)
  4. 完了後 workspace を走査してファイル数 / バイト数を記録

ビューアー用:
  - preview_start: 生成アプリをサンドボックス内で起動 (PORT 環境変数でポート渡し)
    backend エントリが無ければ frontend/ を launcher が静的配信
  - app.py の /api/coding/runs/<rid>/proxy/… が 127.0.0.1:<port> へ中継
    (LAN のスマホからも iframe で見えるように launcher 同一オリジン経由)

デフォルト資材 (data/coding/defaults/): スキル群 / AGENTS.md / プロンプト。
無いときはこのモジュールの定数から自動生成する (gitignore された data/ のため
コード側が単一の源)。"""

from __future__ import annotations

import asyncio
import contextlib
import json
import mimetypes
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import OrderedDict
from pathlib import Path
from typing import Any

from . import oom
from .backends import api_key_from_argv
from .process import VIA_CODING
from .store import JsonStore, new_id, now

MAX_RUNS = 50            # 履歴として保持する最大件数 (完了分のみ整理)
SAVE_THROTTLE = 2.0      # 進行状況の永続化間隔 (秒)
PI_PKG = "@earendil-works/pi-coding-agent"
PI_PROVIDER = "launcher"  # models.json に作るプロバイダ ID
FILE_SCAN_MAX = 4000      # workspace 走査のファイル数上限
FILE_READ_MAX = 512 * 1024        # コードビューアーの 1 ファイル読み込み上限
LOG_TAIL_MAX = 64 * 1024          # ライブログ API が返す末尾バイト数
TRANSCRIPT_MAX_BYTES = 4 * 1024 * 1024  # 出力履歴 API が返す本文の総上限
# ハーネス GUI 形式タイムライン (items) のフィールド別上限。pi の JSONL は
# 17MB 級になるので、本文は要約だけ残してライブ描画を軽くする。
TX_TEXT_MAX = 48 * 1024           # アシスタント本文 / 思考 1 ブロックの上限
TX_ARGS_MAX = 32 * 1024           # ツール引数 JSON の上限 (超えたら冒頭プレビュー)
TX_RESULT_HEAD = 12 * 1024        # ツール結果の冒頭
TX_RESULT_TAIL = 2 * 1024         # ツール結果の末尾 (エラーは末尾に出ることが多い)
TX_CACHE_MAX = 4                  # 増分パーサのキャッシュ件数 (rid × phase)
PROXY_BODY_MAX = 32 * 1024 * 1024  # プレビュー中継の応答上限
SKIP_DIRS = {"node_modules", ".git", "__pycache__", ".venv", ".pi", ".pytest_cache"}
PREVIEW_CANDIDATES = ("backend/server.py", "backend/app.py", "backend/main.py",
                      "backend/run.py", "server.py", "app.py", "main.py", "run.py")
PREVIEW_READY_TIMEOUT = 20.0

# ------------------------------------------------------------------ デフォルト資材

DEFAULT_BACKEND_PROMPT = """\
\
プロジェクトとタスクを管理する API のバックエンドを backend/ ディレクトリに作成してください。
単純な CRUD ではなく、ビジネスルール・検索/ページング・集計・競合制御を正しく実装することが課題です。

要件:
- Python 3 の標準ライブラリのみ (外部パッケージ・pip install・ネットワークアクセス禁止)
- エントリポイントは backend/server.py。127.0.0.1 で listen、ポートは環境変数 PORT (既定 8000)
- データは backend/data.json に永続化。複数スレッド/同時リクエストで壊れないよう
  ロック + アトミック書き込み (tempfile + os.replace) を行う

リソースとエンドポイント (JSON):
- プロジェクト
  - GET /api/projects → 一覧 (各 {id, name, created_at})
  - POST /api/projects {"name"} → 作成 (name 必須・1〜100 文字、超過/空は 400)
  - DELETE /api/projects/{id} → 削除。紐づくタスクも全て削除する (cascade)
- タスク (必ずどれかのプロジェクトに属する)
  - GET /api/tasks?project_id=&done=&q=&sort=&limit=&offset=
      project_id で絞り込み / done=true|false / q は title の部分一致 (大文字小文字無視) /
      sort=created_at|title|priority (既定 created_at 昇順、先頭 "-" で降順) /
      limit・offset でページング (limit 既定 20・最大 100、不正値は 400)。
      応答は {"items":[...], "total": 絞り込み後の総件数, "limit", "offset"}
  - POST /api/tasks {"project_id","title","priority"?,"due_date"?} → 作成。
      存在しない project_id は 404。title 必須 1〜200 文字。priority は low|medium|high (既定 medium)。
      due_date は任意の YYYY-MM-DD (不正形式は 400)。
      {id, project_id, title, done, priority, due_date, version, created_at} を返す (version 初期 1)
  - GET /api/tasks/{id} → 1 件 (無ければ 404)
  - PATCH /api/tasks/{id} {"title"?,"done"?,"priority"?,"due_date"?,"version"} → 更新。
      version は必須。現在の version と一致しなければ 409 (楽観的ロック)。成功で version+1。
      空 title / 不正 priority / 不正 due_date は 400
  - DELETE /api/tasks/{id} → 削除
- 集計
  - GET /api/stats → {"projects":[{"project_id","name","total","done"}...], "total", "done"}
- GET /api/health → {"ok": true}

共通:
- 不正 JSON / 必須欠落 / 型違いは 400、存在しない id は 404、version 不一致は 409。
  エラー本文は {"error": "..."} 形式
- 静的ファイルも配信: / は ../frontend/index.html、/style.css 等は ../frontend/ から
  (正しい Content-Type・パストラバーサル対策を入れる)
- アプリ内の URL はすべて先頭スラッシュ無しの相対パス (URL プレフィックス付きで配信される可能性がある)
- 完成したら自分で動作確認 (起動 → 正常系 AND 異常系 [400/404/409・ページング・集計・cascade] を
  確認 → 停止) してから終える
"""

DEFAULT_FRONTEND_PROMPT = """\
\
プロジェクト & タスク管理のフロントエンドを frontend/ ディレクトリに作成してください。
バックエンド (backend/server.py) は実装済みで、frontend/ を静的配信します。

要件:
- index.html / style.css / app.js (vanilla JS。フレームワーク・外部 CDN 禁止)
- fetch やリンクはすべて先頭スラッシュ無しの相対パス (例: fetch("api/tasks"))
- 画面構成: 左にプロジェクト一覧 (作成・削除・選択)、右に選択中プロジェクトのタスク一覧
- タスク操作: 追加 (title + priority + due_date)、完了トグル、削除。
  更新は version を送って競合 (409) をハンドリングする
- 絞り込み: 全て/未完了/完了 のフィルタ + タイトル検索 (入力はデバウンスして API の q に渡す)
- サーバー側ページング (limit/offset) を使う「もっと見る」またはページャ。総件数 (total) を表示
- 各プロジェクトのタスク数 / 完了数 (api/stats) を表示
- fetch 失敗・409 競合は画面にメッセージ表示 (競合時は再取得して最新を表示)
- 読みやすく綺麗な UI (CSS 変数・レスポンシブ。ダークモード対応があると望ましい)。
  ボタンはキーボード操作可能で aria-label を付ける
- 完成したら自分でバックエンドを起動して画面と API の連携を確認 (確認後は停止) してから終える
"""

DEFAULT_AGENTS_MD = """\
\
# AGENTS.md — コーディングベンチマーク ワークスペースルール

## レイアウト
- backend/  … バックエンド (Python 3 標準ライブラリのみ。エントリは backend/server.py)
- frontend/ … フロントエンド (静的 HTML/CSS/JS。バックエンドが配信する)

## 絶対ルール
- ネットアクセス禁止。pip install / npm install / CDN 読み込みをしない
- URL はすべて相対パス (先頭スラッシュ無し)。URL プレフィックス付きで配信される可能性がある
- サーバーは 127.0.0.1 で listen。ポートは環境変数 PORT (既定 8000)
- データは workspace 内のファイルに永続化する
- workspace の外にファイルを作らない・変更しない
- 依存関係を増やさない。標準ライブラリと vanilla JS で完結させる
- **プロセス停止は PID 指定 (`kill <pid>` / `kill %1`) かポート指定で行う**。`pkill -f` / `killall` など
  名前パターンでの一括 kill は禁止。エージェント自身のコマンドライン (タスクプロンプトを含む) にも
  マッチして自分自身を終了させてしまう (自滅 / exit 143)。サーバー起動時は PID を記録しておく

## 作業ルーティン (この順で進める)
1. **読む**: この AGENTS.md・タスクプロンプト・関連スキルを読み、workspace を `ls` して
   現状を確認する。推測で書き始めない。
2. **計画する**: データモデル → API → 永続化 → 静的配信 → フロント の順にタスクを分解し、
   ファイル構成とエッジケース (400/404/409・ページング・cascade・競合) を先に洗い出す。
3. **小さく実装する**: 一度に一つずつ、読みやすく書く。制約 (標準ライブラリのみ・相対パス等)
   を都度守る。大きいファイルは一気に書かず、意味のある単位で書く。
4. **書いた都度確認する**: 意味のある区切りで実際に動かして確かめる。未検証のコードを
   積み上げない。
5. **完了前に自己検証する**: 空きポートでサーバーを起動し (**PID を記録**)、正常系だけでなく異常系
   (不正入力→400 / 不在→404 / version 不一致→409 / トラバーサル拒否 / 集計・ページングの
   正しさ) も叩いて期待どおりか確認する。サーバーログにエラーが無いか見る。
6. **直して再検証する**: 失敗したら根本原因を直して 5 をやり直す。確認せず完了としない。
7. **片付ける**: サーバーを必ず **PID 指定で停止**し (`pkill -f` 等の名前パターン kill は使わない)、
   テストで作ったデータや一時ファイルを消して workspace を綺麗にする (永続データにテストゴミを残さない)。
8. **報告する**: 何を作り、どう検証したかを簡潔に述べて終える。

## 品質
- シンプルで読みやすいコード。コメントは日本語でよい
- エラーハンドリング (不正入力 → 400、存在しない → 404、競合 → 409)
- 同時リクエストでデータが壊れない (ロック + アトミック書き込み)
- 「動いた」だけでなく「エッジケースが正しい」ことを確認してから完了とする
"""

DEFAULT_SKILLS: dict[str, str] = {
    "python-stdlib-backend": """\
\
---
name: python-stdlib-backend
description: Python 標準ライブラリだけで JSON REST API と静的ファイル配信サーバーを作る。バックエンド実装・server.py・http.server・JSON 永続化・クエリ解析・楽観的ロックのときに使う。
---

# Python 標準ライブラリ バックエンド

外部パッケージ禁止の環境で HTTP サーバーを作るときの型。

## 構成
- `http.server.ThreadingHTTPServer` + `BaseHTTPRequestHandler` を使う
- ポートは `int(os.environ.get("PORT", "8000"))`、ホストは `127.0.0.1`
- ルーティングは `self.path` を `urllib.parse.urlsplit` してパス部分で行う
  (クエリ文字列をパス比較に混ぜない)

## JSON API
- 読み込み: `int(self.headers.get("Content-Length", 0))` 分だけ `self.rfile.read`
- 応答: `self.send_response(code)` → `Content-Type: application/json; charset=utf-8` →
  `Content-Length` → `end_headers()` → `self.wfile.write(json.dumps(...).encode())`
- 不正 JSON / 必須欠落は 400、存在しない id は 404、競合は 409
- データ永続化は `threading.Lock` で囲んで JSON ファイルへ `json.dump`
  (書き込みは tempfile + os.replace でアトミックに)

## クエリ解析 (検索/ページング/ソート)
- `urllib.parse.parse_qs(urlsplit(self.path).query)` でクエリを取る
- limit/offset は int 変換し、範囲外・非数は 400。limit は上限を clamp
- 絞り込み (project_id / done / q) → ソート → ページング の順で適用し、
  total は「絞り込み後・ページング前」の件数を返す
- sort の先頭 "-" で降順。存在しないキーは 400 か既定に落とす (仕様合わせる)

## 楽観的ロック (version)
- 更新系はボディの version と保存済み version を比較し、不一致なら 409
- 成功時に version を +1 して保存。比較と更新は同じロック内で原子に行う

## リレーション / cascade
- 削除時は紐づく子レコードも同じロック内で削除する (取り残しを作らない)
- 存在しない親を参照する作成は 404 (または仕様により 400)

## 静的配信
- `mimetypes.guess_type` で Content-Type を決める (不明は application/octet-stream)
- パスは `Path(base, rel).resolve()` して `base` の内側か確認 (トラバーサル対策)
- ディレクトリなら index.html を返す

## 動作確認
- `PORT=<空きポート> python3 backend/server.py &` で起動し、`echo $! > /tmp/srv.pid` で PID を記録。
  curl か urllib で確認したら必ず `kill $(cat /tmp/srv.pid)` で停止する。
  **`pkill -f 'server.py'` / `killall` 等の名前パターン kill は禁止** — エージェント自身の
  コマンドライン (プロンプトに server.py を含む) にもマッチして自滅する (exit 143)
""",
    "vanilla-frontend": """\
\
---
name: vanilla-frontend
description: フレームワーク無しの HTML/CSS/JS でフロントエンドを作る。index.html・fetch・相対パス・レスポンシブ UI・デバウンス検索・ページングのときに使う。
---

# Vanilla フロントエンド

框架・CDN 禁止の環境でフロントエンドを作るときの型。

## 構成
- index.html / style.css / app.js の 3 ファイルを基本にする
- `<script src="app.js" defer>`、`<link rel="stylesheet" href="style.css">`
  (すべて相対パス。先頭スラッシュを付けない)

## API 呼び出し
- fetch も相対パス: `fetch("api/tasks")`、`fetch("api/tasks/" + id, {method: "PATCH", ...})`
- ラッパーを 1 つ作る: 応答 !ok のとき本文を読んで Error を投げ、画面にメッセージ表示
- 送信系は `Content-Type: application/json` を付ける
- クエリは `URLSearchParams` で組む (例: project_id / done / q / limit / offset)

## 検索 / ページング / 競合
- 検索入力はデバウンス (例: 300ms) してから API の q に渡す (毎打鍵 fetch しない)
- 「もっと見る」は offset を limit ずつ進めて取得し、既存一覧に追加描画。total で残数を判定
- 更新は version を送る。409 が返ったら再取得して最新を表示し、競合があった旨を伝える

## UI
- セマンティック HTML (header/main/ul/form/button)
- CSS 変数で色を管理し `@media (prefers-color-scheme: dark)` に対応
- レスポンシブ: 幅 600px 前後で 1 カラムに落ちる
- ボタンはキーボード操作可能・aria-label を付ける
- 状態変更 (追加/完了/削除) 後は一覧を再取得して描画し直す (単純に保つ)
""",
    "self-check": """\
\
---
name: self-check
description: 実装の完了前に自分で動作確認をする手順。サーバー起動・正常系/異常系 API 確認・静的配信確認・停止までの自己検証に使う。
---

# 自己検証チェックリスト

完了を宣言する前に必ず実施する。「動いた」だけでなく「エッジケースが正しい」ことを確かめる。

1. 空きポートを探す: `python3 -c 'import socket;s=socket.socket();s.bind(("127.0.0.1",0));print(s.getsockname()[1]);s.close()'`
2. サーバー起動: `PORT=<ポート> python3 backend/server.py > /tmp/server.log 2>&1 &`
   (サンドボックス内では /tmp が使える)
3. 起動待ち (最大 10 秒): health エンドポイントを urllib でポーリング
4. 正常系: プロジェクト作成 → タスク作成 → 一覧 → 更新 → 削除 の順に叩き、期待レスポンスか確認
5. 異常系 (必ず実施):
   - 不正 JSON / 必須欠落 / 不正 priority・due_date → 400
   - 存在しない id / 存在しない project_id → 404
   - PATCH で古い version を送る → 409、正しい version なら成功し version+1
   - プロジェクト削除で紐づくタスクも消える (cascade)
6. クエリ確認: q 検索 / done フィルタ / sort / limit・offset が効き、total が絞り込み後件数と一致
7. 集計確認: /api/stats の total・done が実データと一致
8. 静的配信確認: / が HTML を返すか、Content-Type が正しいか、`/../` が拒否されるか
9. サーバーを必ず kill する (`kill %1` または pid 指定)。ログにエラーが無いか確認
10. テストで作ったデータ/一時ファイルを消す。失敗したら修正して 1 からやり直す。確認せずに完了としない
""",
}


# pi に持たせる DeepSeek Harness 風のファイルツール群 (拡張 = TypeScript)。
# pi 組み込みの read / edit / write / grep を同名登録で置き換え、glob を追加する
# (pi は拡張ツールを組み込みより優先する)。意味論は DSH に合わせる:
#   read  … 行番号付き / offset・limit (既定・上限 2000 行) / 1 行 2000 文字・
#           出力 50KB の打ち切り / 続きは offset で
#   edit  … リテラル置換 / replace_all=false のとき old_string はちょうど 1 回
#   write … 全文書き込み (親ディレクトリ自動作成)
#   grep  … 正規表現検索 / ファイルごとにグルーピング + 行番号 / 250 件上限
#   glob  … パターンでファイル探索 / 更新時刻順 / 100 件上限
# bash は pi 組み込みのまま (自己検証のサーバー起動等に必要)。
# typebox / pi-coding-agent の import は pi のローダが本体側へ alias するので
# サンドボックス内に node_modules を持ち込む必要は無い。
DEFAULT_PI_EXTENSION = r'''/**
 * dsh-tools: DeepSeek Harness 風のファイル編集 / 検索 / 閲覧ツールを pi に持たせる。
 * read / edit / write / grep は pi 組み込みを同名で置き換え、glob を追加する。
 * (launcher が生成する既定資材。data/coding/defaults/extensions/dsh-tools.ts)
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { withFileMutationQueue } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";
import * as fs from "node:fs/promises";
import * as path from "node:path";

const READ_LIMIT = 2000;          // 1 回に返す行数の既定かつ上限
const READ_MAX_LINE = 2000;       // 1 行の最大文字数
const READ_MAX_BYTES = 50 * 1024; // 出力ウィンドウの最大バイト数
const GREP_MAX_MATCHES = 250;     // インラインに残すマッチ数
const GREP_MAX_LINE_BYTES = 2000; // マッチ行プレビューの最大バイト数
const GREP_SCAN_BUDGET = 10000;   // 走査の打ち切り (これ以上は数えない)
const GLOB_MAX_RESULTS = 100;     // glob が返すパス数
const FILE_READ_MAX = 8 * 1024 * 1024; // grep / glob 走査で読むファイル上限
const SKIP_DIRS = new Set(["node_modules", ".git", "__pycache__", ".venv", ".pi", ".pytest_cache"]);

/** モデルが @ 付きで渡してくるパスを正規化し、cwd 基準で解決する。 */
function resolvePath(cwd: string, p: string): string {
  const cleaned = String(p ?? "").trim().replace(/^@+/, "");
  if (!cleaned) throw new Error("path must be a non-empty string");
  return path.resolve(cwd, cleaned);
}

function truncateLine(line: string): string {
  return line.length > READ_MAX_LINE
    ? line.substring(0, READ_MAX_LINE) + `... (line truncated to ${READ_MAX_LINE} chars)`
    : line;
}

function previewLine(line: string): string {
  if (Buffer.byteLength(line, "utf8") <= GREP_MAX_LINE_BYTES) return line;
  return Buffer.from(line, "utf8").subarray(0, GREP_MAX_LINE_BYTES).toString("utf8") + "… (line truncated)";
}

/** glob → 正規表現 (** / * / ? / {a,b} / [abc] 対応)。 */
function globToRegex(pat: string): RegExp {
  let re = "";
  let i = 0;
  while (i < pat.length) {
    const c = pat[i];
    if (c === "*") {
      if (pat[i + 1] === "*") {
        if (pat[i + 2] === "/") { re += "(?:.*/)?"; i += 3; }
        else { re += ".*"; i += 2; }
      } else { re += "[^/]*"; i++; }
    } else if (c === "?") { re += "[^/]"; i++; }
    else if (c === "{") {
      let depth = 1, j = i + 1, cur = "";
      const parts: string[] = [];
      while (j < pat.length && depth > 0) {
        const d = pat[j];
        if (d === "{") depth++;
        else if (d === "}") { depth--; if (depth === 0) break; }
        if (depth === 1 && d === ",") { parts.push(cur); cur = ""; }
        else cur += d;
        j++;
      }
      parts.push(cur);
      re += "(?:" + parts.map((p) => globToRegex(p).source).join("|") + ")";
      i = j + 1;
    } else if (c === "[") {
      let j = i + 1, cls = "[";
      if (pat[j] === "!" || pat[j] === "^") { cls += "^"; j++; }
      while (j < pat.length && pat[j] !== "]") { cls += pat[j]; j++; }
      re += cls + "]";
      i = j + 1;
    } else {
      re += c.replace(/[.+^${}()|[\]\\]/g, "\\$&");
      i++;
    }
  }
  return new RegExp("^" + re + "$");
}

/** include / glob のマッチ: "/" を含まないパターンは任意深さの basename に効く。 */
function globMatch(pat: string, rel: string): boolean {
  const rx = globToRegex(pat);
  const target = pat.includes("/") ? rel.split(path.sep).join("/") : path.basename(rel);
  return rx.test(target);
}

async function* walkFiles(root: string): AsyncGenerator<{ abs: string; rel: string }> {
  const stack = [root];
  while (stack.length) {
    const dir = stack.pop()!;
    let entries;
    try { entries = await fs.readdir(dir, { withFileTypes: true }); }
    catch { continue; }
    for (const e of entries) {
      const abs = path.join(dir, e.name);
      if (e.isDirectory()) { if (!SKIP_DIRS.has(e.name)) stack.push(abs); }
      else if (e.isFile()) yield { abs, rel: path.relative(root, abs) };
    }
  }
}

function textResult(text: string) {
  return { content: [{ type: "text" as const, text }], details: {} };
}

export default function (pi: ExtensionAPI) {
  /* ------------------------------------------------------------ read (閲覧) */
  pi.registerTool({
    name: "read",
    label: "Read",
    description: "Read a UTF-8 text file and return line-numbered content. "
      + "Use offset and limit to read a line range or continue a large file.",
    promptSnippet: "read: Read a UTF-8 text file with line numbers (offset/limit)",
    promptGuidelines: [
      "Use the read tool — not shell commands like cat, sed, head, or tail — to inspect text files. "
      + "Use offset and limit to read a line range or continue a large file.",
    ],
    parameters: Type.Object({
      file_path: Type.String({ description: "Path to read (absolute or relative to the working directory)." }),
      offset: Type.Optional(Type.Number({ description: "1-based first line to return. Defaults to 1." })),
      limit: Type.Optional(Type.Number({ description: `Maximum number of lines to return. Defaults to ${READ_LIMIT}.` })),
    }),
    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      const p = resolvePath(ctx.cwd, params.file_path);
      const offset = params.offset ?? 1;
      const limit = params.limit ?? READ_LIMIT;
      for (const [v, name] of [[offset, "offset"], [limit, "limit"]] as const) {
        if (!Number.isInteger(v) || v < 1) throw new Error(`${name} must be a positive integer`);
      }
      if (limit > READ_LIMIT) throw new Error(`limit must be less than or equal to ${READ_LIMIT}`);
      const st = await fs.stat(p).catch(() => null);
      if (!st) throw new Error(`File not found: ${p}`);
      if (st.isDirectory()) throw new Error(`${p} is a directory, not a file`);
      const raw = await fs.readFile(p, "utf8");
      if (raw.includes("\0")) throw new Error(`Cannot read as text (binary file): ${p}`);
      let lines = raw.length ? raw.split("\n") : [];
      if (raw.endsWith("\n")) lines = lines.slice(0, -1);
      const totalLines = lines.length;
      if (offset > totalLines && !(totalLines === 0 && offset === 1)) {
        throw new Error(`offset ${offset} is out of range for "${p}" (${totalLines} lines)`);
      }
      const out: string[] = [];
      let bytes = 0, capped = false, endLine = offset - 1;
      for (let n = offset; n <= Math.min(totalLines, offset + limit - 1); n++) {
        let text = lines[n - 1];
        if (text.endsWith("\r")) text = text.slice(0, -1);
        text = truncateLine(text);
        const size = Buffer.byteLength(text, "utf8") + (out.length ? 1 : 0);
        if (bytes + size > READ_MAX_BYTES) { capped = true; break; }
        bytes += size;
        out.push(`${n}: ${text}`);
        endLine = n;
      }
      const footer = capped
        ? `(Output capped. Showing lines ${offset}-${endLine}. Use offset=${endLine + 1} to continue.)`
        : endLine < totalLines
          ? `(Showing lines ${offset}-${endLine} of ${totalLines}. Use offset=${endLine + 1} to continue.)`
          : `(End of file - total ${totalLines} lines)`;
      const body = out.length ? out.join("\n") + "\n\n" + footer : footer;
      return textResult(`<path>${p}</path>\n<type>file</type>\n<content>\n${body}\n</content>`);
    },
  });

  /* ------------------------------------------------------------ edit (編集) */
  pi.registerTool({
    name: "edit",
    label: "Edit",
    description: "Edit an existing UTF-8 text file by replacing literal text. "
      + "When replace_all is false (default), old_string must appear exactly once.",
    promptSnippet: "edit: Replace literal text in a file (old_string/new_string, replace_all)",
    promptGuidelines: [
      "Use the edit tool for targeted changes to existing files. old_string must match the file "
      + "exactly, including whitespace; read the file first if unsure. When replace_all is false, "
      + "old_string must appear exactly once — add surrounding context to make it unique.",
    ],
    parameters: Type.Object({
      file_path: Type.String({ description: "Path to edit (absolute or relative to the working directory)." }),
      old_string: Type.String({ description: "Literal text to replace." }),
      new_string: Type.String({ description: "Literal replacement text. Use an empty string to delete the match." }),
      replace_all: Type.Optional(Type.Boolean({ description: "Replace all matches. Defaults to false; when false, old_string must appear exactly once." })),
    }),
    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      const p = resolvePath(ctx.cwd, params.file_path);
      const oldS = params.old_string, newS = params.new_string;
      const all = params.replace_all ?? false;
      if (!oldS.length) throw new Error("old_string must be a non-empty string");
      if (oldS === newS) throw new Error("old_string and new_string must differ");
      return withFileMutationQueue(p, async () => {
        const content = await fs.readFile(p, "utf8").catch(() => null);
        if (content === null) throw new Error(`File not found: ${p}. Use write to create new files.`);
        const count = content.split(oldS).length - 1;
        if (count === 0) {
          throw new Error(`old_string not found in ${p}. Read the file and copy the exact text (including whitespace and indentation).`);
        }
        if (!all && count > 1) {
          throw new Error(`old_string appears ${count} times in ${p}; when replace_all is false it must appear exactly once. `
            + "Add surrounding context to make it unique, or set replace_all=true.");
        }
        const next = all ? content.split(oldS).join(newS) : content.replace(oldS, () => newS);
        await fs.writeFile(p, next, "utf8");
        const n = all ? count : 1;
        return textResult(`The file ${p} has been updated (${n} replacement${n === 1 ? "" : "s"}).`);
      });
    },
  });

  /* ------------------------------------------------------------ write (作成 / 全置換) */
  pi.registerTool({
    name: "write",
    label: "Write",
    description: "Create or fully replace a UTF-8 text file. Parent directories are created automatically.",
    promptSnippet: "write: Create or fully replace a text file (file_path, content)",
    promptGuidelines: [
      "Use the write tool to create new files or fully replace a file's content; "
      + "prefer the edit tool for small changes to existing files.",
    ],
    parameters: Type.Object({
      file_path: Type.String({ description: "Path to write (absolute or relative to the working directory)." }),
      content: Type.String({ description: "Full UTF-8 text content to write." }),
    }),
    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      const p = resolvePath(ctx.cwd, params.file_path);
      return withFileMutationQueue(p, async () => {
        await fs.mkdir(path.dirname(p), { recursive: true });
        await fs.writeFile(p, params.content, "utf8");
        return textResult(`Wrote ${Buffer.byteLength(params.content, "utf8")} bytes to ${p}.`);
      });
    },
  });

  /* ------------------------------------------------------------ grep (内容検索) */
  pi.registerTool({
    name: "grep",
    label: "Grep",
    description: "Search file contents with a regular expression (ripgrep-style syntax). "
      + "Returns matching lines with line numbers, grouped by file. "
      + "Use include (one glob like \"*.py\" or \"*.{ts,tsx}\") to filter files.",
    promptSnippet: "grep: Search file contents by regex (pattern, path, include)",
    promptGuidelines: [
      "Use the grep tool to search file contents by regular expression instead of bash grep/rg. "
      + "include must be one positive glob (use {a,b} alternation, not a comma-separated list).",
    ],
    parameters: Type.Object({
      pattern: Type.String({ description: "Regular expression to search for (ripgrep syntax)." }),
      path: Type.Optional(Type.String({ description: "File or directory to search in. Defaults to the working directory." })),
      include: Type.Optional(Type.String({ description: "One glob filter for which files to search (e.g. \"*.ts\"). Negation is not supported." })),
    }),
    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      if (!params.pattern.length) throw new Error("pattern must be a non-empty string");
      const include = params.include === "" ? undefined : params.include;
      if (include !== undefined) {
        if (!include.trim().length) throw new Error("include must be a non-empty glob when given");
        if (include.startsWith("!")) throw new Error('include must be a positive glob filter; negated patterns ("!…") are not supported');
        let depth = 0;
        for (const ch of include) {
          if (ch === "{") depth++;
          else if (ch === "}") depth = Math.max(0, depth - 1);
          else if (ch === "," && depth === 0) {
            throw new Error("include must be one glob, not a comma-separated list (use {a,b} alternation instead)");
          }
        }
      }
      let rx: RegExp;
      try { rx = new RegExp(params.pattern); }
      catch (e) { throw new Error(`Invalid regular expression: ${(e as Error).message}`); }
      const base = params.path ? resolvePath(ctx.cwd, params.path) : ctx.cwd;
      const st = await fs.stat(base).catch(() => null);
      if (!st) throw new Error(`Path not found: ${base}`);
      const files: { abs: string; rel: string }[] = [];
      if (st.isFile()) files.push({ abs: base, rel: path.basename(base) });
      else for await (const f of walkFiles(base)) files.push(f);
      const groups = new Map<string, string[]>();
      let seen = 0, kept = 0, budgetHit = false;
      outer:
      for (const f of files) {
        if (include !== undefined && !globMatch(include, f.rel)) continue;
        let raw: string;
        try {
          const fst = await fs.stat(f.abs);
          if (fst.size > FILE_READ_MAX) continue;
          const buf = await fs.readFile(f.abs);
          if (buf.subarray(0, 8192).includes(0)) continue;   // バイナリはスキップ
          raw = buf.toString("utf8");
        } catch { continue; }
        const lines = raw.split("\n");
        const rel = path.relative(ctx.cwd, f.abs);
        for (let i = 0; i < lines.length; i++) {
          if (!rx.test(lines[i])) continue;
          seen++;
          if (seen > GREP_SCAN_BUDGET) { budgetHit = true; break outer; }
          if (kept < GREP_MAX_MATCHES) {
            kept++;
            let line = lines[i];
            if (line.endsWith("\r")) line = line.slice(0, -1);
            const g = groups.get(rel) ?? [];
            g.push(`Line ${i + 1}: ${previewLine(line)}`);
            groups.set(rel, g);
          }
        }
      }
      if (!seen) return textResult("No matches found");
      const body = [...groups.entries()].map(([p, ls]) => `${p}\n${ls.join("\n")}`).join("\n\n");
      const header = kept < seen || budgetHit
        ? `Found ${kept} of ${budgetHit ? GREP_SCAN_BUDGET + "+" : seen} matches`
        : `Found ${seen} ${seen === 1 ? "match" : "matches"}`;
      const footer = kept < seen || budgetHit
        ? "\n\n(Narrow pattern, path, or include to see more.)" : "";
      return textResult(`${header}\n\n${body}${footer}`);
    },
  });

  /* ------------------------------------------------------------ glob (パス探索) */
  pi.registerTool({
    name: "glob",
    label: "Glob",
    description: "Find files whose paths match a glob pattern (e.g. \"**/*.ts\", \"src/**/*.py\"). "
      + "A pattern with no \"/\" matches the basename at any depth. "
      + `Returns up to ${GLOB_MAX_RESULTS} file paths sorted by modification time (newest first).`,
    promptSnippet: "glob: Find files by path pattern, sorted by modification time",
    promptGuidelines: [
      "Use the glob tool to discover files by path pattern instead of bash find or ls. "
      + "Patterns support **, *, ?, {a,b} alternation and [abc] classes.",
    ],
    parameters: Type.Object({
      pattern: Type.String({ description: "Glob pattern to match file paths against (e.g. \"**/*.ts\")." }),
      path: Type.Optional(Type.String({ description: "Directory to search in. Defaults to the working directory." })),
    }),
    async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
      if (!params.pattern.length) throw new Error("pattern must be a non-empty string");
      const base = params.path ? resolvePath(ctx.cwd, params.path) : ctx.cwd;
      const st = await fs.stat(base).catch(() => null);
      if (!st || !st.isDirectory()) throw new Error(`Directory not found: ${base}`);
      const found: { rel: string; mtime: number }[] = [];
      for await (const f of walkFiles(base)) {
        if (!globMatch(params.pattern, f.rel)) continue;
        try { found.push({ rel: f.rel, mtime: (await fs.stat(f.abs)).mtimeMs }); }
        catch { /* 消えたファイルは無視 */ }
      }
      if (!found.length) return textResult(`No files found matching pattern: ${params.pattern}`);
      found.sort((a, b) => b.mtime - a.mtime);
      const shown = found.slice(0, GLOB_MAX_RESULTS).map((f) => f.rel);
      const footer = found.length > shown.length
        ? `\n\n(Showing ${shown.length} of ${found.length} paths in modification-time order. Narrow the pattern to see more.)`
        : "";
      return textResult(shown.join("\n") + footer);
    },
  });
}
'''


def _skill_meta(text: str) -> tuple[str, str]:
    """SKILL.md の frontmatter から name / description を取り出す (簡易パーサ)。"""
    name = desc = ""
    m = re.match(r"^---\s*\n(.*?)\n---", text, re.DOTALL)
    if m:
        for line in m.group(1).splitlines():
            if line.startswith("name:"):
                name = line.split(":", 1)[1].strip()
            elif line.startswith("description:"):
                desc = line.split(":", 1)[1].strip()
    return name, desc


class CodingError(Exception):
    """ユーザーに提示するコーディングベンチマーク失敗。"""


class _Cancelled(Exception):
    """キャンセル検出 (内部シグナル)。"""


# ------------------------------------------------------------------ デフォルト資材の管理


class CodingAssets:
    """data/coding/defaults/ の生成と参照。

    スキル群フォルダ / AGENTS.md / プロンプトの既定値をコードから生成する
    (data/ は gitignore のためリポジトリには置かない)。ユーザーがファイルを
    編集しても上書きしない (無いときだけ作る)。"""

    def __init__(self, root: Path):
        self.base = root / "data" / "coding"
        self.defaults_dir = self.base / "defaults"
        self.runs_dir = self.base / "runs"
        self.skills_dir = self.defaults_dir / "skills"
        self.agents_path = self.defaults_dir / "AGENTS.md"
        self.prompts_path = self.defaults_dir / "prompts.json"
        self.extension_path = self.defaults_dir / "extensions" / "dsh-tools.ts"

    def ensure_defaults(self) -> None:
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        for name, text in DEFAULT_SKILLS.items():
            p = self.skills_dir / name / "SKILL.md"
            if not p.exists():
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(text, encoding="utf-8")
        if not self.agents_path.exists():
            self.agents_path.write_text(DEFAULT_AGENTS_MD, encoding="utf-8")
        if not self.prompts_path.exists():
            self.prompts_path.write_text(json.dumps(
                {"backend_prompt": DEFAULT_BACKEND_PROMPT,
                 "frontend_prompt": DEFAULT_FRONTEND_PROMPT},
                ensure_ascii=False, indent=2), encoding="utf-8")
        if not self.extension_path.exists():
            self.extension_path.parent.mkdir(parents=True, exist_ok=True)
            self.extension_path.write_text(DEFAULT_PI_EXTENSION, encoding="utf-8")

    def default_prompts(self) -> dict[str, str]:
        self.ensure_defaults()
        try:
            data = json.loads(self.prompts_path.read_text("utf-8"))
        except (OSError, json.JSONDecodeError):
            data = {}
        return {
            "backend_prompt": str(data.get("backend_prompt") or DEFAULT_BACKEND_PROMPT),
            "frontend_prompt": str(data.get("frontend_prompt") or DEFAULT_FRONTEND_PROMPT),
        }

    def list_skills(self, folder: Path | None = None) -> list[dict[str, Any]]:
        """スキルフォルダ内の SKILL.md を再帰的に列挙 (name / description 付き)。"""
        folder = folder or self.skills_dir
        out: list[dict[str, Any]] = []
        if not folder.is_dir():
            return out
        for p in sorted(folder.rglob("SKILL.md")):
            if any(part in SKIP_DIRS for part in p.parts):
                continue
            try:
                text = p.read_text("utf-8")
            except OSError:
                continue
            name, desc = _skill_meta(text)
            out.append({"name": name or p.parent.name, "description": desc[:200],
                        "dir": str(p.parent)})
            if len(out) >= 200:
                break
        return out

    def defaults_info(self) -> dict[str, Any]:
        prompts = self.default_prompts()
        return {
            "skills_dir": str(self.skills_dir),
            "agents_path": str(self.agents_path),
            "extension_path": str(self.extension_path),
            "backend_prompt": prompts["backend_prompt"],
            "frontend_prompt": prompts["frontend_prompt"],
            "skills": self.list_skills(),
        }


# ------------------------------------------------------------------ pi ハーネス


class PiTool:
    """pi CLI の解決・バージョン確認・npm インストール。

    解決順: settings.json coding.pi_command (明示指定) → PATH 上の pi →
    npm グローバル bin の候補。インストールは
    `npm install -g --ignore-scripts @earendil-works/pi-coding-agent`
    (pi 公式 README の npm 手順。ライフサイクルスクリプトは実行しない)。"""

    VERSION_TTL = 60.0

    def __init__(self, settings_store: JsonStore, log_path: Path):
        self.settings = settings_store
        self.log_path = log_path
        self._version_cache: tuple[float, str] | None = None
        self.install_state: dict[str, Any] = {"status": "idle", "log": "",
                                              "started_at": None, "finished_at": None}
        self._install_task: asyncio.Task | None = None

    def command(self) -> str:
        override = str((self.settings.load().get("coding") or {}).get("pi_command") or "").strip()
        if override:
            return override
        found = shutil.which("pi")
        if found:
            return found
        # PATH に乗っていない環境向けの候補。pi.dev のインストールスクリプトは
        # ~/.local/bin/pi/ に一式を置き、その中の pi が実行本体 (ディレクトリなので
        # which では見つからない)。npm グローバルは /usr/local/bin 等。
        for cand in (str(Path.home() / ".local" / "bin" / "pi" / "pi"),
                     "/usr/local/bin/pi", str(Path.home() / ".local" / "bin" / "pi"),
                     str(Path.home() / ".npm-global" / "bin" / "pi")):
            p = Path(cand)
            if p.is_file() and os.access(p, os.X_OK):
                return cand
        return ""

    def available(self) -> bool:
        cmd = self.command()
        return bool(cmd) and (Path(cmd).exists() or shutil.which(cmd) is not None)

    async def version(self, force: bool = False) -> str:
        if not force and self._version_cache and time.monotonic() - self._version_cache[0] < self.VERSION_TTL:
            return self._version_cache[1]
        cmd = self.command()
        if not cmd:
            return ""
        proc: asyncio.subprocess.Process | None = None
        try:
            proc = await asyncio.create_subprocess_exec(
                cmd, "--version", stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL)
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=30)
            ver = out.decode("utf-8", "replace").strip().splitlines()[-1] if out.strip() else ""
        except Exception:  # noqa: BLE001 — 検出失敗は「未導入」と同じ扱い
            if proc is not None and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await proc.wait()
            ver = ""
        self._version_cache = (time.monotonic(), ver)
        return ver

    async def info(self) -> dict[str, Any]:
        return {"available": self.available(), "command": self.command(),
                "version": await self.version(), "package": PI_PKG,
                "install": dict(self.install_state)}

    # ------------------------------------------------------------ npm install

    def start_install(self) -> dict[str, Any]:
        if self.install_state["status"] == "running":
            raise CodingError("pi のインストールが実行中です")
        npm = shutil.which("npm")
        if not npm:
            raise CodingError("npm が見つかりません。Node.js 22.19+ を導入してください "
                              "(pi のインストールに必要)")
        self.install_state = {"status": "running", "log": "",
                              "started_at": now(), "finished_at": None}
        self._install_task = asyncio.create_task(self._install_job(npm))
        return dict(self.install_state)

    async def _install_job(self, npm: str) -> None:
        lines: list[str] = []
        try:
            proc = await asyncio.create_subprocess_exec(
                npm, "install", "-g", "--ignore-scripts", PI_PKG,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT)
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                text = line.decode("utf-8", "replace").rstrip()
                lines.append(text)
                self.install_state["log"] = "\n".join(lines[-60:])
            rc = await proc.wait()
            self.install_state["status"] = "completed" if rc == 0 else "failed"
            if rc != 0:
                self.install_state["log"] += f"\n[npm exit {rc}]"
        except Exception as e:  # noqa: BLE001
            self.install_state["status"] = "failed"
            self.install_state["log"] += f"\n{type(e).__name__}: {e}"
        finally:
            self.install_state["finished_at"] = now()
            self._version_cache = None
            with contextlib.suppress(OSError):
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                self.log_path.write_text(self.install_state["log"], encoding="utf-8")


# ------------------------------------------------------------------ サンドボックス
# 2 バックエンド: bubblewrap (軽量・userns が許可されている環境) と Docker
# (userns が制限されている環境向け。pi 公式もコンテナ化を推奨)。
# 自動選択: bwrap が「実際に動く」なら bwrap、駄目なら docker、どちらも駄目なら
# サンドボックス ON の実行を拒否する (OFF 明示時のみ隔離なしで実行)。

SANDBOX_IMAGE_DEFAULT = "llm-launcher/coding-sandbox:1"   # python3 + curl + git + procps
SANDBOX_IMAGE_FALLBACK = "python:3.12-slim"               # 未ビルド時のフォールバック (python3 は在る)
CONTAINER_PREFIX = "llmcb-"
_probe_cache: dict[str, Any] = {}


def bwrap_available() -> bool:
    return shutil.which("bwrap") is not None


def bwrap_works() -> bool:
    """bwrap が実際に namespace を作れるか (Ubuntu 26.04 等は非特権 userns を
    AppArmor で制限しており、バイナリがあっても動かないことがある)。"""
    if not bwrap_available():
        return False
    if "bwrap" not in _probe_cache:
        try:
            r = subprocess.run(
                ["bwrap", "--ro-bind", "/usr", "/usr", "--dev", "/dev",
                 "--proc", "/proc", "true"],
                capture_output=True, timeout=10)
            _probe_cache["bwrap"] = r.returncode == 0
        except Exception:  # noqa: BLE001
            _probe_cache["bwrap"] = False
    return bool(_probe_cache["bwrap"])


def docker_available() -> bool:
    return shutil.which("docker") is not None


def docker_works() -> bool:
    if not docker_available():
        return False
    if "docker" not in _probe_cache:
        try:
            r = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                               capture_output=True, timeout=15)
            _probe_cache["docker"] = r.returncode == 0
        except Exception:  # noqa: BLE001
            _probe_cache["docker"] = False
    return bool(_probe_cache["docker"])


def sandbox_image(settings: dict[str, Any] | None = None) -> str:
    return str(((settings or {}).get("coding") or {}).get("sandbox_image")
               or "").strip() or SANDBOX_IMAGE_DEFAULT


def effective_sandbox_image(settings: dict[str, Any] | None = None) -> str:
    """実際に使うイメージ。既定 (coding-sandbox) が未ビルドなら python:3.12-slim へ
    フォールバックする (pi の mount はパッケージ単体なので python3 は消えない)。
    明示指定 (coding.sandbox_image) が無ければ従来どおり未取得 = 起動拒否 + hint。"""
    img = sandbox_image(settings)
    if docker_image_present(img):
        return img
    explicit = str(((settings or {}).get("coding") or {}).get("sandbox_image")
                   or "").strip()
    if not explicit and docker_image_present(SANDBOX_IMAGE_FALLBACK):
        return SANDBOX_IMAGE_FALLBACK
    return img


def docker_image_present(image: str) -> bool:
    key = f"image:{image}"
    if key not in _probe_cache:
        try:
            r = subprocess.run(["docker", "image", "inspect", image],
                               capture_output=True, timeout=15)
            _probe_cache[key] = r.returncode == 0
        except Exception:  # noqa: BLE001
            _probe_cache[key] = False
    return bool(_probe_cache[key])


def sandbox_backend(settings: dict[str, Any] | None = None) -> str:
    """使えるサンドバックエンドを自動選択 ("bwrap" | "docker" | "")。"""
    if bwrap_works():
        return "bwrap"
    if docker_works() and docker_image_present(effective_sandbox_image(settings)):
        return "docker"
    return ""


def sandbox_info(settings: dict[str, Any] | None = None) -> dict[str, Any]:
    backend = sandbox_backend(settings)
    img = effective_sandbox_image(settings)
    hint = ""
    if not backend:
        if docker_works() and not docker_image_present(img):
            hint = (f"./scripts/coding-sandbox-build.sh で {SANDBOX_IMAGE_DEFAULT} を"
                    f"ビルドするか docker pull {img}")
        elif bwrap_available() and not bwrap_works():
            hint = ("bwrap は userns 制限で動作しません。Docker を導入するか "
                    f"./scripts/coding-sandbox-build.sh で {SANDBOX_IMAGE_DEFAULT} を"
                    "ビルドしてください")
        else:
            hint = "sudo apt install bubblewrap / Docker のいずれかを導入してください"
    elif img == SANDBOX_IMAGE_FALLBACK:
        hint = (f"{SANDBOX_IMAGE_DEFAULT} 未ビルドのため {SANDBOX_IMAGE_FALLBACK} で実行中"
                " (curl / git は入りません)。./scripts/coding-sandbox-build.sh でビルドできます")
    return {"bwrap": bwrap_available(), "bwrap_ok": bwrap_works(),
            "docker": docker_available(), "docker_ok": docker_works(),
            "backend": backend, "image": img,
            "image_present": docker_image_present(img) if docker_works() else False,
            "hint": hint}


def _bind_args(src: Path, dst: Path, ro: bool) -> list[str]:
    """存在するパスだけ bind。シンボリックリンク (/bin → usr/bin 等) は symlink で再現。"""
    if src.is_symlink():
        return ["--symlink", os.readlink(src), str(dst)]
    if not src.exists():
        return []
    return ["--ro-bind" if ro else "--bind", str(src), str(dst)]


def sandbox_argv(run_dir: Path, cwd: Path, *, ro_binds: list[Path] | None = None) -> list[str]:
    """pi / 生成アプリを閉じ込める bwrap の argv (この後ろに実行コマンドを続ける)。

    - ホストのシステムディレクトリ (/usr /etc …) は読み取り専用で bind
    - run_dir だけ書き込み可 (workspace / pi-home / sessions / home は全部この中)
    - スキルフォルダ等は読み取り専用で追加 bind
    - PID / UTS / cgroup 名前空間を分離。--die-with-parent で launcher 終了時に道連れ
    - ネットワーク名前空間は共有 (127.0.0.1 のモデルサーバー / プレビューへ届くため)
    - HOME は run_dir 内を指す (本物の ~/.pi や ~/.ssh に触らせない)"""
    argv = ["bwrap", "--unshare-pid", "--unshare-uts", "--unshare-cgroup",
            "--die-with-parent", "--new-session", "--cap-drop", "ALL"]
    for d in ("/usr", "/etc", "/bin", "/sbin", "/lib", "/lib64", "/opt"):
        argv += _bind_args(Path(d), Path(d), ro=True)
    argv += ["--proc", "/proc", "--dev", "/dev",
             "--tmpfs", "/tmp", "--tmpfs", "/var/tmp", "--tmpfs", "/run"]
    argv += _bind_args(run_dir, run_dir, ro=False)
    for p in ro_binds or []:
        argv += _bind_args(p, p, ro=True)
    argv += ["--chdir", str(cwd)]
    return argv


def pi_runtime_mounts(pi_cmd: str) -> list[Path]:
    """docker に読み取り専用で渡す pi 実行環境のパス。

    pi.dev インストーラの standalone 配置 (~/.local/bin/pi/ 一式) はディレクトリごと。
    npm グローバル等は **パッケージ本体だけ** を bind する。/usr/local ごと bind すると
    イメージの /usr/local が上書きされ、python:3.12-slim の python3
    (/usr/local/bin/python3) が消えて「サンドボックスに Python が無い」になる
    (2026-11-24 のベンチで両モデルとも python3 を見つけられなかった実害)。
    node はホストバイナリをファイル mount する (bookworm glibc と互換)。
    ランチャ symlink は mount しない: ファイル mount だと cli.js がパッケージ外に
    単体配置され、ESM の相対 import (./chunks/...) が解決できなくなる。
    代わりに docker 側は解決済み実パス (パッケージ mount 内) を実行する。"""
    p = Path(pi_cmd).resolve()
    if p.parent.name == "pi" and (p.parent / "package.json").exists():
        return [p.parent]
    mounts: list[Path] = []
    pkg = p.parent
    while pkg != pkg.parent and not (pkg / "package.json").exists():
        pkg = pkg.parent
    mounts.append(pkg if (pkg / "package.json").exists() else p.parent)
    node = shutil.which("node")
    if node:
        np = Path(node)
        if not any(np == m or np.is_relative_to(m) for m in mounts if m.is_dir()):
            mounts.append(np)
    return mounts


def docker_argv(run_dir: Path, cwd: Path, *, ro_binds: list[Path] | None = None,
                env: dict[str, str] | None = None, image: str, name: str,
                pi_mounts: list[Path] | None = None, auto_remove: bool = True) -> list[str]:
    """Docker サンドボックスの argv (この後ろに実行コマンドを続ける)。

    - run_dir だけ rw ボリューム。スキル / pi 実行環境は ro
    - --network host で 127.0.0.1 のモデルサーバー / プレビューポートへ届く
    - --user で launcher と同じ uid (生成ファイルの所有者を保つ)
    - --init でシグナル転送 + ゾンビ回収。--rm で終了時自動削除
    - 名前は llmcb- 接頭辞で統一 (中断 / 起動時回復で docker rm -f するため)
    - auto_remove=False: --rm を付けない (終了後に State.OOMKilled を inspect して
      OOM 判定するため。呼び出し側が docker_rm で明示削除する)"""
    argv = ["docker", "run"]
    if auto_remove:
        argv.append("--rm")
    argv += ["--init", "--name", name,
             "--network", "host", "--user", f"{os.getuid()}:{os.getgid()}",
             "-v", f"{run_dir}:{run_dir}", "-w", str(cwd)]
    for p in (ro_binds or []) + (pi_mounts or []):
        if p.exists():
            argv += ["-v", f"{p}:{p}:ro"]
    for k, v in (env or {}).items():
        argv += ["-e", f"{k}={v}"]
    argv += [image]
    return argv


def docker_rm(name: str) -> None:
    """名前指定でコンテナを強制削除 (中断・回復用。失敗は握り潰す)。"""
    with contextlib.suppress(Exception):
        subprocess.run(["docker", "rm", "-f", name],
                       capture_output=True, timeout=30)


def docker_oom_killed(name: str) -> bool | None:
    """コンテナが OOM kill されたか (State.OOMKilled)。終了後・削除前に呼ぶ。
    コンテナが無い / inspect 失敗は None (判定不能)。"""
    try:
        r = subprocess.run(["docker", "inspect", "--format", "{{.State.OOMKilled}}", name],
                           capture_output=True, timeout=15)
        if r.returncode != 0:
            return None
        out = r.stdout.decode("utf-8", "replace").strip().lower()
        if out == "true":
            return True
        if out == "false":
            return False
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def docker_cleanup_stale() -> None:
    """launcher 再起動後に残った llmcb- コンテナを一掃する。"""
    if not docker_works():
        return
    with contextlib.suppress(Exception):
        r = subprocess.run(["docker", "ps", "-aq", "--filter", f"name={CONTAINER_PREFIX}"],
                           capture_output=True, timeout=15)
        ids = r.stdout.split()
        if ids:
            subprocess.run(["docker", "rm", "-f", *[i.decode() for i in ids]],
                           capture_output=True, timeout=60)


def sandbox_env(home: Path, pi_dir: Path, session_dir: Path) -> dict[str, str]:
    """サンドボックス内の pi に渡す環境 (本物の HOME / 認証情報を持ち込まない)。"""
    return {
        "PATH": "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
        "HOME": str(home),
        "PI_CODING_AGENT_DIR": str(pi_dir),
        "PI_CODING_AGENT_SESSION_DIR": str(session_dir),
        "PI_OFFLINE": "1",             # モデルカタログ等の自動ネットアクセスを止める
        "PI_SKIP_VERSION_CHECK": "1",
        "PI_TELEMETRY": "0",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
    }


# ------------------------------------------------------------------ workspace 走査 / ファイル参照


def safe_join(base: Path, rel: str) -> Path:
    """base の内側に収まるパスだけ返す (トラバーサル拒否)。"""
    rel = (rel or "").strip().lstrip("/")
    if not rel:
        return base
    p = (base / rel).resolve()
    base = base.resolve()
    if p != base and not p.is_relative_to(base):
        raise CodingError("ワークスペース外のパスは参照できません")
    return p


def scan_workspace(ws: Path) -> dict[str, Any]:
    count = total = 0
    for dirpath, dirnames, filenames in os.walk(ws):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for f in filenames:
            count += 1
            with contextlib.suppress(OSError):
                total += (Path(dirpath) / f).stat().st_size
            if count >= FILE_SCAN_MAX:
                return {"count": count, "bytes": total, "truncated": True}
    return {"count": count, "bytes": total, "truncated": False}


def file_tree(ws: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for dirpath, dirnames, filenames in os.walk(ws):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for f in sorted(filenames):
            p = Path(dirpath) / f
            try:
                size = p.stat().st_size
            except OSError:
                continue
            out.append({"path": str(p.relative_to(ws)), "size": size})
            if len(out) >= FILE_SCAN_MAX:
                return out
    return out


def guess_type(path: str) -> str:
    ctype, _ = mimetypes.guess_type(path)
    if path.endswith((".js", ".mjs")):
        ctype = "text/javascript"
    elif path.endswith(".md"):
        ctype = "text/markdown"
    return ctype or "application/octet-stream"


# ------------------------------------------------------------------ モデル能力の検出
# thinking は「モデルで設定できるものだけ」出すための単一の源。
# 判定材料: (1) サーバーが /v1/models で公開する effort 語彙 (あればその段階)、
# (2) プロファイルの argv に reasoning パーサが設定されているか
# (サーバーが reasoning_content を分離する = 思考対応の明示設定)、
# (3) モデル名が既知の思考ファミリーか。語彙が無ければテンプレート由来の
# ON/OFF が基本なので off/on の 2 値にする。

THINKING_NAME_RE = re.compile(
    r"qwen[34]|deepseek[-_]?r1|deepseek[-_]?v3|glm[-_]?4|inkling|gpt[-_]?oss", re.I)
QWEN_THINKING_RE = re.compile(r"qwen[34]", re.I)


def argv_flag(argv: list[str], name: str) -> str:
    """argv から --name <value> / --name=<value> の値を取る (無ければ "")。"""
    for i, tok in enumerate(argv):
        if tok == name and i + 1 < len(argv):
            return argv[i + 1]
        if tok.startswith(name + "="):
            return tok.split("=", 1)[1]
    return ""


def thinking_capability(argv: list[str], model_name: str,
                        efforts: list[str] | None = None,
                        default_effort: str | None = None) -> dict[str, Any]:
    """(プロファイル argv, モデル名, サーバー effort 語彙) → thinking 設定の出せる範囲。

    戻り値: {capable, qwen, levels, source}
      capable … 思考に対応しているか / qwen … enable_thinking 配線が必要か
      levels  … UI に出してよいレベル (off のみ / off+on / off+実 effort 段階)
      source  … 判定の根拠 (表示用)

    サーバーが /v1/models で effort 語彙を公開するなら、その段階をそのまま出す
    (Inkling-2 の none/minimal/low/medium/high/xhigh/max、Qwen3.8-Flash-Next の
    xhigh/medium/low)。語彙はサーバーがチェックポイントのテンプレートを probe した
    結果なのでファミリーを問わず権威。"none" は effort 専用モデルの off 歯車、
    Qwen は off が enable_thinking トグルなので語彙に "none" が無い — どちらでも
    off + 段階を出す。qwen フラグは配線 (enable_thinking の要否) だけを決める。"""
    parser = argv_flag(argv, "--reasoning-parser")
    reasoning = argv_flag(argv, "--reasoning")
    name_hit = bool(THINKING_NAME_RE.search(model_name or ""))
    qwen = bool(QWEN_THINKING_RE.search(model_name or "")) or "qwen3" in parser
    if efforts:
        levels = ["off"] + [e for e in efforts if e != "none"]
        return {"capable": True, "qwen": qwen, "levels": levels,
                "source": "サーバーの effort 語彙 (/v1/models)",
                "efforts": list(efforts), "default": default_effort}
    if parser:
        capable, source = True, "プロファイルの reasoning-parser"
    elif reasoning in ("on", "auto"):
        capable, source = True, "プロファイルの reasoning 設定"
    elif name_hit:
        capable, source = True, "モデル名 (思考ファミリー)"
    else:
        capable, source = False, ""
    return {"capable": capable, "qwen": qwen,
            "levels": ["off", "on"] if capable else ["off"],
            "source": source}


def model_efforts(base: str, auth: dict[str, str] | None = None) -> tuple[list[str], str | None]:
    """サーバーの /v1/models から (supported_reasoning_efforts, default_reasoning_effort)。
    未取得・非対応サーバーは ([], None)。"""
    try:
        req = urllib.request.Request(f"{base}/v1/models", headers=auth or {})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return [], None
    for it in (data.get("data") or []):
        if isinstance(it, dict):
            eff = it.get("supported_reasoning_efforts")
            if isinstance(eff, list) and eff:
                return [str(e) for e in eff], it.get("default_reasoning_effort")
    return [], None


def model_ids(base: str, auth: dict[str, str] | None = None) -> list[str]:
    """サーバーの /v1/models からモデル id 一覧を取得 (失敗は [])。"""
    try:
        req = urllib.request.Request(f"{base}/v1/models", headers=auth or {})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return []
    out = []
    for it in (data.get("data") or []):
        if isinstance(it, dict):
            mid = it.get("id") or it.get("model") or it.get("name")
            if mid:
                out.append(str(mid))
    return out


# ------------------------------------------------------------------ 外部 API ターゲット

def normalize_external_base(url: str) -> str:
    """外部 API の URL を「/v1 を付け足せる base」に正規化する。

    利用者がエンドポイントをそのまま貼る場合があるため、末尾の
    /v1/chat/completions・/chat/completions・/v1/models・/models・/v1 を落とす。
    https://api.openai.com/v1/chat/completions → https://api.openai.com"""
    u = (url or "").strip().rstrip("/")
    # 連鎖して落とす (…/v1/chat/completions → …/v1 → …)
    changed = True
    while changed:
        changed = False
        for suffix in ("/chat/completions", "/completions", "/models", "/v1"):
            if u.endswith(suffix):
                u = u[:-len(suffix)].rstrip("/")
                changed = True
    return u


# ------------------------------------------------------------------ コンテキスト長
# /v1/models がコンテキスト長を公開しない API (OpenAI / Anthropic 互換の多く) 向けの
# 既知モデル推定表。value は (正規表現, トークン数, 表示用ラベル)。
# 保守的に: 見つからなければ 128000 を既定にして「既定値」と明示する。
# コンテキスト長は API が公開しないことが多いため、公開カタログ models.dev を
# 正とする (プロバイダ別に実測値を持つ。手書きの推定表は値が誤りやすく廃止)。
# 取得は 24h キャッシュ (メモリ + ディスク)。オフライン時はディスク缓存→無ければ未取得。
_CONTEXT_KEYS = ("context_length", "context_window", "max_model_len", "max_context_tokens",
                 "max_input_tokens", "max_seq_len", "input_token_limit", "n_ctx_train",
                 "context", "max_tokens_total")

_MODELS_DEV_URL = "https://models.dev/api.json"
_CATALOG_TTL = 24 * 3600
_catalog_cache: dict[str, Any] = {"data": None, "ts": 0.0}

# base URL のホスト断片 → models.dev のプロバイダ ID (そのプロバイダの実測値を優先)
_PROVIDER_HINTS: list[tuple[str, str]] = [
    ("token-plan.cn-beijing.maas", "alibaba-token-plan-cn"),
    ("token-plan", "alibaba-token-plan"),
    ("dashscope-intl", "alibaba"),
    ("dashscope-us", "alibaba"),
    ("dashscope", "alibaba-cn"),
    ("api.openai.com", "openai"),
    ("api.anthropic.com", "anthropic"),
    ("generativelanguage", "google"),
    ("openrouter.ai", "openrouter"),
    ("api.deepseek.com", "deepseek"),
    ("bigmodel.cn", "zhipuai"),
    ("api.moonshot", "moonshot"),
    ("api.mistral", "mistral"),
    ("x.ai", "xai"),
    ("api.cohere", "cohere"),
    ("api.groq.com", "groq"),
    ("together", "together"),
    ("fireworks", "fireworks"),
    ("perplexity", "perplexity"),
    ("azure", "azure"),
]


def _catalog_path() -> Path:
    return Path.home() / ".cache" / "llm-launcher" / "models-dev.json"


def _load_models_catalog() -> dict[str, Any]:
    """models.dev カタログを返す (24h キャッシュ)。失敗時は {} (未取得扱い)。"""
    now = time.time()
    if _catalog_cache["data"] is not None and now - _catalog_cache["ts"] < _CATALOG_TTL:
        return _catalog_cache["data"]
    path = _catalog_path()
    # 期限内のディスクキャッシュ
    with contextlib.suppress(OSError, ValueError):
        if path.exists() and now - path.stat().st_mtime < _CATALOG_TTL:
            data = json.loads(path.read_text(encoding="utf-8"))
            _catalog_cache.update(data=data, ts=now)
            return data
    # 取得
    data: dict[str, Any] = {}
    with contextlib.suppress(OSError, ValueError, urllib.error.URLError):
        req = urllib.request.Request(_MODELS_DEV_URL, headers={"User-Agent": "llm-launcher"})
        with urllib.request.urlopen(req, timeout=25) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    if data:
        with contextlib.suppress(OSError):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data), encoding="utf-8")
        _catalog_cache.update(data=data, ts=now)
        return data
    # 取得失敗: 古いディスクキャッシュでもあれば使う (無ければ {})
    with contextlib.suppress(OSError, ValueError):
        data = json.loads(path.read_text(encoding="utf-8"))
    _catalog_cache.update(data=data, ts=now)
    return data


def _catalog_lookup(cat: dict[str, Any], name: str, hint: str) -> tuple[int, str]:
    """1 つのモデル名でカタログを引く (プロバイダ優先 / 最頻値)。"""
    values: list[int] = []
    hinted: int | None = None
    for pid, pd in cat.items():
        m = (pd.get("models") or {}).get(name)
        if not isinstance(m, dict):
            continue
        ctx = (m.get("limit") or {}).get("context")
        if isinstance(ctx, (int, float)) and ctx > 0:
            values.append(int(ctx))
            if pid == hint:
                hinted = int(ctx)
    if hinted:
        return hinted, f"models.dev カタログ ({hint})"
    if values:
        return max(set(values), key=values.count), "models.dev カタログ"
    return 0, ""


def _catalog_name_variants(model: str) -> list[str]:
    """プレビュー版 / 日付スナップショットを基底モデル名に落とした候補を返す。
    例: qwen4-max-preview → qwen4-max / qwen3.8-max-0902 → qwen3.8-max"""
    out = [model]
    if model.endswith("-preview"):
        out.append(model[:-len("-preview")])
    # 末尾の日付系サフィックス (-0902 / -2026-05-20 / -20260520 / -latest) を剥がす
    stripped = re.sub(r"-(?:\d{4}-\d{2}-\d{2}|\d{8}|\d{4}|latest)$", "", model)
    if stripped != model and stripped not in out:
        out.append(stripped)
    return out


def catalog_context(model: str, base: str = "") -> tuple[int, str]:
    """(コンテキスト長, 根拠ラベル) を返す。カタログに無ければ (0, "")。

    base URL からプロバイダを推定し、そのプロバイダの実測値を優先する。
    一致しなければ全プロバイダの最頻値を使う。exact 名が無ければプレビュー版 /
    日付スナップショットを基底モデル名に落として引く (qwen4-max-preview → qwen4-max)。"""
    cat = _load_models_catalog()
    if not cat:
        return 0, ""
    hint = next((pid for frag, pid in _PROVIDER_HINTS if frag in (base or "")), "")
    for i, name in enumerate(_catalog_name_variants(model)):
        ctx, label = _catalog_lookup(cat, name, hint)
        if ctx:
            if i > 0:
                label += f"・{name} の値を適用"
            return ctx, label
    return 0, ""


def mask_secret(key: str) -> str:
    """API キーの履歴保存用マスク (先頭 4 文字 + 末尾 2 文字だけ残す)。"""
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) <= 8:
        return k[:2] + "…"
    return k[:4] + "…" + k[-2:]


def external_probe(base: str, auth: dict[str, str] | None = None,
                   timeout: float = 15.0) -> dict[str, Any]:
    """外部 API の /v1/models を叩いて (ok, models, model_cards, error, status) を返す。
    接続テスト・起動待ち・モデル名/コンテキスト/thinking 語彙の自動取得に使う。
    model_cards はサーバーが公開するメタデータ (context_length / max_model_len /
    supported_reasoning_efforts 等。公開しない API は id のみ)。認証エラーは即失敗扱い。"""
    try:
        req = urllib.request.Request(f"{base}/v1/models", headers=auth or {})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        cards: list[dict[str, Any]] = []
        for it in (data.get("data") or []):
            if not isinstance(it, dict):
                continue
            mid = str(it.get("id") or it.get("model") or it.get("name") or "")
            if not mid:
                continue
            card: dict[str, Any] = {"id": mid}
            ctx = next((it[k] for k in _CONTEXT_KEYS
                        if isinstance(it.get(k), (int, float)) and it[k] > 0), None)
            if ctx is not None:
                card["context_length"] = int(ctx)
                card["context_source"] = "api"
            else:
                ctx2, label = catalog_context(mid, base)
                if ctx2:
                    card["context_length"] = ctx2
                    card["context_source"] = "catalog"
                    card["context_note"] = label
            eff = it.get("supported_reasoning_efforts")
            if isinstance(eff, list) and eff:
                card["supported_reasoning_efforts"] = [str(e) for e in eff]
                if it.get("default_reasoning_effort"):
                    card["default_reasoning_effort"] = str(it["default_reasoning_effort"])
            cards.append(card)
        # 一覧にメタデータが無い API は詳細エンドポイントも試す (OpenRouter 等)。
        # 最初の 1 件が空なら詳細エンドポイント非対応とみなして残りは叩かない
        # (一覧のみの API にモデル数分の無駄なリクエストを投げない)。
        detail_supported = True
        for card in cards:
            if card.get("context_length") and card.get("supported_reasoning_efforts"):
                continue
            if not detail_supported:
                break
            det = model_detail(base, auth, card["id"])
            if not det:
                detail_supported = False
                continue
            src = det.get("data") if isinstance(det.get("data"), dict) else det
            if not card.get("context_length"):
                ctx = next((src[k] for k in _CONTEXT_KEYS
                            if isinstance(src.get(k), (int, float)) and src[k] > 0), None)
                if ctx is not None:
                    card["context_length"] = int(ctx)
                    card["context_source"] = "api"
                    card.pop("context_note", None)
            if not card.get("supported_reasoning_efforts"):
                eff = src.get("supported_reasoning_efforts")
                if isinstance(eff, list) and eff:
                    card["supported_reasoning_efforts"] = [str(e) for e in eff]
        return {"ok": True, "models": [c["id"] for c in cards], "model_cards": cards,
                "error": "", "status": 200}
    except urllib.error.HTTPError as e:
        detail = ""
        with contextlib.suppress(Exception):
            detail = e.read().decode("utf-8", "replace")[:300]
        return {"ok": False, "models": [], "model_cards": [], "status": e.code,
                "error": f"HTTP {e.code}: {detail or e.reason}"}
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as e:
        return {"ok": False, "models": [], "model_cards": [], "status": 0, "error": str(e)}


# ------------------------------------------------------------------ 能力の実測 (外部 API)
# /v1/models は多くのクラウド API で「id の一覧」しか返さない (DashScope / Token Plan /
# OpenAI 等)。そこで実リクエストで語彙を測る:
#   1) 不正値 (probe) を 1 回送る。検証する API は 400 とともに許容値を列挙してくれる
#      (FreeToken: "reasoning_effort must be one of none, minimal, low, medium, high,
#      xhigh, max, off")。列挙が読めれば 1 リクエストで語彙が確定する。
#   2) 列挙が無ければ候補を 1 つずつ送って 200/4xx で判定する。
#   3) 不正値でも 200 が返る API はパラメータを無視する = 判定不能として正直に返す。

EFFORT_CANDIDATES = ("minimal", "low", "medium", "high", "xhigh", "max")
_PROBE_EFFORT = "llm-launcher-probe-invalid"
_EFFORT_TOKEN_RE = re.compile(r"\b(minimal|low|medium|high|xhigh|max|none|off)\b")


def _tiny_chat(base: str, auth: dict[str, str] | None, model: str,
               effort: str | None, timeout: float = 60.0) -> tuple[int, str]:
    """極小の chat completions を 1 回送り (status, error_text) を返す。
    200=受理 / 4xx=拒否。認証・経路エラーはそのまま返して呼び側が中断判断する。"""
    body: dict[str, Any] = {
        "model": model,
        "messages": [{"role": "user", "content": "hi"}],
        "max_tokens": 1, "temperature": 0, "stream": False,
    }
    if effort:
        body["reasoning_effort"] = effort
    req = urllib.request.Request(
        f"{base}/v1/chat/completions", data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", **(auth or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            r.read()
        return 200, ""
    except urllib.error.HTTPError as e:
        with contextlib.suppress(Exception):
            return e.code, e.read().decode("utf-8", "replace")[:600]
        return e.code, ""
    except (OSError, urllib.error.URLError) as e:
        return 0, str(e)[:300]


def _off_value(listed: set[str]) -> str | None:
    """思考を切る値。none があれば none、無ければ off (どちらも無ければ None)。"""
    return "none" if "none" in listed else ("off" if "off" in listed else None)


def external_capabilities(base: str, auth: dict[str, str] | None, model: str,
                          timeout: float = 60.0) -> dict[str, Any]:
    """実測で (efforts, validated, requests, note) を返す。

    validated=False は「API が reasoning_effort を検証しない」= 語彙を判定できない。
    efforts は受理された値 (off を含まない)。unknown=True は 401/404 等で測れなかった。"""
    status, err = _tiny_chat(base, auth, model, _PROBE_EFFORT, timeout)
    if status in (401, 403):
        return {"efforts": [], "validated": False, "unknown": True, "requests": 1,
                "note": f"認証エラー ({status}) のため実測できません"}
    if status == 404:
        return {"efforts": [], "validated": False, "unknown": True, "requests": 1,
                "note": "chat/completions が 404 — base URL を確認してください"}
    if status == 200:
        # 不正値を受け入れた = reasoning_effort を無視する API。語彙は判定不能
        return {"efforts": [], "validated": False, "unknown": False, "requests": 1,
                "note": "この API は reasoning_effort を検証しません (無効値も 200)。"
                        "語彙は自動判定できません"}
    # 400/422: エラー本文に許容値が並んでいれば 1 回で確定
    listed = {m for m in _EFFORT_TOKEN_RE.findall(err or "")}
    if len(listed) >= 2:
        efforts = [e for e in ("minimal", "low", "medium", "high", "xhigh", "max")
                   if e in listed]
        return {"efforts": efforts, "validated": True, "unknown": False, "requests": 1,
                "off_value": _off_value(listed),
                "note": "エラー応答の許容値一覧から取得"}
    # 列挙が無い: 候補を 1 つずつ実測 (none も送って off 可否を確かめる)
    accepted: list[str] = []
    off_value = None
    requests = 1
    for cand in (*EFFORT_CANDIDATES, "none"):
        st, _ = _tiny_chat(base, auth, model, cand, timeout)
        requests += 1
        if st == 200:
            if cand == "none":
                off_value = "none"
            else:
                accepted.append(cand)
        elif st in (401, 403, 429, 0):
            return {"efforts": accepted, "validated": True, "unknown": True,
                    "requests": requests, "off_value": off_value,
                    "note": f"実測中に {st or '接続'} エラー (途中結果)"}
    return {"efforts": accepted, "validated": True, "unknown": False, "requests": requests,
            "off_value": off_value, "note": "候補を 1 つずつ送って実測"}


def model_detail(base: str, auth: dict[str, str] | None, model: str,
                 timeout: float = 15.0) -> dict[str, Any]:
    """GET {base}/v1/models/{id} を試す (OpenRouter / LiteLLM 等はメタデータを返す)。
    失敗は {}。"""
    try:
        req = urllib.request.Request(f"{base}/v1/models/{urllib.parse.quote(model)}",
                                     headers=auth or {})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
        return data if isinstance(data, dict) else {}
    except (OSError, urllib.error.HTTPError, json.JSONDecodeError, UnicodeDecodeError):
        return {}


def saved_external_meta(settings: dict[str, Any], base: str,
                        model: str) -> dict[str, Any]:
    """settings.json の coding.external_models からこのモデルの確定値を引く。"""
    table = (settings.get("coding") or {}).get("external_models") or {}
    return dict(table.get(f"{base}|{model}") or {})


def apply_saved_meta(cards: list[dict[str, Any]],
                     saved: dict[str, dict[str, Any]], base: str) -> list[dict[str, Any]]:
    """ユーザーが確定した値 (context / efforts) を card に重ねる。
    /v1/models が何も公開しないクラウド API でも、一度確定すれば自動適用される。"""
    for card in cards:
        over = saved.get(f"{base}|{card['id']}") or {}
        if isinstance(over.get("context_length"), int) and over["context_length"] > 0:
            card["context_length"] = over["context_length"]
            card["context_source"] = "saved"
            card["context_note"] = "このモデルの保存値"
        if isinstance(over.get("efforts"), list) and over["efforts"]:
            card["supported_reasoning_efforts"] = [str(e) for e in over["efforts"]]
            card["efforts_source"] = "saved"
            if over.get("source"):
                card["efforts_note"] = over["source"]
        if over.get("off_value"):
            card["off_value"] = over["off_value"]
    return cards


# ------------------------------------------------------------------ 出力タイムライン
# pi の生 JSONL を「ハーネス GUI 形式」のタイムライン (items) に変換する増分パーサ。
# Claude Code / Codex / DSH のセッション表示と同じく、ユーザー依頼 → アシスタントの
# 思考・本文 → ツール呼び出し (引数 + 実行結果 + 成否) の順に並べ、実行中は
# 生成途中の部分メッセージと実行中ツールを live として返す。
# 旧来の messages (出力履歴) も同じパスで従来どおり組み立てる (後方互換)。


def _tx_text(content: Any) -> str:
    """message content (str / block 配列) からテキストだけを取り出す。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(str(b.get("text", "")) for b in content
                         if isinstance(b, dict) and b.get("type") == "text" and b.get("text"))
    return ""


def _tx_cap_result(text: str) -> tuple[str, int, int]:
    """ツール結果を冒頭 + 末尾に丸める。戻り値 = (表示用, 全文字数, 全行数)。"""
    size, lines = len(text), text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    limit = TX_RESULT_HEAD + TX_RESULT_TAIL
    if size <= limit:
        return text, size, lines
    mid = f"\n… ({size - limit:,} 文字 / {lines:,} 行中を省略) …\n"
    return text[:TX_RESULT_HEAD] + mid + text[-TX_RESULT_TAIL:], size, lines


def _tx_tool_size(t: dict[str, Any]) -> int:
    args = t.get("args")
    n = len(json.dumps(args, ensure_ascii=False).encode("utf-8")) if args is not None else 0
    return n + len(str(t.get("result") or "").encode("utf-8"))


def _tx_item_size(item: dict[str, Any]) -> int:
    k = item.get("kind")
    if k == "assistant":
        return (len(item.get("text", "").encode("utf-8"))
                + len(item.get("thinking", "").encode("utf-8"))
                + sum(_tx_tool_size(t) for t in item.get("tools") or []))
    if k == "tool":
        return _tx_tool_size(item.get("tool") or {})
    return len(str(item.get("text") or item.get("error") or "").encode("utf-8"))


class _TxParser:
    """pi JSONL の増分パーサ (1 つの rid × phase につき 1 インスタンス)。

    ファイルは追記専用なので offset 以降だけ読んで前回の状態に継ぎ足す。
    items は総量が TRANSCRIPT_MAX_BYTES を超えたら古いものから捨める
    (ライブ閲覧では最新的活动が最重要)。messages は従来どおり先頭を残す。"""

    def __init__(self) -> None:
        self.offset = 0                 # ファイル読み取り済みバイト位置
        self.pending = b""              # 行末が来ていない途中バイト (次回読み取りに足す)
        self.ino: int | None = None     # ファイル取り違え検出
        self.live = False               # True = pi ループが直接 feed 中 (REST はファイルを読まない)
        self.items: list[dict[str, Any]] = []
        self.item_bytes = 0
        self.dropped = 0                # 予算超過で捨てた古い item 数
        self.messages: list[dict[str, Any]] = []   # 旧形式 (後方互換)
        self.total = 0
        self.truncated = False
        self.budget = TRANSCRIPT_MAX_BYTES
        self.pending_msg: dict[str, Any] | None = None   # 生成途中のアシスタント応答
        self.tools_by_id: dict[str, dict[str, Any]] = {}
        self._stream_tool: dict[str, Any] | None = None  # 引数をストリーム中のツール

    # ------------------------------------------------------------ 取り込み

    def feed(self, line: bytes) -> None:
        if not line.strip():
            return
        try:
            ev = json.loads(line.decode("utf-8", "replace"))
        except json.JSONDecodeError:
            return
        if isinstance(ev, dict):
            self._event(ev)

    def _new_partial(self) -> dict[str, Any]:
        pm = {"thinking": "", "text": "", "tools": []}
        self.pending_msg = pm
        return pm

    def _register(self, entry: dict[str, Any]) -> None:
        if entry.get("id"):
            self.tools_by_id[entry["id"]] = entry

    def _append(self, item: dict[str, Any]) -> None:
        item["_sz"] = _tx_item_size(item)
        self.items.append(item)
        self.item_bytes += item["_sz"]
        self._trim()

    def _trim(self) -> None:
        while self.item_bytes > TRANSCRIPT_MAX_BYTES and len(self.items) > 1:
            old = self.items.pop(0)
            self.item_bytes -= old.get("_sz", 0)
            self.dropped += 1
            for t in old.get("tools") or ([old["tool"]] if old.get("kind") == "tool" else []):
                self.tools_by_id.pop(t.get("id") or "", None)
                t.pop("result", None)      # 表示から外れた結果はメモリも解放
                t.pop("args", None)

    def _touch(self, entry: dict[str, Any]) -> None:
        """ツール更新で item のサイズが変わったら予算を再チェック。"""
        item = entry.get("_item")
        if item is not None:
            new = _tx_item_size(item)
            self.item_bytes += new - item.get("_sz", 0)
            item["_sz"] = new
            self._trim()

    @staticmethod
    def _brief(args: Any) -> str:
        if not isinstance(args, dict):
            return ""
        for k in ("command", "file_path", "path", "pattern", "query", "url"):
            v = args.get(k)
            if isinstance(v, str) and v:
                return v[:200]
        return ""

    def _cap_args(self, args: Any) -> Any:
        if args is None:
            return None
        s = json.dumps(args, ensure_ascii=False)
        if len(s.encode("utf-8")) <= TX_ARGS_MAX:
            return args
        return {"_truncated": True, "size": len(s), "preview": s[:2000]}

    def _event(self, ev: dict[str, Any]) -> None:
        t = ev.get("type")
        if t == "message_start":
            if (ev.get("message") or {}).get("role") == "assistant":
                self._new_partial()
        elif t == "message_update":
            ae = ev.get("assistantMessageEvent") or {}
            at = ae.get("type")
            if at not in ("thinking_delta", "text_delta", "toolcall_start",
                          "toolcall_delta", "toolcall_end"):
                return
            pm = self.pending_msg or self._new_partial()
            if at in ("thinking_delta", "text_delta"):
                key = "thinking" if at == "thinking_delta" else "text"
                room = TX_TEXT_MAX - len(pm[key])
                if room > 0:
                    pm[key] += str(ae.get("delta") or "")[:room]
            elif at == "toolcall_delta":
                # 生成中の引数 JSON 断片を蓄積 (ライブ表示用)
                entry = self._stream_tool
                if entry is not None:
                    cur = entry.get("args_raw") or ""
                    room = TX_ARGS_MAX - len(cur)
                    if room > 0:
                        entry["args_raw"] = cur + str(ae.get("delta") or "")[:room]
            elif at == "toolcall_start":
                entry = {"id": str(ae.get("id") or ""), "name": str(ae.get("toolName") or ""),
                         "args": None, "args_raw": "", "status": "streaming"}
                pm["tools"].append(entry)
                self._register(entry)
                self._stream_tool = entry
            elif at == "toolcall_end":
                tc = ae.get("toolCall") or {}
                cid = str(tc.get("id") or ae.get("id") or "")
                entry = self.tools_by_id.get(cid)
                if entry is None:
                    entry = {"id": cid, "name": str(tc.get("name") or ""), "status": "queued"}
                    pm["tools"].append(entry)
                    self._register(entry)
                entry["name"] = str(tc.get("name") or entry.get("name") or "")
                entry["args"] = self._cap_args(tc.get("arguments"))
                entry["brief"] = self._brief(tc.get("arguments"))
                entry.pop("args_raw", None)      # 確定済み: 生断片は不要 (メモリ解放)
                if entry.get("status") == "streaming":
                    entry["status"] = "queued"
                if self._stream_tool is entry:
                    self._stream_tool = None
        elif t == "message_end":
            msg = ev.get("message") or {}
            role = msg.get("role")
            if role == "user":
                self._append({"kind": "user", "text": _tx_text(msg.get("content"))[:TX_TEXT_MAX],
                              "ts": msg.get("timestamp")})
            elif role == "assistant":
                self.pending_msg = None
                self._stream_tool = None
                self._assistant_end(msg)
        elif t == "tool_execution_start":
            cid = str(ev.get("toolCallId") or "")
            entry = self.tools_by_id.get(cid)
            if entry is None:
                entry = {"id": cid, "name": str(ev.get("toolName") or ""), "status": "running"}
                self._register(entry)
                self._append({"kind": "tool", "tool": entry})
                entry["_item"] = self.items[-1]
            args = ev.get("args")
            entry["name"] = str(ev.get("toolName") or entry.get("name") or "")
            entry["args"] = self._cap_args(args)
            entry["brief"] = self._brief(args) or entry.get("brief") or ""
            entry["status"] = "running"
            entry["started_at"] = time.time()
            entry["_t0"] = time.monotonic()
            self._touch(entry)
        elif t == "tool_execution_update":
            entry = self.tools_by_id.get(str(ev.get("toolCallId") or ""))
            if entry is not None:
                text = _tx_text((ev.get("partialResult") or {}).get("content"))
                if text:
                    entry["result"], entry["result_size"], entry["result_lines"] = _tx_cap_result(text)
                    self._touch(entry)
        elif t == "tool_execution_end":
            cid = str(ev.get("toolCallId") or "")
            entry = self.tools_by_id.get(cid)
            if entry is None:
                entry = {"id": cid, "name": str(ev.get("toolName") or "")}
                self._register(entry)
                self._append({"kind": "tool", "tool": entry})
                entry["_item"] = self.items[-1]
            res = ev.get("result") or {}
            text = _tx_text(res.get("content") if isinstance(res, dict) else None)
            entry["result"], entry["result_size"], entry["result_lines"] = _tx_cap_result(text)
            entry["is_error"] = bool(ev.get("isError"))
            entry["status"] = "error" if entry["is_error"] else "done"
            t0 = entry.pop("_t0", None)
            entry["secs"] = round(time.monotonic() - t0, 2) if t0 is not None else None
            self._touch(entry)
        elif t == "turn_end":
            # 実時刻 (message / toolResult の timestamp) でツール所要を確定する。
            # 過去履歴の一括解析でも実行中と同じ正確な秒数になる。
            base_ts = (ev.get("message") or {}).get("timestamp")
            for tr in ev.get("toolResults") or []:
                if not isinstance(tr, dict):
                    continue
                entry = self.tools_by_id.get(str(tr.get("toolCallId") or ""))
                if entry is None:
                    continue
                if base_ts:
                    entry["started_at"] = base_ts / 1000.0
                if tr.get("timestamp"):
                    entry["ended_at"] = tr["timestamp"] / 1000.0
                if entry.get("started_at") and entry.get("ended_at"):
                    entry["secs"] = round(max(0.0, entry["ended_at"] - entry["started_at"]), 2)
        elif t == "auto_retry_start":
            self._append({"kind": "retry", "attempt": ev.get("attempt"),
                          "error": str(ev.get("errorMessage") or "")[:500]})

    def _assistant_end(self, msg: dict[str, Any]) -> None:
        """確定アシスタント応答: items へタイムライン項目 + messages へ旧形式。"""
        texts: list[str] = []
        thinking: list[str] = []
        tools: list[dict[str, Any]] = []
        legacy_tools: list[dict[str, Any]] = []
        content = msg.get("content")
        if isinstance(content, str):
            texts = [content]
        elif isinstance(content, list):
            for b in content:
                if not isinstance(b, dict):
                    continue
                bt = b.get("type")
                if bt == "text" and b.get("text"):
                    texts.append(str(b["text"]))
                elif bt == "thinking" and b.get("thinking"):
                    thinking.append(str(b["thinking"]))
                elif bt == "toolCall":
                    cid = str(b.get("id") or "")
                    entry = self.tools_by_id.get(cid)
                    if entry is None:
                        entry = {"id": cid, "name": str(b.get("name") or ""), "status": "queued"}
                        self._register(entry)
                    entry["name"] = str(b.get("name") or entry.get("name") or "")
                    entry["args"] = self._cap_args(b.get("arguments"))
                    entry["brief"] = self._brief(b.get("arguments")) or entry.get("brief") or ""
                    if entry.get("status") == "streaming":
                        entry["status"] = "queued"
                    tools.append(entry)
                    legacy_tools.append({"name": str(b.get("name") or ""),
                                         "args": b.get("arguments")})
        usage = msg.get("usage") or {}
        item = {"kind": "assistant", "ts": msg.get("timestamp"),
                "text": "\n".join(texts)[:TX_TEXT_MAX],
                "thinking": "\n".join(thinking)[:TX_TEXT_MAX],
                "tools": tools,
                "tokens_in": int(usage.get("input") or 0),
                "tokens_out": int(usage.get("output") or 0),
                "stop_reason": str(msg.get("stopReason") or ""),
                "error": str(msg.get("errorMessage") or "")}
        self._append(item)
        for entry in tools:
            entry["_item"] = item
        # ---- 旧形式 messages (既存 API / テストとの互換: 先頭を残す予算方式)
        self.total += 1
        m: dict[str, Any] = {
            "i": self.total, "ts": msg.get("timestamp"),
            "text": "\n".join(texts), "thinking": "\n".join(thinking),
            "tools": legacy_tools,
            "tokens_in": int(usage.get("input") or 0),
            "tokens_out": int(usage.get("output") or 0),
            "stop_reason": str(msg.get("stopReason") or ""),
            "error": str(msg.get("errorMessage") or ""),
        }
        size = (len(m["text"].encode("utf-8")) + len(m["thinking"].encode("utf-8"))
                + sum(len(json.dumps(t["args"], ensure_ascii=False).encode("utf-8"))
                      for t in legacy_tools))
        if size <= self.budget:
            self.budget -= size
            self.messages.append(m)
        else:
            self.truncated = True
            if not self.messages:      # 先頭 1 件が巨大でも冒頭だけは見せる
                m["text"] = m["text"].encode("utf-8")[:TRANSCRIPT_MAX_BYTES].decode("utf-8", "ignore")
                m["thinking"] = ""
                m["tools"] = []
                m["clipped"] = True
                self.messages.append(m)
                self.budget = 0

    # ------------------------------------------------------------ 出力

    @staticmethod
    def _clean_tool(t: dict[str, Any]) -> dict[str, Any]:
        return {k: v for k, v in t.items()
                if not k.startswith("_")
                and (k != "args_raw" or t.get("status") == "streaming")}

    def _clean_item(self, it: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for k, v in it.items():
            if k.startswith("_"):
                continue
            if k == "tools":
                out[k] = [self._clean_tool(t) for t in v]
            elif k == "tool":
                out[k] = self._clean_tool(v)
            else:
                out[k] = v
        return out

    def snapshot(self, phase: str) -> dict[str, Any]:
        pm = self.pending_msg
        partial = None
        if pm is not None:
            partial = {"thinking": pm["thinking"], "text": pm["text"],
                       "tools": [self._clean_tool(t) for t in pm["tools"]]}
        running = [t.get("name") or "?" for t in self.tools_by_id.values()
                   if t.get("status") == "running"]
        return {"phase": phase, "messages": self.messages, "total": self.total,
                "truncated": self.truncated, "missing": False,
                "items": [self._clean_item(it) for it in self.items],
                "dropped": self.dropped,
                "live": {"generating": pm is not None, "partial": partial,
                         "running_tools": running}}


# ------------------------------------------------------------------ マネージャー


class CodingManager:
    """コーディングベンチマークの実行・履歴・プレビュー管理。"""

    def __init__(self, root: Path, store: JsonStore, profiles_store: JsonStore,
                 manager: Any, assets: CodingAssets, pi: PiTool):
        self.root = root
        self.store = store
        self.profiles = profiles_store
        self.manager = manager          # ProcessManager
        self.assets = assets
        self.pi = pi
        self.exclusive: Any = None      # bench.ExclusiveLock (attach_exclusive で共有)
        self.active_id: str | None = None
        self._tasks: dict[str, asyncio.Task] = {}
        self._cancel: set[str] = set()
        self._dead: set[str] = set()
        self._last_save: dict[str, float] = {}
        self._previews: dict[str, dict[str, Any]] = {}   # rid -> {proc, port, mode, ...}
        # 外部 API キーは履歴 (runs.json) に残さず実行中だけメモリで持つ
        self._ext_keys: dict[str, str] = {}
        # 出力タイムラインの増分パーサキャッシュ ((rid, phase) -> _TxParser)。
        # ライブ閲覧は 2.5 秒ごとに全文を読み直す代わりに追記分だけ消化する。
        self._tx_cache: OrderedDict[tuple[str, str], _TxParser] = OrderedDict()
        self._tx_lock = threading.Lock()
        # SSE ライブ配信: rid -> {subs: asyncio.Queue の集合, delta 合流バッファ}
        self._streams: dict[str, dict[str, Any]] = {}

    def attach_exclusive(self, lock: Any) -> None:
        """ベンチ / キャリブレーションと同じ実走排他ロックを共有する。"""
        self.exclusive = lock

    @property
    def exclusive_owner(self) -> str:
        return self.exclusive.owner if self.exclusive else ""

    # ------------------------------------------------------------ lifecycle

    def on_startup(self) -> list[str]:
        """launcher 再起動で死んだ実行中ジョブを lost に回復 (calibrate と同じ)。"""
        lost: list[str] = []
        changed = False
        for r in self.store.load():
            if r.get("status") in ("queued", "running"):
                r["status"] = "lost"
                r["error"] = (r.get("error") or "") + " / launcher の再起動で中断されました"
                r["finished_at"] = r.get("finished_at") or now()
                lost.append(r["id"])
                changed = True
            if r.get("preview"):
                r["preview"] = None     # die-with-parent で既に死んでいる
                changed = True
        if changed:
            self.store.save()
        docker_cleanup_stale()
        return lost

    async def shutdown(self) -> None:
        for rid in list(self._tasks):
            self._cancel.add(rid)
            self._tasks[rid].cancel()
        for rid in list(self._previews):
            with contextlib.suppress(Exception):
                await self.preview_stop(rid)

    # ------------------------------------------------------------ runs CRUD

    def list_runs(self) -> list[dict[str, Any]]:
        return sorted(self.store.load(), key=lambda r: r.get("created_at") or 0, reverse=True)

    def get(self, rid: str) -> dict[str, Any] | None:
        return next((r for r in self.store.load() if r.get("id") == rid), None)

    def run_dir(self, rid: str) -> Path:
        return self.assets.runs_dir / rid

    async def start(self, profile: dict[str, Any] | None, params: dict[str, Any],
                    backend_name: str) -> dict[str, Any]:
        """profile=None + params["external"] で外部 API ターゲットの実行。
        外部実行は GPU を使わないため実走排他ロックを取らない (ベンチ / キャリブと共存可)。"""
        ext = params.get("external")
        if self.active_id:
            raise CodingError("他のコーディングベンチマークが実行中です。完了を待つか取り消してください")
        if not ext and self.exclusive is not None and not self.exclusive.acquire(
                f"coding:{(profile or {}).get('id', '')}"):
            raise CodingError("ベンチマーク / キャリブレーションが実行中です。完了を待つか中断してください"
                             " (同じ GPU を使うため同時に実走できません)")
        if params.get("sandbox", True):
            backend = sandbox_backend(self.pi.settings.load())
            if not backend:
                not ext and self.exclusive and self.exclusive.release()
                info = sandbox_info(self.pi.settings.load())
                raise CodingError(
                    "サンドボックス (bubblewrap / Docker) が使えません。"
                    + (f" 対処: {info['hint']}" if info["hint"] else "")
                    + " / サンドボックス OFF でも実行できます")
        if not self.pi.available():
            not ext and self.exclusive and self.exclusive.release()
            raise CodingError("pi が見つかりません。コーディングベンチ画面の「pi をインストール」を押すか、"
                              "npm install -g --ignore-scripts " + PI_PKG + " を実行してください")
        if ext:
            label = ext.get("name") or ext.get("model") or ext.get("base_url", "external")
            default_name = f"{label} {time.strftime('%m/%d %H:%M')}"
        else:
            default_name = f"{(profile or {}).get('name', '')} {time.strftime('%m/%d %H:%M')}"
        name = str(params.get("name") or "").strip() or default_name
        run = {
            "id": new_id("cb"),
            "name": name[:120],
            "created_at": now(),
            "started_at": None,
            "finished_at": None,
            "status": "queued",
            "error": "",
            "profile_id": (profile or {}).get("id", ""),
            "profile_name": (profile or {}).get("name", "") or (ext or {}).get("name", ""),
            "backend": (profile or {}).get("backend", "") or "external",
            "backend_name": backend_name,
            "model": params.get("model") or (ext or {}).get("model", ""),
            "session_id": None,
            "port": None,
            "auto_started": False,
            "stopped_after": False,
            "stop_error": "",
            "params": params,
            "progress": {"phase": "queued", "turns": 0, "tool_calls": 0, "tool_errors": 0,
                         "last_tool": "", "gen_avg": None,
                         "tokens_in": 0, "tokens_out": 0, "elapsed": 0, "text": ""},
            "phases": {},
            "files": {"count": 0, "bytes": 0},
            "preview": None,
        }
        if ext:
            run["external"] = {"base_url": ext.get("base_url", ""),
                               "model": ext.get("model", ""),
                               "name": ext.get("name", ""),
                               "api_key": mask_secret(ext.get("api_key", ""))}
            self._ext_keys[run["id"]] = ext.get("api_key", "")
            params["external"] = {**ext, "api_key": mask_secret(ext.get("api_key", ""))}
        try:
            self.store.mutate(lambda lst: lst.append(run))
            self._trim()
            self.active_id = run["id"]
            self._tasks[run["id"]] = asyncio.create_task(self._job(run, profile, params))
        except BaseException:
            not ext and self.exclusive and self.exclusive.release()
            self._ext_keys.pop(run["id"], None)
            raise
        return run

    def cancel(self, rid: str) -> None:
        run = self.get(rid)
        if not run:
            raise KeyError(rid)
        if run.get("status") not in ("queued", "running"):
            raise CodingError("この実行は取り消せません (完了済み)")
        self._cancel.add(rid)

    def delete(self, rid: str) -> None:
        run = self.get(rid)
        if not run:
            raise KeyError(rid)
        if run.get("status") in ("queued", "running"):
            raise CodingError("実行中のベンチマークは削除できません")
        if self.preview_info(rid):
            raise CodingError("プレビューが起動中です。停止してから削除してください")

        def _d(lst: list) -> None:
            lst[:] = [r for r in lst if r.get("id") != rid]
        self._dead.add(rid)
        self._last_save.pop(rid, None)
        self._tx_evict(rid)
        self.store.mutate(_d)
        shutil.rmtree(self.run_dir(rid), ignore_errors=True)

    def clear_all(self) -> int:
        removed: list[str] = []

        def _c(lst: list) -> None:
            keep: list = []
            for r in lst:
                rid = r.get("id")
                if (r.get("status") in ("queued", "running") or rid == self.active_id
                        or self.preview_info(rid)):
                    keep.append(r)
                else:
                    removed.append(rid)
            lst[:] = keep
            self._dead.update(removed)
            for rid in removed:
                self._last_save.pop(rid, None)
        self.store.mutate(_c)
        for rid in removed:
            self._tx_evict(rid)
            if not self.preview_info(rid):
                shutil.rmtree(self.run_dir(rid), ignore_errors=True)
        return len(removed)

    def _trim(self) -> None:
        def _t(lst: list) -> None:
            if len(lst) > MAX_RUNS:
                keep = {r["id"] for r in sorted(lst, key=lambda r: r.get("created_at") or 0,
                                                reverse=True)[:MAX_RUNS]}
                keep |= {r["id"] for r in lst if r.get("status") in ("queued", "running")}
                gone = [r["id"] for r in lst if r["id"] not in keep and r["id"] not in self._previews]
                lst[:] = [r for r in lst if r["id"] in keep or r["id"] in self._previews]
                self._dead.update(gone)
                for rid in gone:
                    self._last_save.pop(rid, None)
                    shutil.rmtree(self.run_dir(rid), ignore_errors=True)
        self.store.mutate(_t)

    def _save(self, run: dict[str, Any], force: bool = False) -> None:
        rid = run["id"]
        if rid in self._dead:
            return
        t = time.monotonic()
        if not force and t - self._last_save.get(rid, 0) < SAVE_THROTTLE:
            return
        self._last_save[rid] = t

        def _patch(lst: list) -> None:
            for i, r in enumerate(lst):
                if r.get("id") == rid:
                    lst[i] = run
                    return
        self.store.mutate(_patch)

    # ------------------------------------------------------------ job

    async def _job(self, run: dict[str, Any], profile: dict[str, Any],
                   params: dict[str, Any]) -> None:
        try:
            await self._run(run, profile, params)
            run["status"] = "cancelled" if run["id"] in self._cancel else "completed"
        except _Cancelled:
            run["status"] = "cancelled"
        except asyncio.CancelledError:
            run["status"] = "cancelled"
        except CodingError as e:
            run["status"] = "failed"
            run["error"] = str(e)
        except Exception as e:  # noqa: BLE001
            run["status"] = "failed"
            run["error"] = f"{type(e).__name__}: {e}"
        finally:
            run["finished_at"] = now()
            run["progress"]["phase"] = "done"
            self._save(run, force=True)
            self.active_id = None
            self._cancel.discard(run["id"])
            self._tasks.pop(run["id"], None)
            self._publish(run["id"], {"t": "status", "status": run["status"],
                                      "error": run.get("error") or "",
                                      "warning": run.get("warning") or ""})
            if not run.get("external"):
                self.exclusive and self.exclusive.release()
            if run.get("external"):
                self._ext_keys.pop(run["id"], None)
                self._scrub_pi_home(self.run_dir(run["id"]))
            if ((params.get("stop_after") or run.get("status") in ("failed", "cancelled"))
                    and run.get("auto_started") and run.get("session_id")
                    and not run.get("stopped_after")):
                try:
                    await self.manager.stop(run["session_id"])
                    run["stopped_after"] = True
                except Exception as e:  # noqa: BLE001
                    run["stop_error"] = f"{type(e).__name__}: {e}"
                self._save(run, force=True)

    async def _run(self, run: dict[str, Any], profile: dict[str, Any] | None,
                   params: dict[str, Any]) -> None:
        run["started_at"] = now()
        run["status"] = "running"
        self._save(run, force=True)
        ext = params.get("external")
        if ext:
            # 外部 API ターゲット: ローカルセッション不要。/v1/models が応答するまで待つ
            base = ext.get("base_url", "")
            key = self._ext_keys.get(run["id"], "")
            auth = {"Authorization": f"Bearer {key}"} if key else {}
            run["progress"]["phase"] = "waiting"
            self._save(run, force=True)
            self._stream_phase(run, "waiting")
            await self._wait_ready_external(run, base, auth, int(params["ready_timeout"]))
            model = ext.get("model") or params.get("model") or await self._resolve_model(base, auth)
            if not model:
                raise CodingError("外部 API からモデル名を解決できません (/v1/models が空です)。"
                                  "モデル名を明示指定してください")
            # effort 語彙を公開する外部サーバー (FreeToken 等) は語彙配線に使う。
            # 公開しない API (DashScope / Token Plan 等) は実測保存値を使う。
            efforts, _ = await asyncio.to_thread(model_efforts, base, auth)
            if not efforts:
                saved = saved_external_meta(self.pi.settings.load(), base, model)
                efforts = [str(e) for e in (saved.get("efforts") or [])]
                if saved.get("off_value") == "none" and "none" not in efforts:
                    efforts.append("none")   # off を確実に切る配線に進める
        else:
            sess = await self._resolve_session(run, profile, params)
            port = sess.get("port")
            if not port:
                raise CodingError("このセッションはポートを解決できていません "
                                  "(プロファイルの port 設定を確認してください)")
            base = f"http://127.0.0.1:{port}"
            auth = {"Authorization": f"Bearer {api_key_from_argv(sess.get('argv') or [])}"} \
                if api_key_from_argv(sess.get("argv") or []) else {}
            run["port"] = port
            run["progress"]["phase"] = "waiting"
            self._save(run, force=True)
            self._stream_phase(run, "waiting")
            await self._wait_ready(run, base, sess.get("health_path") or "/health",
                                   int(params["ready_timeout"]), sess["id"], auth)
            model = params.get("model") or await self._resolve_model(base, auth)
            if not model:
                raise CodingError("サーバーからモデル名を解決できません (/v1/models が空です)。"
                                  "モデル名を明示指定してください")
            key = api_key_from_argv(sess.get("argv") or [])
            efforts, _ = await asyncio.to_thread(model_efforts, base, auth)
        run["model"] = model
        rd = self.run_dir(run["id"])
        ws = rd / "workspace"
        ws.mkdir(parents=True, exist_ok=True)
        (rd / "home").mkdir(exist_ok=True)
        (rd / "sessions").mkdir(exist_ok=True)
        (rd / "logs").mkdir(exist_ok=True)
        self._prepare_pi_home(rd, base, model, key, params, efforts, external=bool(ext))
        # 選択された AGENTS.md を workspace にコピー (pi が cwd から自動発見する)
        agents_src = Path(params["agents_path"])
        shutil.copyfile(agents_src, ws / "AGENTS.md")
        skill_dirs = self._skill_dirs(Path(params["skills_dir"]))
        t_start = time.monotonic()
        for phase in ("backend", "frontend"):
            self._check_cancel(run)
            prompt = str(params.get(f"{phase}_prompt") or "").strip()
            if not prompt:
                raise CodingError(f"{phase} プロンプトが空です")
            run["progress"]["phase"] = phase
            run["progress"]["turns"] = 0
            run["progress"]["tool_calls"] = 0
            run["progress"]["last_tool"] = ""
            run["progress"]["text"] = ""
            self._save(run, force=True)
            self._stream_phase(run, phase)
            stats = await self._run_pi(run, phase, prompt, rd, ws, skill_dirs, params, t_start)
            run["phases"][phase] = stats
            self._save(run, force=True)
        run["progress"]["phase"] = "scanning"
        self._stream_phase(run, "scanning")
        run["files"] = await asyncio.to_thread(scan_workspace, ws)
        # 結果の正直な注記: 実装ファイルが無い / ツール引数エラーが多い / 長さ上限打ち切り
        warns: list[str] = []
        generated = [f for f in file_tree(ws) if f["path"] != "AGENTS.md"]
        if not generated:
            warns.append("実装ファイルが生成されませんでした (モデルがツールを正しく使えなかった可能性)")
        terr = sum(int((run["phases"].get(ph) or {}).get("tool_errors") or 0)
                   for ph in ("backend", "frontend"))
        if terr:
            warns.append(f"ツール引数の検証エラー {terr} 回 (空の引数など)")
        if any((run["phases"].get(ph) or {}).get("stop_reason") == "length"
               for ph in ("backend", "frontend")):
            warns.append("出力トークン上限 (max_tokens) で打ち切られたターンがあります")
        run["warning"] = " / ".join(warns)
        self._save(run, force=True)

    async def _resolve_session(self, run: dict[str, Any], profile: dict[str, Any],
                               params: dict[str, Any]) -> dict[str, Any]:
        stopping = next((s for s in self.manager.sessions.values()
                         if s["profile_id"] == profile["id"] and s["status"] == "stopping"), None)
        if stopping:
            raise CodingError("サーバーが停止中です。少し待ってから再実行してください")
        live = next((s for s in self.manager.sessions.values()
                     if s["profile_id"] == profile["id"] and s["status"] in ("running", "starting")),
                    None)
        if not live:
            if not params.get("auto_start", True):
                raise CodingError("プロファイルが起動していません。起動タブでスタートするか、"
                                  "「起動済みでない場合は自動起動」を ON にしてください")
            run["progress"]["phase"] = "launching"
            self._save(run, force=True)
            self._stream_phase(run, "launching")
            try:
                live = await self.manager.start(profile, via=VIA_CODING)
                run["auto_started"] = True
                run["session_id"] = live["id"]
            except Exception as e:  # noqa: BLE001 — MemoryGuardError 等も理由ごと出す
                raise CodingError(f"サーバーの起動に失敗しました: {e}") from e
        run["session_id"] = live["id"]
        return live

    async def _wait_ready(self, run: dict[str, Any], base: str, health: str,
                          timeout: int, sid: str, auth: dict[str, str]) -> None:
        from .bench import _health_ok
        t0 = time.monotonic()
        while True:
            self._check_cancel(run)
            s = self.manager.sessions.get(sid)
            if s and s.get("status") not in ("running", "starting"):
                raise CodingError("サーバーが起動途中で終了しました。サーバータブのログを確認してください")
            if await asyncio.to_thread(_health_ok, f"{base}{health}", auth):
                return
            if time.monotonic() - t0 > timeout:
                raise CodingError(f"{timeout}s 経ってもサーバーが health に応答しません。"
                                  "サーバータブのログを確認してください")
            await asyncio.sleep(1.5)

    async def _resolve_model(self, base: str, auth: dict[str, str]) -> str:
        from .bench import _first_model
        for _ in range(3):
            mid = await asyncio.to_thread(_first_model, base, auth)
            if mid:
                return mid
            await asyncio.sleep(1.0)
        return ""

    async def _wait_ready_external(self, run: dict[str, Any], base: str,
                                   auth: dict[str, str], timeout: int) -> None:
        """外部 API の /v1/models が 200 を返すまで待つ。認証エラー (401/403) は即失敗。"""
        t0 = time.monotonic()
        while True:
            self._check_cancel(run)
            probe = await asyncio.to_thread(external_probe, base, auth, 15.0)
            if probe["ok"]:
                return
            if probe["status"] in (401, 403):
                raise CodingError(f"外部 API の認証に失敗しました: {probe['error']}")
            if time.monotonic() - t0 > timeout:
                raise CodingError(f"{timeout}s 経っても外部 API が応答しません: {probe['error']}")
            await asyncio.sleep(2.0)

    def _scrub_pi_home(self, rd: Path) -> None:
        """外部 API 実行後、pi の models.json から実キーを消す (実行中だけ必要)。"""
        p = rd / "pi-home" / "models.json"
        try:
            cfg = json.loads(p.read_text(encoding="utf-8"))
            for prov in (cfg.get("providers") or {}).values():
                if isinstance(prov, dict) and prov.get("apiKey") not in ("", "local", None):
                    prov["apiKey"] = "(removed-after-run)"
            p.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass

    def _prepare_pi_home(self, rd: Path, base: str, model: str, key: str,
                         params: dict[str, Any], efforts: list[str] | None = None,
                         external: bool = False) -> None:
        """pi の models.json: launcher が起動したサーバーを OpenAI 互換プロバイダとして登録。

        Qwen3 系は enable_thinking の ON/OFF が実体なので、thinkingFormat を
        qwen-chat-template に固定し、off で enable_thinking=false が送られるようにする
        (テンプレート既定の thinking ON を確実に切る)。レベルは off/high のみ提示。

        effort 語彙を公開する Qwen (Qwen3.8-Flash-Next の xhigh/medium/low) は
        トグルと段階が共存する: qwen-chat-template は enable_thinking しか送れない
        ため chat-template に替え、chat_template_kwargs で enable_thinking と
        reasoning_effort の両方を送る (off は enable_thinking=false かつ
        reasoning_effort を omit — テンプレート既定の xhigh が漏れないように)。

        effort 語彙 ("none" 含む) を公開する非 Qwen モデル (Inkling-2) は pi 既定の
        reasoning_effort 配線を使う: thinkingLevelMap.off を "none" に割り当て、
        off でも reasoning=True にして pi が reasoning_effort="none" を送るようにする
        (テンプレート既定の effort 0.9 を確実に切る)。

        外部 API (external=True): サーバーが effort 語彙を公開するならローカルと同じ
        語彙配線を使う (off を enable_thinking=false / "none" で確実に切る)。
        語彙の無い外部 API (OpenAI 等) は OpenAI 標準の reasoning_effort 配線のみ
        (chat_template_kwargs は送らない。off は reasoning=False で何も送らない —
        "none" は OpenAI が拒否するため)。"""
        pi_home = rd / "pi-home"
        pi_home.mkdir(exist_ok=True)
        thinking = str(params.get("thinking") or "off")
        qwen_name = bool(QWEN_THINKING_RE.search(model or ""))
        qwen = qwen_name and not external
        effort_wired = bool(efforts) and "none" in efforts and not qwen_name
        # 外部でも effort 語彙を公開するサーバー (FreeToken 等) は語彙配線を使う
        # (off を確実に切る: Qwen は enable_thinking=false、none 語彙は "none" 送信)
        ext_wired = external and bool(efforts) and (qwen_name or "none" in efforts)
        ctx = int((params.get("external") or {}).get("context_window") or 128000) \
            if external else 128000
        entry: dict[str, Any] = {
            "id": model,
            "name": model,
            "reasoning": True if (qwen or effort_wired or ext_wired) else thinking != "off",
            "input": ["text"],
            "contextWindow": ctx,
            # 思考 ON では thinking が出力枠を食う。8192 固定だと thinking=max で
            # 思考だけで枠を使い切り length 打ち切り → ツール呼び出しの無いターンで
            # pi が終了し、ファイルが 1 つも生成されない (2026-11-24 Inkling 実測)。
            # 思考時はエンジンの既定 max_output_tokens (32768) まで枠を広げる。
            "maxTokens": 8192 if thinking == "off" else 32768,
            "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0},
        }
        if qwen_name and efforts:
            # 語彙はサーバー probe 済み (例: xhigh/medium/low)。pi の extended
            # レベル (xhigh/max) は明示 map が無いと unsupported 扱いなので、
            # 語彙の名前は全部明示する。high は旧 "on" の読み替え先として
            # 語彙に無ければ最大段階 (xhigh) へ繋ぐ (サーバーの量子化と同じ)。
            level_map: dict[str, Any] = {
                name: name for name in efforts
                if name in ("minimal", "low", "medium", "high", "xhigh", "max")}
            for name in ("minimal", "low", "medium", "high", "xhigh", "max"):
                level_map.setdefault(name, None)
            if level_map["high"] is None and level_map["xhigh"] is not None:
                level_map["high"] = "xhigh"
            entry["compat"] = {
                "thinkingFormat": "chat-template",
                "chatTemplateKwargs": {
                    "enable_thinking": {"$var": "thinking.enabled"},
                    "preserve_thinking": True,
                    "reasoning_effort": {"$var": "thinking.effort", "omitWhenOff": True},
                },
            }
            entry["thinkingLevelMap"] = level_map
        elif qwen:
            entry["compat"] = {"thinkingFormat": "qwen-chat-template"}
            entry["thinkingLevelMap"] = {"minimal": None, "low": None, "medium": None}
        elif effort_wired:
            level_map: dict[str, Any] = {"off": "none"}
            for name in efforts:
                if name in ("minimal", "low", "medium", "high", "xhigh", "max"):
                    level_map[name] = name
            # supportsDeveloperRole=False: pi は reasoning=True だと系統プロンプトを
            # developer ロールで送るが、Inkling-2 のテンプレートは system しか知らず
            # 400 (Unknown message role: developer) になるため system に固定する
            entry["compat"] = {"supportsReasoningEffort": True, "supportsDeveloperRole": False}
            entry["thinkingLevelMap"] = level_map
        elif external and efforts and "none" in efforts:
            # 外部だが "none" 含む語彙を公開するサーバー (Inkling 系等):
            # off でも reasoning_effort="none" を送ってテンプレート既定を切る
            level_map = {"off": "none"}
            for name in efforts:
                if name in ("minimal", "low", "medium", "high", "xhigh", "max"):
                    level_map[name] = name
            entry["compat"] = {"supportsReasoningEffort": True, "supportsDeveloperRole": False}
            entry["thinkingLevelMap"] = level_map
        elif external:
            # 語彙の無い外部 API (OpenAI 等): OpenAI 標準 reasoning_effort のみ。
            # off は reasoning=False で何も送らない ("none" は OpenAI が拒否する)
            entry["compat"] = {"supportsReasoningEffort": True, "supportsDeveloperRole": False}
            entry["thinkingLevelMap"] = {
                name: name for name in ("minimal", "low", "medium", "high", "xhigh", "max")}
        cfg = {
            "providers": {
                PI_PROVIDER: {
                    "name": "External API" if external else "LLM Launcher",
                    "baseUrl": f"{base}/v1",
                    "api": "openai-completions",
                    "apiKey": key or "local",
                    "authHeader": True,
                    "models": [entry],
                },
            },
        }
        out = pi_home / "models.json"
        out.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        if external:
            out.chmod(0o600)   # 実キーを含むため所有者のみ (実行後に _scrub_pi_home で消去)

    def _skill_dirs(self, folder: Path) -> list[Path]:
        """--skill に渡すディレクトリ列挙 (SKILL.md を持つものだけ)。"""
        if (folder / "SKILL.md").is_file():
            return [folder]
        out = [p.parent for p in sorted(folder.rglob("SKILL.md"))
               if not any(part in SKIP_DIRS for part in p.parts)]
        return out[:100]

    def _pi_argv(self, run: dict[str, Any], phase: str, prompt: str, rd: Path,
                 ws: Path, skill_dirs: list[Path], params: dict[str, Any]
                 ) -> tuple[list[str], dict[str, str], str]:
        """(実行 argv, CLI に渡す環境, docker コンテナ名 or "") を組み立てる。

        DSH 風ツール拡張 (dsh-tools.ts) があれば -e で明示ロードし、read / edit /
        write / grep / glob を拡張版に差し替える (--no-extensions は自動発見だけを
        止め、明示 -e は有効)。無いときは pi 組み込みツールにフォールバック。"""
        pi_cmd = self.pi.command()
        ext = self.assets.extension_path
        use_ext = ext.is_file()
        tools = "read,bash,edit,write,grep,glob" if use_ext \
            else "read,bash,edit,write,grep,find,ls"
        inner = [pi_cmd, "--mode", "json",
                 "--model", f"{PI_PROVIDER}/{run['model']}",
                 "--thinking", str(params.get("thinking") or "off"),
                 "--tools", tools,
                 "--no-skills", "--no-extensions",
                 "--no-prompt-templates", "--no-themes", "--approve",
                 "--session-dir", str(rd / "sessions"),
                 "--name", run["name"]]
        # backend は新規セッションを id 指定なしで作る。--session-id を渡すと pi が
        # 既存セッションを見つけられず "No project session found with id 'coding';
        # creating a new session with that id." を毎回 stderr に出すため (2026-11-24)。
        # frontend は --continue で backend のセッションを継続 (同一 cwd / session-dir)。
        if phase == "frontend":
            inner += ["--continue"]
        if use_ext:
            inner += ["--extension", str(ext)]
        for d in skill_dirs:
            inner += ["--skill", str(d)]
        # プロンプトは argv に直接載せず @file 経由で渡す。argv に本文があると、
        # モデルが発する `pkill -f 'backend/server.py'` 等が pi 自身のコマンドライン
        # (プロンプトを含む) にマッチして自滅する (exit 143 / SIGTERM) ため。
        # ファイル名は backend / server 等のタスク語彙を避ける (広い pkill にもマッチしない)。
        prompt_file = rd / "home" / "prompt.txt"
        prompt_file.parent.mkdir(parents=True, exist_ok=True)
        prompt_file.write_text(prompt, encoding="utf-8")
        inner += ["--", f"@{prompt_file}"]
        env = sandbox_env(rd / "home", rd / "pi-home", rd / "sessions")
        ro_binds = skill_dirs + [Path(params["agents_path"])]
        if use_ext:
            ro_binds.append(ext)
        if not params.get("sandbox", True):
            return inner, env, ""
        backend = sandbox_backend(self.pi.settings.load())
        if backend == "docker":
            name = f"{CONTAINER_PREFIX}{run['id']}-{phase}"
            # ランチャ symlink (/usr/local/bin/pi 等) はコンテナに無い。パッケージ
            # mount 内の解決済み実パスを実行する (ESM 相対 import はパッケージ構造が要る)
            inner = [str(Path(pi_cmd).resolve()), *inner[1:]]
            argv = docker_argv(rd, ws, ro_binds=ro_binds, env=env,
                               image=effective_sandbox_image(self.pi.settings.load()), name=name,
                               pi_mounts=pi_runtime_mounts(pi_cmd), auto_remove=False) + inner
            return argv, dict(os.environ), name
        # bwrap (動くことは start() で確認済み)
        return sandbox_argv(rd, ws, ro_binds=ro_binds) + inner, env, ""

    async def _run_pi(self, run: dict[str, Any], phase: str, prompt: str, rd: Path,
                      ws: Path, skill_dirs: list[Path], params: dict[str, Any],
                      t_start: float) -> dict[str, Any]:
        argv, env, container = self._pi_argv(run, phase, prompt, rd, ws, skill_dirs, params)
        logs = rd / "logs"
        raw_path = logs / f"{phase}.jsonl"
        digest_path = logs / f"{phase}.log"
        err_path = logs / f"{phase}.stderr"
        stats: dict[str, Any] = {"status": "running", "started_at": now(), "finished_at": None,
                                 "secs": 0.0, "exit_code": None, "turns": 0, "tool_calls": 0,
                                 "tool_errors": 0, "stop_reason": "",
                                 "tokens_in": 0, "tokens_out": 0, "error": "",
                                 # ターン別時間計測の積算 (平均は finalize で算出)
                                 "turn_secs_sum": 0.0, "turn_n": 0,
                                 "gen_secs_sum": 0.0, "gen_n": 0,
                                 "ttft_sum": 0.0, "ttft_n": 0}
        run["phases"][phase] = stats
        timeout = float(params.get("phase_timeout", 1800))
        t0 = time.monotonic()
        # OOM 判定用: docker は終了後 State.OOMKilled / それ以外は cgroup oom_kill 増分
        oom0 = None if container else await asyncio.to_thread(oom.cgroup_oom_kills)
        proc = await asyncio.create_subprocess_exec(
            *argv, cwd=str(ws), env=env,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
            start_new_session=True, limit=32 * 1024 * 1024)
        raw_fh = open(raw_path, "wb")
        digest_fh = open(digest_path, "w", encoding="utf-8")
        err_fh = open(err_path, "wb")

        async def pump_err() -> None:
            assert proc.stderr is not None
            while True:
                chunk = await proc.stderr.read(65536)
                if not chunk:
                    break
                err_fh.write(chunk)
                err_fh.flush()

        err_task = asyncio.create_task(pump_err())
        deadline = t0 + timeout
        oom_flag: bool | None = None
        try:
            assert proc.stdout is not None
            while True:
                if run["id"] in self._cancel:
                    raise _Cancelled()
                if time.monotonic() > deadline:
                    raise CodingError(f"pi ({phase}) が {int(timeout)}s でタイムアウトしました")
                try:
                    line = await asyncio.wait_for(proc.stdout.readline(), timeout=1.0)
                except asyncio.TimeoutError:
                    run["progress"]["elapsed"] = round(time.monotonic() - t_start, 1)
                    self._save(run)
                    # 待機中も delta を吐き切り、カウンタを 1 秒間隔で配信する
                    self._stream_flush(run["id"], phase)
                    self._publish(run["id"], {"t": "progress", "phase": phase,
                                              "progress": run["progress"]})
                    continue
                if not line:
                    break
                raw_fh.write(line)
                raw_fh.flush()
                try:
                    ev = json.loads(line.decode("utf-8", "replace"))
                except json.JSONDecodeError:
                    continue
                self._consume_event(run, phase, ev, digest_fh, stats)
                self._stream_consume(run, phase, ev, line)
                run["progress"]["elapsed"] = round(time.monotonic() - t_start, 1)
                self._save(run)
            rc = await asyncio.wait_for(proc.wait(), timeout=30)
            # docker は --rm 無しなので削除前に OOM フラグを取得できる
            oom_flag = await asyncio.to_thread(docker_oom_killed, container) if container else None
        except (_Cancelled, CodingError):
            await self._kill_proc(proc, container)
            stats["status"] = "cancelled" if run["id"] in self._cancel else "failed"
            stats["error"] = "タイムアウト" if run["id"] not in self._cancel else ""
            raise
        except asyncio.CancelledError:
            await self._kill_proc(proc, container)
            raise
        finally:
            err_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await err_task
            for fh in (raw_fh, digest_fh, err_fh):
                with contextlib.suppress(OSError):
                    fh.close()
            stats["finished_at"] = now()
            stats["secs"] = round(time.monotonic() - t0, 2)
            stats["exit_code"] = proc.returncode
            # ターン別時間の平均を確定 (一時キーは畳む)
            tn, gn, fn = stats.pop("turn_n", 0), stats.pop("gen_n", 0), stats.pop("ttft_n", 0)
            ts, gs, fs = stats.pop("turn_secs_sum", 0.0), stats.pop("gen_secs_sum", 0.0), stats.pop("ttft_sum", 0.0)
            stats["turn_n"], stats["gen_n"], stats["ttft_n"] = tn, gn, fn
            stats["turn_secs_sum"], stats["gen_secs_sum"], stats["ttft_sum"] = \
                round(ts, 3), round(gs, 3), round(fs, 3)
            stats["turn_secs_avg"] = round(ts / tn, 3) if tn else None
            stats["gen_secs_avg"] = round(gs / gn, 3) if gn else None
            stats["ttft_avg"] = round(fs / fn, 3) if fn else None
            stats["decode_tps"] = round(stats["tokens_out"] / gs, 2) if gs > 0 else None
            for k in ("_turn_t0", "_msg_t0", "_msg_first"):
                stats.pop(k, None)
            # --rm 無しのため明示削除 (中断 / タイムアウトは _kill_proc が削除済み・二重は無害)
            if container:
                await asyncio.to_thread(docker_rm, container)
            self._save(run, force=True)
            # ライブパーサを確定状態に (以降 REST はファイル追記分だけ読む)
            with self._tx_lock:
                p = self._tx_cache.get((run["id"], phase))
                if p is not None:
                    p.live = False
            self._stream_flush(run["id"], phase)
            self._publish(run["id"], {"t": "progress", "phase": phase,
                                      "progress": run["progress"]})
        if rc != 0:
            err_tail = ""
            with contextlib.suppress(OSError):
                err_tail = err_path.read_text("utf-8", "replace")[-600:]
            stats["status"] = "failed"
            # SIGKILL (137 / -9) のとき OOM か外部 kill かを区別する
            sigkill = rc in (137, -9)
            if container:
                is_oom = oom_flag is True       # docker State.OOMKilled (確定情報)
            else:
                cur = await asyncio.to_thread(oom.cgroup_oom_kills)
                delta = None if (oom0 is None or cur is None) else cur - oom0
                is_oom = bool(delta and delta > 0)
            stats["oom_suspect"] = bool(sigkill and is_oom)
            if sigkill and is_oom:
                stats["error"] = f"pi exit {rc} (OOM)"
                msg = (f"pi ({phase}) はメモリ不足 (OOM kill) で強制終了しました (exit {rc})。"
                       "サンドボックス / モデルのメモリ使用量を見直してください")
            elif sigkill:
                stats["error"] = f"pi exit {rc} (SIGKILL)"
                msg = (f"pi ({phase}) が外部から強制終了されました (exit {rc} / SIGKILL)。"
                       "OOM (メモリ不足) ではありません。コンテナの強制削除 (docker rm -f 等) "
                       "や中断操作が考えられます")
            else:
                stats["error"] = f"pi exit {rc}"
                msg = f"pi ({phase}) が exit {rc} で終了しました。"
            raise CodingError(f"{msg}{' ' + err_tail.strip() if err_tail.strip() else ''}")
        stats["status"] = "completed"
        return stats

    def _consume_event(self, run: dict[str, Any], phase: str, ev: dict[str, Any],
                       digest_fh: Any, stats: dict[str, Any]) -> None:
        """pi の JSONL イベントをライブ進捗 + ダイジェストログに反映する。"""
        t = ev.get("type")
        prog = run["progress"]
        if t == "turn_start":
            stats["turns"] += 1
            prog["turns"] = stats["turns"]
            stats["_turn_t0"] = time.monotonic()
        elif t == "turn_end":
            t0 = stats.pop("_turn_t0", None)
            if t0 is not None:
                stats["turn_secs_sum"] += time.monotonic() - t0
                stats["turn_n"] += 1
        elif t == "message_start":
            if (ev.get("message") or {}).get("role") == "assistant":
                stats["_msg_t0"] = time.monotonic()
                stats["_msg_first"] = None
        elif t == "tool_execution_start":
            stats["tool_calls"] += 1
            prog["tool_calls"] = stats["tool_calls"]
            tool = str(ev.get("toolName") or "")
            prog["last_tool"] = tool
            args = ev.get("args") or {}
            brief = str(args.get("command") or args.get("path") or args.get("pattern")
                        or args.get("file_path") or "")[:160]
            digest_fh.write(f"[tool] {tool}: {brief}\n")
            digest_fh.flush()
        elif t == "tool_execution_end":
            if ev.get("isError"):
                stats["tool_errors"] = stats.get("tool_errors", 0) + 1
                prog["tool_errors"] = stats["tool_errors"]
                res = ev.get("result") or {}
                parts = res.get("content") if isinstance(res, dict) else None
                msg = ""
                if isinstance(parts, list):
                    msg = " ".join(str(b.get("text", "")) for b in parts
                                   if isinstance(b, dict))[:160]
                digest_fh.write(f"[tool-error] {ev.get('toolName')}: {msg}\n")
                digest_fh.flush()
        elif t == "message_update":
            # 最初の delta 到着 = TTFT (アシスタント応答の生成開始まで)
            if stats.get("_msg_t0") is not None and stats.get("_msg_first") is None:
                stats["_msg_first"] = time.monotonic()
            # 進行中レスポンスの暫定 usage (確定値は message_end で積む)
            usage = ev.get("usage") or {}
            if isinstance(usage, dict):
                prog["tokens_in"] = stats["tokens_in"] + int(usage.get("input") or 0)
                prog["tokens_out"] = stats["tokens_out"] + int(usage.get("output") or 0)
        elif t == "message_end":
            msg = ev.get("message") or {}
            if msg.get("role") == "assistant":
                mt0 = stats.pop("_msg_t0", None)
                if mt0 is not None:
                    stats["gen_secs_sum"] += time.monotonic() - mt0
                    stats["gen_n"] += 1
                    first = stats.pop("_msg_first", None)
                    if first is not None:
                        stats["ttft_sum"] += first - mt0
                        stats["ttft_n"] += 1
                    prog["gen_avg"] = round(stats["gen_secs_sum"] / stats["gen_n"], 2)
                if msg.get("stopReason"):
                    stats["stop_reason"] = str(msg["stopReason"])
                usage = msg.get("usage") or {}
                if isinstance(usage, dict) and usage:
                    stats["tokens_in"] += int(usage.get("input") or 0)
                    stats["tokens_out"] += int(usage.get("output") or 0)
                    prog["tokens_in"] = stats["tokens_in"]
                    prog["tokens_out"] = stats["tokens_out"]
                content = msg.get("content")
                texts: list[str] = []
                if isinstance(content, str):
                    texts = [content]
                elif isinstance(content, list):
                    texts = [b.get("text", "") for b in content
                             if isinstance(b, dict) and b.get("type") == "text"]
                text = "\n".join(x for x in texts if x).strip()
                if text:
                    prog["text"] = text[-300:]
                    digest_fh.write(f"[assistant] {text[:2000]}\n")
                    digest_fh.flush()
        elif t == "auto_retry_start":
            digest_fh.write(f"[retry] attempt {ev.get('attempt')}: "
                            f"{str(ev.get('errorMessage') or '')[:200]}\n")
            digest_fh.flush()

    async def _kill_proc(self, proc: asyncio.subprocess.Process,
                         container: str = "") -> None:
        """プロセスグループごと止める (bwrap --die-with-parent で内側も道連れ)。
        docker は CLI を止めてもコンテナが残るため名前指定で強制削除する。"""
        if container:
            await asyncio.to_thread(docker_rm, container)
        if proc.returncode is not None:
            return
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except asyncio.TimeoutError:
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(proc.wait(), timeout=5)

    def _check_cancel(self, run: dict[str, Any]) -> None:
        if run["id"] in self._cancel:
            raise _Cancelled()

    # ------------------------------------------------------------ preview (ビューアー用)

    def preview_info(self, rid: str) -> dict[str, Any] | None:
        p = self._previews.get(rid)
        if not p:
            return None
        proc = p["proc"]
        if proc.returncode is not None:
            return None
        return {"port": p["port"], "mode": p["mode"], "command": p["command"],
                "started_at": p["started_at"], "pid": proc.pid}

    def detect_preview(self, ws: Path) -> dict[str, Any]:
        """生成アプリの起動方法を決める: python エントリ → app / 無ければ静的配信。"""
        for rel in PREVIEW_CANDIDATES:
            if (ws / rel).is_file():
                return {"mode": "app", "entry": rel}
        for rel in ("frontend/index.html", "index.html"):
            if (ws / rel).is_file():
                return {"mode": "static", "root": str(Path(rel).parent)}
        raise CodingError("プレビューできる実装が見つかりません "
                          "(backend/server.py 等のエントリも frontend/index.html も無い)")

    async def preview_start(self, rid: str, command: str = "") -> dict[str, Any]:
        run = self.get(rid)
        if not run:
            raise KeyError(rid)
        if run.get("status") in ("queued", "running"):
            raise CodingError("実行中のベンチマークはプレビューできません (完了を待ってください)")
        if rid in self._previews and self._previews[rid]["proc"].returncode is None:
            return self.preview_info(rid) or {}
        ws = self.run_dir(rid) / "workspace"
        if not ws.is_dir():
            raise CodingError("ワークスペースが見つかりません (削除された実行かもしれません)")
        det = self.detect_preview(ws)
        if det["mode"] == "static" and not command:
            run["preview"] = {"mode": "static", "root": det["root"], "port": None,
                              "started_at": now()}
            self._save(run, force=True)
            return run["preview"]
        # app モード: 空きポートを確保してサンドボックス内で起動
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        rd = self.run_dir(rid)
        settings = self.pi.settings.load()
        want_sandbox = bool(run.get("params", {}).get("sandbox", True))
        backend = sandbox_backend(settings) if want_sandbox else ""
        if want_sandbox and not backend:
            raise CodingError("サンドボックス (bwrap / docker) が利用できないためプレビューを起動できません。"
                              "Docker / bwrap の状態を確認してください")
        container = ""
        if backend == "docker":
            # コンテナ内の python3 (PATH 上) を使う。生成アプリは標準ライブラリのみ前提
            python = "python3"
        else:
            python = shutil.which("python3") or "/usr/bin/python3"
        if command:
            cmd_argv = ["sh", "-c", command]
            cmd_str = command
        else:
            cmd_argv = [python, det["entry"]]
            cmd_str = f"python3 {det['entry']}"
        env = sandbox_env(rd / "home", rd / "pi-home", rd / "sessions")
        env = {**env, "PORT": str(port), "PYTHONUNBUFFERED": "1"}
        if backend == "docker":
            container = f"{CONTAINER_PREFIX}pv-{rid}"
            docker_rm(container)                      # 前回の残骸があれば消す
            argv = docker_argv(rd, ws, env=env, image=effective_sandbox_image(settings),
                               name=container) + cmd_argv
            cli_env = dict(os.environ)
        elif backend == "bwrap":
            argv = sandbox_argv(rd, ws) + cmd_argv
            cli_env = env
        else:
            argv = cmd_argv
            cli_env = {k: os.environ[k] for k in ("PATH", "HOME", "LANG") if k in os.environ}
            cli_env = {**cli_env, "PORT": str(port), "PYTHONUNBUFFERED": "1"}
        (rd / "logs").mkdir(parents=True, exist_ok=True)
        log_fh = open(rd / "logs" / "preview.log", "ab")
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, cwd=str(ws), env=cli_env,
                stdout=log_fh, stderr=asyncio.subprocess.STDOUT,
                start_new_session=True)
        finally:
            log_fh.close()
        self._previews[rid] = {"proc": proc, "port": port, "mode": "app",
                               "command": cmd_str, "started_at": now(),
                               "container": container}
        # 起動待ち: 何らかの HTTP 応答が返れば OK (404 でもサーバーは生きている)
        import urllib.error
        import urllib.request
        t0 = time.monotonic()
        ready = False
        while time.monotonic() - t0 < PREVIEW_READY_TIMEOUT:
            if proc.returncode is not None:
                tail = ""
                with contextlib.suppress(OSError):
                    tail = (rd / "logs" / "preview.log").read_text("utf-8", "replace")[-500:]
                self._previews.pop(rid, None)
                raise CodingError(f"プレビューアプリが起動直後に終了しました (exit {proc.returncode})。"
                                  f"{' ' + tail.strip() if tail.strip() else ''}")
            try:
                req = urllib.request.Request(f"http://127.0.0.1:{port}/")
                await asyncio.to_thread(urllib.request.urlopen, req, timeout=1.5)
                ready = True
                break
            except urllib.error.HTTPError:
                ready = True
                break
            except OSError:
                await asyncio.sleep(0.4)
        if not ready:
            await self._kill_proc(proc, container)
            self._previews.pop(rid, None)
            raise CodingError(f"プレビューアプリが {int(PREVIEW_READY_TIMEOUT)}s 以内に応答しません。"
                              "logs/preview.log を確認してください")
        run["preview"] = {"mode": "app", "port": port, "command": cmd_str,
                          "started_at": now(), "pid": proc.pid}
        self._save(run, force=True)
        return run["preview"]

    async def preview_stop(self, rid: str) -> None:
        p = self._previews.pop(rid, None)
        if p:
            await self._kill_proc(p["proc"], p.get("container", ""))
        run = self.get(rid)
        if run and run.get("preview"):
            run["preview"] = None
            self._save(run, force=True)

    # ------------------------------------------------------------ files / log

    def files(self, rid: str) -> list[dict[str, Any]]:
        ws = self.run_dir(rid) / "workspace"
        if not ws.is_dir():
            raise CodingError("ワークスペースが見つかりません")
        return file_tree(ws)

    def read_file(self, rid: str, rel: str) -> dict[str, Any]:
        ws = self.run_dir(rid) / "workspace"
        p = safe_join(ws, rel)
        if not p.is_file():
            raise CodingError("ファイルが見つかりません: " + rel)
        size = p.stat().st_size
        with open(p, "rb") as fh:
            raw = fh.read(FILE_READ_MAX + 1)
        truncated = len(raw) > FILE_READ_MAX
        raw = raw[:FILE_READ_MAX]
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise CodingError("テキストとして読めないファイルです (バイナリ)")
        return {"path": rel, "text": text, "size": size, "truncated": truncated}

    def log_tail(self, rid: str, phase: str) -> dict[str, Any]:
        if phase not in ("backend", "frontend", "preview"):
            raise CodingError("phase は backend / frontend / preview です")
        logs = self.run_dir(rid) / "logs"

        def tail(p: Path) -> str:
            try:
                with open(p, "rb") as fh:
                    fh.seek(0, os.SEEK_END)
                    size = fh.tell()
                    fh.seek(max(0, size - LOG_TAIL_MAX))
                    return fh.read().decode("utf-8", "replace")
            except OSError:
                return ""
        return {"phase": phase, "log": tail(logs / f"{phase}.log"),
                "stderr": tail(logs / f"{phase}.stderr"),
                "preview": tail(logs / "preview.log") if phase == "preview" else ""}

    def transcript(self, rid: str, phase: str) -> dict[str, Any]:
        """出力タイムライン: pi の生 JSONL をハーネス GUI 形式で返す。

        items = ユーザー依頼 / アシスタント (思考・本文・ツール呼び出し) /
        ツール実行結果 / 再試行 の時系列。live = 生成途中の部分メッセージと
        実行中ツール (実行中のフェーズでもその時点までを返すライブ閲覧)。
        messages は旧来の出力履歴 (後方互換)。増分パーサをキャッシュし、
        追記されたバイトだけ消化するのでライブポーリングでも軽い。"""
        if phase not in ("backend", "frontend"):
            raise CodingError("phase は backend / frontend です")
        p = self.run_dir(rid) / "logs" / f"{phase}.jsonl"
        key = (rid, phase)
        with self._tx_lock:
            parser = self._tx_cache.get(key)
            if parser is not None and parser.live:
                # pi ループが feed 中: ファイルを読まずメモリ状態をそのまま返す
                self._tx_cache.move_to_end(key)
                return parser.snapshot(phase)
            try:
                st = p.stat()
            except OSError:
                self._tx_cache.pop(key, None)
                return {"phase": phase, "messages": [], "total": 0,
                        "truncated": False, "missing": True,
                        "items": [], "dropped": 0, "live": None}
            if parser is None or st.st_size < parser.offset \
                    or (parser.ino is not None and st.st_ino != parser.ino):
                parser = _TxParser()
                parser.ino = st.st_ino
                self._tx_cache[key] = parser
            self._tx_cache.move_to_end(key)
            while len(self._tx_cache) > TX_CACHE_MAX:
                self._tx_cache.popitem(last=False)
            if st.st_size > parser.offset:
                with open(p, "rb") as fh:
                    fh.seek(parser.offset)
                    data = fh.read(st.st_size - parser.offset)
                buf = parser.pending + data
                lines = buf.split(b"\n")
                parser.pending = lines.pop()      # 行末未着の途中バイトは次回へ
                for ln in lines:
                    parser.feed(ln)
                # offset = 読み取り済みバイト位置 (pending は次回 data に足さない)
                parser.offset = st.st_size
            return parser.snapshot(phase)

    def _tx_evict(self, rid: str) -> None:
        with self._tx_lock:
            for key in [k for k in self._tx_cache if k[0] == rid]:
                self._tx_cache.pop(key, None)

    # ------------------------------------------------------------ ライブ配信 (SSE)
    # pi の JSONL イベントをリアルタイムにブラウザへ流す。トークン delta は
    # 120ms に合流して送り、DOM 側は追記だけで描画する (.periodic な全面再描画なし)。

    def _stream_state(self, rid: str) -> dict[str, Any]:
        st = self._streams.get(rid)
        if st is None:
            st = {"subs": set(), "think": "", "text": "", "toolargs": {},
                  "flush_t": 0.0, "prog_t": 0.0}
            self._streams[rid] = st
        return st

    def stream_subscribe(self, rid: str) -> tuple[asyncio.Queue, dict[str, Any]]:
        """SSE 購読登録 + スナップショットを同一ロックで取得 (取りこぼし無し)。"""
        with self._tx_lock:
            st = self._stream_state(rid)
            q: asyncio.Queue = asyncio.Queue(maxsize=1024)
            st["subs"].add(q)
            run = self.get(rid)
            phase = ((run or {}).get("progress") or {}).get("phase") or "backend"
            snap = None
            if phase in ("backend", "frontend"):
                p = self._tx_cache.get((rid, phase))
                snap = p.snapshot(phase) if p else None
            hello = {"t": "hello", "phase": phase, "data": snap,
                     "status": (run or {}).get("status") or "",
                     "progress": (run or {}).get("progress") or {}}
            return q, hello

    def stream_unsubscribe(self, rid: str, q: asyncio.Queue) -> None:
        st = self._streams.get(rid)
        if st:
            st["subs"].discard(q)
            if not st["subs"]:
                self._streams.pop(rid, None)

    def _publish(self, rid: str, msg: dict[str, Any]) -> None:
        st = self._streams.get(rid)
        if not st or not st["subs"]:
            return
        for q in list(st["subs"]):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                # 消費が詰まったらキューを捨てて再同期 (REST 取り直し) を要求
                while not q.empty():
                    try:
                        q.get_nowait()
                    except asyncio.QueueEmpty:
                        break
                with contextlib.suppress(asyncio.QueueFull):
                    q.put_nowait({"t": "resync"})

    def _stream_flush(self, rid: str, phase: str) -> None:
        st = self._streams.get(rid)
        if not st:
            return
        if st["think"] or st["text"]:
            msg: dict[str, Any] = {"t": "delta", "phase": phase}
            if st["think"]:
                msg["thinking"] = st["think"]
            if st["text"]:
                msg["text"] = st["text"]
            st["think"] = st["text"] = ""
            st["flush_t"] = time.monotonic()
            self._publish(rid, msg)
        if st["toolargs"]:
            # 生成中のツール引数断片 (id -> 断片) を合流して配信
            self._publish(rid, {"t": "tc_delta", "phase": phase, "tools": st["toolargs"]})
            st["toolargs"] = {}
            st["flush_t"] = time.monotonic()

    def _stream_phase(self, run: dict[str, Any], phase: str) -> None:
        """フェーズ切替を通知 (backend / frontend は開始時点のスナップショット付き)。"""
        rid = run["id"]
        data = None
        if phase in ("backend", "frontend"):
            with self._tx_lock:
                p = _TxParser()
                p.live = True
                self._tx_cache[(rid, phase)] = p
                self._tx_cache.move_to_end((rid, phase))
                while len(self._tx_cache) > TX_CACHE_MAX:
                    self._tx_cache.popitem(last=False)
                data = p.snapshot(phase)
        self._stream_flush(rid, phase)
        self._publish(rid, {"t": "phase", "phase": phase, "data": data,
                            "progress": run.get("progress") or {}})

    def _stream_consume(self, run: dict[str, Any], phase: str,
                        ev: dict[str, Any], line: bytes) -> None:
        """pi ループから呼ばれる: ライブパーサへ feed + SSE 配信。"""
        rid = run["id"]
        with self._tx_lock:
            parser = self._tx_cache.get((rid, phase))
            if parser is None or not parser.live:
                parser = _TxParser()
                parser.live = True
                self._tx_cache[(rid, phase)] = parser
            parser.feed(line)
            parser.offset += len(line)
            t = ev.get("type")
            if t == "message_update":
                ae = ev.get("assistantMessageEvent") or {}
                at = ae.get("type")
                if at in ("thinking_delta", "text_delta", "toolcall_delta"):
                    st = self._stream_state(rid)
                    if at == "toolcall_delta":
                        entry = parser._stream_tool
                        if entry is not None:
                            cid = entry.get("id") or ""
                            cur = st["toolargs"].get(cid, "")
                            room = TX_ARGS_MAX - len(cur)
                            if room > 0:
                                st["toolargs"][cid] = cur + str(ae.get("delta") or "")[:room]
                    else:
                        buf = "think" if at == "thinking_delta" else "text"
                        room = TX_TEXT_MAX - len(st[buf])
                        if room > 0:
                            st[buf] += str(ae.get("delta") or "")[:room]
                    if time.monotonic() - st["flush_t"] >= 0.12:
                        self._stream_flush(rid, phase)
                    return
                if at not in ("toolcall_start", "toolcall_end"):
                    return
            # 離散イベントは delta を先に flush して順序を保つ
            self._stream_flush(rid, phase)
            st = self._streams.get(rid)
            if not st or not st["subs"]:
                return
            msg: dict[str, Any] | None = None
            if t == "message_start":
                if (ev.get("message") or {}).get("role") == "assistant":
                    msg = {"t": "msg_start", "phase": phase}
            elif t == "message_end":
                if (ev.get("message") or {}).get("role") in ("user", "assistant") and parser.items:
                    msg = {"t": "msg_end", "phase": phase,
                           "item": parser._clean_item(parser.items[-1])}
            elif t == "tool_execution_start":
                entry = parser.tools_by_id.get(str(ev.get("toolCallId") or ""))
                if entry is not None:
                    msg = {"t": "tool_start", "phase": phase, "tool": parser._clean_tool(entry)}
            elif t == "tool_execution_update":
                entry = parser.tools_by_id.get(str(ev.get("toolCallId") or ""))
                if entry is not None and entry.get("result"):
                    msg = {"t": "tool_partial", "phase": phase, "tool": parser._clean_tool(entry)}
            elif t == "tool_execution_end":
                entry = parser.tools_by_id.get(str(ev.get("toolCallId") or ""))
                if entry is not None:
                    msg = {"t": "tool_end", "phase": phase, "tool": parser._clean_tool(entry)}
            elif t == "auto_retry_start":
                if parser.items and parser.items[-1].get("kind") == "retry":
                    msg = {"t": "retry", "phase": phase,
                           "item": parser._clean_item(parser.items[-1])}
            elif t == "message_update":
                ae = ev.get("assistantMessageEvent") or {}
                at = ae.get("type")
                if at == "toolcall_start":
                    msg = {"t": "tc_start", "phase": phase,
                           "id": str(ae.get("id") or ""), "name": str(ae.get("toolName") or "")}
                elif at == "toolcall_end":
                    tc = ae.get("toolCall") or {}
                    entry = parser.tools_by_id.get(str(tc.get("id") or ae.get("id") or ""))
                    if entry is not None:
                        msg = {"t": "tc_end", "phase": phase, "tool": parser._clean_tool(entry)}
            if msg is not None:
                self._publish(rid, msg)
            # カウンタ (ターン / ツール / tokens / 経過) は 1 秒に 1 回だけ送る
            now_m = time.monotonic()
            if now_m - st["prog_t"] >= 1.0:
                st["prog_t"] = now_m
                self._publish(rid, {"t": "progress", "phase": phase,
                                    "progress": run.get("progress") or {}})
