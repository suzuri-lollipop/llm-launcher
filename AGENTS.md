# AGENTS.md — llm-launcher エージェント運用ルール

このリポジトリで作業するエージェント（人間でも AI でも）が守るべき運用ルール。
特に **ポート 8088 と systemd サービスの二重起動** について厳守すること。

## ポート 8088 と systemd サービス（最重要）

このマシンでは llm-launcher を **システム systemd サービス** として運用している。

- ユニット: `/etc/systemd/system/llm-launcher.service`
  （`sudo scripts/oom-protect-install.sh --systemd` で導入）
- 待ち受けポート: **8088**（`LLM_LAUNCHER_PORT=8088`）
- 実行: `.venv/bin/python -m llm_launcher`（`User=suzuri`、`WorkingDirectory=` リポジトリ直下）
- OOM 保護: `OOMScoreAdjust=-1000` / `OOMPolicy=continue` / `ManagedOOMPreference=avoid` /
  `MemoryHigh` / `MemoryMax` — **これらはシステムマネージャが適用して初めて効く**

### エージェントが厳守すること

1. **手動インスタンスを起動・残留させない。**
   `python -m llm_launcher` / `nohup` / バックグラウンドジョブなどで launcher を
   直接起動してはならない。特にポート **8088** で。
   手動起動したインスタンスは systemd サービスと二重起動し、8088 を握り続けて
   サービスの bind を妨げる。
   > 実事故: 過去のエージェントが手動起動したインスタンスが 8088 を占め続け、
   > systemd サービスが `address already in use` で起動に失敗し続けていた
   > （`MainPID=0` / `SubState=auto-restart` の crash-loop）。`systemctl restart`
   > ではその手動インスタンスには一切届かない（サービスの子プロセスではないため）。

2. **ライフサイクル操作は必ず `sudo systemctl` 経由（システムユニットのみ）。**
   - 起動 / 停止 / 再起動: `sudo systemctl {start,stop,restart} llm-launcher`
   - 状態確認: `systemctl status llm-launcher`
   - ログ: `journalctl -u llm-launcher -f`
   - **`systemctl --user` は絶対に使わない。** ユーザーマネージャは
     `OOMScoreAdjust` を無視するため、OOM 保護が効かなくなる（これが
     ユーザー空間 systemd を対象にしてはならない理由）。

3. **テスト用に instance を立てるなら別ポート＋使い捨て。**
   動作確認のため一時的に launcher を立てる場合は `--port` で **8088 以外の
   ポート**を使い、終了したら必ず kill して 8088 を空けること。
   8088 に手動インスタンスを残したままにしない。

4. **8088 の孤児プロセス（stale インスタンス）を見つけたら消す。**
   `ss -tlnp | grep :8088`（または `sudo ss -tlnp | grep :8088`）で 8088 を握る
   プロセスを確認する。それが `llm-launcher.service` の MainPID でないのを見つけたら
   それはエージェントセッション等が残していった孤児プロセスなので:
   ```bash
   sudo ss -tlnp | grep :8088     # PID と command を特定
   sudo kill <PID>                # 孤児プロセスだけ消す（サービスには触らない）
   sudo systemctl restart llm-launcher   # サービスに 8088 を取らせる
   ```

5. **ユーザー側ユニットと併用しない。**
   `scripts/systemd-install.sh`（ユーザー側 `~/.config/systemd/user/`、既定ポート 8036）と
   `scripts/oom-protect-install.sh --systemd`（システム側、ポート 8088）は**同名ユニット**で
   二重起動になる。このマシンは**システム側のみ**が正。
   切り替えるときは必ず先に `systemctl --user disable --now llm-launcher` すること。

## 参照

- `README.md` の「systemd サービス」節（二重起動警告・OOM 対策）
- `/etc/systemd/system/llm-launcher.service`（OOM 保護・ポート設定の正）
- `scripts/oom-protect-install.sh`（システム側ユニットの導入スクリプト）
