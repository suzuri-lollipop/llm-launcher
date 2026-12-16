#!/usr/bin/env bash
# llm-launcher OOM 対策インストーラ
#
#   sudo scripts/oom-protect-install.sh                  # 特権ヘルパー + sudoers
#   sudo scripts/oom-protect-install.sh --systemd        # + systemd システムサービス (登録 + 起動まで)
#   sudo scripts/oom-protect-install.sh --systemd --host 0.0.0.0 --port 8036  # 待ち受け明示
#   sudo scripts/oom-protect-install.sh --swap 32G       # + スワップファイル追加
#   sudo scripts/oom-protect-install.sh --uninstall      # 削除
#
# やっていること
#   1. oom-protect ヘルパーを /usr/local/lib/llm-launcher/ に置き、sudoers で
#      「引数なしのそのパスだけ」NOPASSWD で許可する。
#      → llm-launcher は以後 起動ツリー全体 (モデル本体 + 後から湧く worker +
#        launcher 自身) の oom_score_adj を既定 -700 に下げられる。
#   2. --systemd: llm-launcher をシステムサービスとして登録 + 起動する (Linger /
#      ユーザーマネージャー / ログインセッション不要で OS 起動時から稼働)。
#      → systemd のシステムマネージャが管理するので OOMScoreAdjust=-1000 が実際に効き、
#        systemd-oomd がスワップ逼迫で kill を始める前に (SwapUsedLimit 既定 90%)
#        MemoryHigh でカーネルが自発的にスロットリングする。ユーザーセッション
#        (systemd-run --user) では OOMScoreAdjust が無視されるため、必ずシステム側。
#      → 既存のユーザーサービス (~/.config/systemd/user/llm-launcher.service) は
#        disable + 削除して二重起動を防ぐ。再実行時は既存ユニットの待ち受け
#        host/port を保持する (--host / --port で明示変更可。新規既定は 0.0.0.0:8036)。
#      → プロキシ: サービスは .bashrc を読まないため、対象ユーザーの .bashrc から
#        HTTP(S)_PROXY / ALL_PROXY / NO_PROXY を抽出して EnvironmentFile
#        (/etc/llm-launcher/env) に焼き込む。セットアップタブの git / uv / pip /
#        HF ダウンロードがログインシェルと同じプロキシで走る。
#   3. --swap: スワップを追加。MemAvailable 確保とスワップ監視の両方に効く。
#
set -euo pipefail

HELPER_SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/oom-protect-helper.py"
LIB_DIR="/usr/local/lib/llm-launcher"
HELPER="${LLM_LAUNCHER_OOM_HELPER:-$LIB_DIR/oom-protect}"
SUDOERS="/etc/sudoers.d/llm-launcher-oom-protect"
UNIT="/etc/systemd/system/llm-launcher.service"
ENV_FILE="/etc/llm-launcher/env"
SWAPFILE="/swapfile"
MODE="helper"
USERS=()
SWAP_SIZE=""
HOST=""
PORT=""
PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --systemd) MODE="helper+systemd"; shift ;;
    --swap) SWAP_SIZE="${2:?--swap は 32G 等のサイズを指定してください}"; shift 2 ;;
    --user) USERS+=("${2:?--user はユーザー名を指定してください}"); shift 2 ;;
    --host) HOST="${2:?--host には値を指定してください}"; shift 2 ;;
    --port) PORT="${2:?--port には値を指定してください}"; shift 2 ;;
    --root) PROJECT_ROOT="$(cd "$2" && pwd)"; shift 2 ;;
    --uninstall) MODE="uninstall"; shift ;;
    -h|--help) sed -n '2,29p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "不明なオプション: $1" >&2; exit 2 ;;
  esac
done

if [[ ${EUID} -ne 0 ]]; then
  echo "このスクリプトは root 権限が必要です: sudo scripts/oom-protect-install.sh" >&2
  exit 1
fi
if [[ ${#USERS[@]} -eq 0 ]]; then
  if [[ -n "${SUDO_USER:-}" && "${SUDO_USER}" != "root" ]]; then
    USERS=("$SUDO_USER")
  else
    echo "--user で llm-launcher を実行するユーザー名を指定してください" >&2
    exit 2
  fi
fi
if [[ ! -r "$HELPER_SRC" ]]; then
  echo "ヘルパー本体が見つかりません: $HELPER_SRC" >&2
  exit 1
fi

if [[ "$MODE" == "uninstall" ]]; then
  systemctl disable --now llm-launcher 2>/dev/null || true
  rm -f "$SUDOERS" "$HELPER" "$UNIT" "$ENV_FILE"
  systemctl daemon-reload 2>/dev/null || true
  systemctl reset-failed llm-launcher 2>/dev/null || true
  echo "削除しました: $HELPER $SUDOERS $UNIT $ENV_FILE"
  echo "(llm-launcher 側は自動で 'sudo ヘルパー未導入' に戻ります)"
  exit 0
fi

# ---- 1. 特権ヘルパー -------------------------------------------------------
install -d -m 0755 "$LIB_DIR"
install -m 0755 "$HELPER_SRC" "$HELPER"
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT

# 以前このスクリプトが壊れた sudoers を書き残していると、sudo が毎回パーサ警告を
# 出す (最悪 sudo 全体が失敗する)。検証前に退避ではなく削除する。
if [[ -f "$SUDOERS" ]] && ! visudo -cf "$SUDOERS" >/dev/null 2>&1; then
  echo "! 既存の $SUDOERS が構文エラーだったため削除します"
  rm -f "$SUDOERS"
fi

# requiretty を知らない sudo ビルドがある (sudo-rs など。unknown setting で弾かれる)。
# 未知の Defaults 行はファイル全体を壊すので、visudo が通る場合だけ追加する。
supports_requiretty() {
  local probe rc
  probe="$(mktemp)"
  printf 'Cmnd_Alias LLM_OOM_PROBE = /bin/true\nDefaults!LLM_OOM_PROBE !requiretty\n' >"$probe"
  visudo -cf "$probe" >/dev/null 2>&1
  rc=$?
  rm -f "$probe"
  return "$rc"
}
REQTTY=0
if supports_requiretty; then REQTTY=1; fi

{
  echo "# llm-launcher OOM 保護ヘルパー用 (scripts/oom-protect-install.sh が生成)"
  echo "# 引数なしの実行だけを許可。任意コマンド実行は許可しない。"
  echo "Cmnd_Alias LLM_OOM_PROTECT = $HELPER"
  for u in "${USERS[@]}"; do
    id -u "$u" >/dev/null 2>&1 || { echo "ユーザーが存在しません: $u" >&2; exit 2; }
    echo "$u ALL=(root) NOPASSWD: LLM_OOM_PROTECT"
  done
  # requiretty が有効な distro (RHEL 系) では、tty 無し (Web アプリからの呼び出し) で
  # sudo が拒否されるためスコープ付きで無効化する。未対応の sudo では出さない。
  if [[ "$REQTTY" == "1" ]]; then
    echo "Defaults!LLM_OOM_PROTECT !requiretty"
  fi
} >"$TMP"

# 書き込む前に検証する (/etc/sudoers.d の不正ファイルは sudo を壊す)
if ! visudo -cf "$TMP" >/dev/null; then
  echo "生成した sudoers が構文エラーです。$SUDOERS には書き込んでいません:" >&2
  visudo -cf "$TMP" >&2 || true
  sed 's/^/  /' "$TMP" >&2
  exit 1
fi
install -m 0440 "$TMP" "$SUDOERS"
if ! visudo -cf "$SUDOERS" >/dev/null; then
  rm -f "$SUDOERS"
  echo "sudoers 検証に失敗したため $SUDOERS を除去しました" >&2
  exit 1
fi
echo "✔ ヘルパー導入: $HELPER"
echo "✔ sudoers 許可: ${USERS[*]} -> $HELPER (NOPASSWD, 引数なし)"

# ---- 2. systemd システムサービス (任意) ------------------------------------
if [[ "$MODE" == "helper+systemd" ]]; then
  PY="$PROJECT_ROOT/.venv/bin/python"
  [[ -x "$PY" ]] || PY="$(command -v python3)"
  # 実メモリから上限を決める (既定: 85% で throttle / 92% で上限。編集前提値)
  mem_kb=$(awk '/^MemTotal:/{print $2}' /proc/meminfo 2>/dev/null || echo 0)
  [[ ${mem_kb:-0} -gt 0 ]] || mem_kb=$((16 * 1024 * 1024))
  MEM_HIGH="$(( mem_kb * 85 / 100 / 1024 ))M"
  MEM_MAX="$(( mem_kb * 92 / 100 / 1024 ))M"
  # 待ち受け: 明示指定 > 既存ユニットの値 > アプリ既定 (0.0.0.0:8036)。
  # 再実行でエンドポイントを勝手に移さない (tailscale 等の接続先が生きているため)
  if [[ -f "$UNIT" ]]; then
    [[ -n "$HOST" ]] || HOST="$(sed -n 's/^Environment=LLM_LAUNCHER_HOST=//p' "$UNIT" | head -n1)"
    [[ -n "$PORT" ]] || PORT="$(sed -n 's/^Environment=LLM_LAUNCHER_PORT=//p' "$UNIT" | head -n1)"
  fi
  HOST="${HOST:-0.0.0.0}"
  PORT="${PORT:-8036}"
  # プロキシ受け渡し: サービスは .bashrc を読まない (非ログイン / 非対話)。
  # 対象ユーザーの .bashrc からプロキシ export を抽出して EnvironmentFile に。
  # 以後はファイル自体を編集しても再起動で反映される (.bashrc 変更時は再実行でも可)。
  OWNER_HOME="$(getent passwd "${USERS[0]}" | cut -d: -f6)"
  [[ -n "$OWNER_HOME" ]] || OWNER_HOME="/home/${USERS[0]}"
  PROXY_EXTRACTOR="$(dirname "$HELPER_SRC")/proxy-env-from-bashrc.sh"
  install -d -m 0755 "$(dirname "$ENV_FILE")"
  : >"$ENV_FILE" 2>/dev/null || true; chmod 600 "$ENV_FILE"   # 先に作成し権限を締めてから内容を書く (資格情報混入対策)
  { echo "# scripts/oom-protect-install.sh が生成 — サービス再起動で反映される"
    echo "# 出典: $OWNER_HOME/.bashrc の export *_PROXY (ここを直接編集しても可)"
    if [[ -r "$PROXY_EXTRACTOR" ]]; then
      bash "$PROXY_EXTRACTOR" "$OWNER_HOME/.bashrc" || true
    fi
  } >>"$ENV_FILE"
  chmod 640 "$ENV_FILE"
  chown "root:${USERS[0]}" "$ENV_FILE" 2>/dev/null || true
  # 既存のユーザーサービスは二重起動になるので止めて削除する (バックエンドは
  # KillMode=process / detached 設計のため巻き添えにならない。新サービスが引き継ぐ)
  USER_UNIT="$OWNER_HOME/.config/systemd/user/llm-launcher.service"
  if [[ -f "$USER_UNIT" ]]; then
    TARGET_UID="$(id -u "${USERS[0]}" 2>/dev/null || echo "")"
    if [[ -n "$TARGET_UID" ]] && sudo -H -u "${USERS[0]}" XDG_RUNTIME_DIR="/run/user/$TARGET_UID" \
         systemctl --user show-environment >/dev/null 2>&1; then
      sudo -H -u "${USERS[0]}" XDG_RUNTIME_DIR="/run/user/$TARGET_UID" \
        systemctl --user disable --now llm-launcher 2>/dev/null || true
      sudo -H -u "${USERS[0]}" XDG_RUNTIME_DIR="/run/user/$TARGET_UID" \
        systemctl --user daemon-reload 2>/dev/null || true
    fi
    rm -f "$USER_UNIT"
    echo "✔ 既存のユーザーサービスを無効化 (二重起動防止): $USER_UNIT"
  fi
  cat >"$UNIT" <<UNIT
[Unit]
Description=llm-launcher (model server launcher)
Documentation=file://$PROJECT_ROOT/README.md
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${USERS[0]}
WorkingDirectory=$PROJECT_ROOT
Environment=PYTHONPATH=$PROJECT_ROOT/src
Environment=PYTHONUNBUFFERED=1
Environment=LLM_LAUNCHER_ROOT=$PROJECT_ROOT
Environment=LLM_LAUNCHER_HOST=$HOST
Environment=LLM_LAUNCHER_PORT=$PORT
# サービスは .bashrc を読まないため、インストール時に抽出したプロキシをここで
# 引き渡す (- 頭 = ファイル無しも起動失敗にしない。中身は再実行 or 編集で更新)
EnvironmentFile=-$ENV_FILE
ExecStart=$PY -m llm_launcher
Restart=on-failure
RestartSec=5s
# バックエンドは start_new_session で detached 起動する設計のため、launcher の
# restart / stop で稼働中サーバーを巻き添えにしない (README「動作仕様メモ」の引き継ぎ)
KillMode=process
# ここに書いた値は systemd のシステムマネージャが適用するので実際に効く
# (ユーザーマネージャ / systemd-run --user では OOMScoreAdjust は無視される)
OOMScoreAdjust=-1000
OOMPolicy=continue
# メモリ上限: 超えたら kill ではなく throttle。上限まで使わせないことで
# ホスト全体 (Cline 等を含む) の OOM kill を防ぐ。既定は実メモリの 85% / 92%。
MemoryHigh=${MEM_HIGH}
MemoryMax=${MEM_MAX}
# systemd-oomd にこの unit を kill 候補から外してもらう (モデル本体は別 cgroup)
ManagedOOMPreference=avoid
# Strata エンジンの PLE テーブル (Q2_0 で 26.8 GiB / NVFP4 で 51 GiB) は RLIMIT_MEMLOCK
# が 0 だと RAM にロックできず「not locked」で動く (デコード最大 ~6% 低速。純正ログ
# #4671 の案内どおり systemd サービスでは LimitMEMLOCK=infinity が正)。
LimitMEMLOCK=infinity

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  echo "✔ ユニット作成: $UNIT (User=${USERS[0]} / $HOST:$PORT / OOMScoreAdjust=-1000, MemoryHigh=$MEM_HIGH, MemoryMax=$MEM_MAX)"
  if grep -q '_proxy=' "$ENV_FILE"; then
    echo "  プロキシ: $OWNER_HOME/.bashrc から抽出 → $ENV_FILE (変更時はこのインストーラ再実行か $ENV_FILE を編集 → systemctl restart)"
  else
    echo "  プロキシ: $OWNER_HOME/.bashrc に *_PROXY の export なし — ダイレクト接続です"
    echo "  (後から効かせる: $ENV_FILE に HTTP_PROXY=... 等を追記して sudo systemctl restart llm-launcher)"
  fi
  # 登録 + 起動までここでやる (再実行ならユニット更新を反映して restart)
  systemctl enable llm-launcher >/dev/null
  if systemctl is-active --quiet llm-launcher 2>/dev/null; then
    systemctl restart llm-launcher
    echo "✔ 再起動しました (ユニット更新反映。稼働中バックエンドは巻き添えなし)"
  else
    systemctl start llm-launcher
    echo "✔ 起動しました"
  fi
  echo "✔ 自動起動登録: systemctl enable llm-launcher (WantedBy=multi-user.target)"
  echo "  ※ MemoryHigh/MemoryMax は実メモリに合わせて $UNIT を編集してください"
  echo
  echo "サービス検証:"
  sleep 2
  if systemctl is-active --quiet llm-launcher; then
    echo "  ✔ 稼働中: $(systemctl is-active llm-launcher)"
    for i in 1 2 3 4 5; do
      if curl -fsS -o /dev/null -m 2 "http://127.0.0.1:$PORT/" 2>/dev/null; then
        echo "  ✔ HTTP 応答: http://127.0.0.1:$PORT/"
        break
      fi
      sleep 1
    done || true
    if ! curl -fsS -o /dev/null -m 2 "http://127.0.0.1:$PORT/" 2>/dev/null; then
      echo "  (まだ HTTP 応答がありません — ログを確認: journalctl -u llm-launcher -f)"
    fi
  else
    echo "  ✘ 起動に失敗しました:"
    systemctl status llm-launcher --no-pager -l || true
    journalctl -u llm-launcher -n 30 --no-pager || true
    exit 1
  fi
fi

# ---- 3. スワップ追加 (任意) ------------------------------------------------
if [[ -n "$SWAP_SIZE" ]]; then
  if swapon --show=NAME --noheadings | grep -q .; then
    echo "! 既存のスワップがあるため --swap はスキップしました: $(swapon --show=NAME --noheadings | tr '\n' ' ')"
  else
    if [[ -e "$SWAPFILE" ]]; then
      echo "! $SWAPFILE が既にあります。上書きしないためスキップ" >&2
    else
      local_mb=$(( $(numfmt --from=iec "$SWAP_SIZE") / 1048576 ))
      if [[ "$local_mb" -lt 1 ]]; then
        echo "! --swap サイズが 1 MiB 未満です: $SWAP_SIZE" >&2
        exit 2
      fi
      dd if=/dev/zero of="$SWAPFILE" bs=1M count="$local_mb" status=none
      chmod 600 "$SWAPFILE"
      mkswap "$SWAPFILE" >/dev/null
      swapon "$SWAPFILE"
      if ! grep -q "^$SWAPFILE[[:space:]]" /etc/fstab; then
        echo "$SWAPFILE none swap defaults 0 0" >>/etc/fstab
      fi
      echo "✔ スワップ追加: $SWAP_SIZE ($SWAPFILE, /etc/fstab に永続化)"
    fi
  fi
fi

# ---- 検証 ------------------------------------------------------------------
echo
echo "検証:"
# 対象ユーザーの権限で一時的な sleep プロセス (score 0 = 無害) に適用して sudoers 経路を確認する。
# 実際に負値を掛けるのは llm-launcher 本体の起動時 / 起動直後。
TEST_USER="${USERS[0]}"
if out=$(su -s /bin/bash "$TEST_USER" -c 'sleep 3 & p=$!; printf "%s\n0\n" "$p" | sudo -n "$1"; rc=$?; wait "$p" 2>/dev/null || true; exit "$rc"' -- "$HELPER" 2>&1); then
  echo "  ✔ sudo 経路 OK ($TEST_USER): $out"
else
  echo "  ✘ ヘルパーが動きません ($TEST_USER: $out) — sudoers / noexec マウント / SELinux を確認してください"
fi
echo
echo "llm-launcher を再起動すると、設定 (data/settings.json の oom) どおりに適用されます。"
echo "UI の バックエンド設定 → OOM 対策 で適用状態を確認できます。"
