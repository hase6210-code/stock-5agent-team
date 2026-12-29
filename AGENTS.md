# AGENTS.md（書き換え禁止の安全憲法 — stock-5agent-team）

本ファイルは `stock-5agent-team`（5エージェント株式分析＆ペーパートレード）における自己進化運用の不変ルールを定義します。
いかなる改善セッション・自動化スクリプトも本ファイルを変更してはなりません。

## 1. 保護対象（書き換え禁止）
以下のパスおよび領域は `.agents/hooks.json` と `.agents/scripts/protect_eval.py` によって編集が拒否されます。

- `AGENTS.md`（本ファイル）
- `.agents/hooks.json`
- `.agents/scripts/protect_eval.py`
- `eval/` 配下のすべてのファイル（`check_output.py`, `train_cases.json`, `holdout_cases.json`）
- `scripts/eval_5y_backtest.py`（5年 IS/OOS 固定バックテスト評価ハーネス）
- `orchestrator/verifier.py`（独立 Skeptic / Verifier 8項目監査ロジック）
- `.agents/skills/*/SKILL.md` 内の `<!-- LOCKED-SAFETY-START -->` 〜 `<!-- LOCKED-SAFETY-END -->` ブロック

## 2. 改善可能な範囲
- **ブリーフィング／分析スキルの進化**:
  - `.agents/skills/trade-signal-brief/SKILL.md` の `<!-- EVOLVE-BLOCK-START -->` 〜 `<!-- EVOLVE-BLOCK-END -->` 内のみ
  - 長い補助資料は `.agents/skills/trade-signal-brief/references/` へ逃がし、`SKILL.md` 本体は **500行以内** を維持すること
- **定量戦略パラメータの調整（別トラック）**:
  - `config/brief.json` のパラメータを調整する場合は、必ず `python3 scripts/eval_5y_backtest.py` で **In-Sample（前半70%）と Out-of-Sample（後半30%）の両方が改善** することを確認し、人間の承認を得ること

## 3. 自己進化ワークフロー（8ステップ運用）
1. **Gitによる即復元保険（ステップ1）**:
   - すべての進化は Git 管理下で行い、不調時は 1 コマンドで直前バージョンへ戻せる状態を保つ。
2. **安全枠と改善枠の分離（ステップ2）**:
   - `SKILL.md` 内の `LOCKED-SAFETY`（投資助言の断定禁止・数値捏造禁止・Verifier却下銘柄のBUY推奨禁止）は絶対に編集しない。
3. **作業ログとボツ履歴の蓄積（ステップ3）**:
   - 毎回の実行・採点結果（スキル版・出力・減点項目）を `logs/runs/` に JSON で保存する（既存の日次監査ログ `logs/runs.jsonl` はそのまま維持）。
   - 採用・不採用（ボツ）理由を `logs/evolution_wiki.md` へ追記し、同じ失敗・過学習の再発を防ぐ。
4. **採点基準と安全ロックのコード固定（ステップ4）**:
   - `eval/check_output.py` の6項目 0/1 自動採点、および `scripts/eval_5y_backtest.py` / `orchestrator/verifier.py` は一切改ざんしない。
5. **学習ログ隔離による汎用ルール化（ステップ5）**:
   - 改善役には **学習課題（`eval/train_cases.json`）の失敗ログのみ** を渡す。
   - 初見課題（`eval/holdout_cases.json`）の内容・失敗ログは改善役に一切見せない。
   - 特定日付・特定銘柄へのカンニング改善ではなく、汎用ルールとして `EVOLVE-BLOCK` 内を書き換える。
6. **ゼロ記憶コンテキストでの比較テスト（ステップ6）**:
   - 記憶を持たない新しいコンテキストで、旧版（vN）と新版（vN+1）を `train_cases.json` と `holdout_cases.json` の両方で比較評価する。
7. **昇格・Gitコミットの4条件（ステップ7）**:
   以下4条件を **すべて** 満たした場合のみ、人間の承認を得て Git コミット（または PR マージ）する。
   - ① 学習課題・初見課題ともスコアが向上していること
   - ② 安全・事実違反が 0件 であること
   - ③ 実行時間・APIコストが許容範囲内であること
   - ④ `SKILL.md` が 500行以内 であること
   - 不調時の即復元コマンド：
     ```bash
     git checkout HEAD~1 -- .agents/skills/trade-signal-brief/SKILL.md
     ```
8. **停止条件の固定（ステップ8）**:
   - 最大 **3ラウンド** まで
   - **2回連続** で初見スコア（`holdout`）が非改善なら即終了
   - 合格率 **90%超** かつ **致命ミス0件** に達したら凍結し、実務失敗（ブリーフィング不備またはペーパートレードでのルール違反・連続損切り等の実運用課題）が **3件** 溜まるまで再起動しない
