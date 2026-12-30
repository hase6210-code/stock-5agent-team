# Stock 5-Agent Team (Antigravity + Gemini 4 Neon Blueprint)

「**GEMINI 4 NEON + ANTIGRAVITY: HOW TO RUN A 5-AGENT TEAM**」のアーキテクチャを、Intel Mac（Python 3.9）と **GitHub Actions（無料枠・24時間自動化）** で運用できるよう軽量・ゼロ依存で実装した **日本株・米国株 AI分析＆ペーパートレード自動化システム** です。

## 目標と運用フェーズ

- **Phase 1（現在〜1〜3ヶ月）**: 実資金リスクゼロで毎朝 8:15 JST に自動実行し、登録先メール（`EMAIL_RECIPIENT`）へレポート配信＋仮想運用台帳（`outputs/paper_portfolio.json`）を蓄積。毎週土曜 9:00 JST に週次サマリーで卒業基準（決済20回以上・勝率45%以上・平均損益プラス）を自動判定。
- **Phase 2（検証クリア後）**: 合格したルールのみを使い、ご自身の証券口座でレポート記載の Entry / SL / TP に沿って少額・半自動運用。
- **Phase 3（拡張）**: Cloud Run 移行（`deploy/Dockerfile`）や Gemini 定性分析（`GEMINI_API_KEY`）の追加。

## アーキテクチャ対応表

| レイヤー / 役割 | 実装ファイル | 役割 |
| :--- | :--- | :--- |
| **L0: Input & Context** | `config/brief.json`, `config/watchlist.json` | 目的・リスク制約・検証基準・監視20銘柄（日本株10＋米国株10） |
| **L1: Planner** | `orchestrator/planner.py` | タスク分解・検証基準設定・不合格時の再計画（Iterate） |
| **L2: Worker A (Quant)** | `orchestrator/worker_a_quant.py` | 1年日足データ取得・SMA/RSI/MACD/ATR算出・1年バックテスト |
| **L2: Worker B (Research)** | `orchestrator/worker_b_research.py` | ニュース取得・センチメント判定・警戒フラグ検知 |
| **L2: Worker C (Integrate)** | `orchestrator/worker_c_integrate.py` | 定量＋ニュース統合・リスク基準ポジションサイジング・仮想売買台帳更新・MD/HTMLレポート生成 |
| **L2: Independent Verifier** | `orchestrator/verifier.py` | 独立6項目監査（データ取得率・SL/TP整合性・R:R・RSI過熱・ニュース警戒・BT添付） |
| **L3: Delivery & Review** | `orchestrator/mailer.py`, `orchestrator/weekly_summary.py` | SMTP自動メール送信・週次成績＆Phase 1卒業判定 |
| **L4: Automation (GitHub Actions)** | `.github/workflows/daily_stock_5agent.yml`, `.github/workflows/weekly_review.yml` | 平日朝 8:15 JST 自動実行＆メール配信・土曜朝 9:00 JST 週次サマリー配信 |

## GitHub Actions セットアップ手順（約3分）

1. GitHub で **Private リポジトリ**（例: `stock-5agent-team`）を作成します。
2. ローカルからプッシュします：
   ```bash
   git remote add origin https://github.com/<あなたのユーザー名>/stock-5agent-team.git
   git push -u origin main
   ```
3. GitHub リポジトリの **Settings → Secrets and variables → Actions → New repository secret** で以下2つを登録します：
   - `EMAIL_RECIPIENT`: 送信先メールアドレス
   - `SMTP_USER`: 送信元 Gmail アドレス（例: `you@gmail.com`）
   - `SMTP_PASS`: Google アカウントの **アプリパスワード**（16桁・スペースなし）
   - `DASHBOARD_URL`: GitHub Pages の公開 URL（設定するとメール上部＆LINE通知にスマホ用リンクが出ます）
   - （任意）`GEMINI_API_KEY`: 設定するとレポート冒頭に Gemini のエグゼクティブ要約（`SKILL.md` 連動）が追加されます
   - （任意・LINE通知用）`LINE_CHANNEL_ACCESS_TOKEN`: LINE Developers Messaging API のチャネルアクセストークン（長期）
   - （任意・LINE通知用）`LINE_USER_ID`: 通知先の LINE ユーザーID（`U`から始まる33文字。複数指定時はカンマ区切り）
4. **Actions** タブから `Daily 5-Agent Stock Signal & Paper Trade` を選び、**Run workflow** を押してテスト実行すれば完了です。
   - メール件名・LINE冒頭は **`【要売買】新規BUY / 売り決済`** と **`【売買なし】保有継続`** で自動判別されます。

## ローカル実行コマンド

```bash
# 全20銘柄を実行
python3 run.py

# 週次成績サマリーを生成
python3 run.py --weekly-summary

# 仮想売買台帳を更新せずにテスト実行
python3 run.py --dry-run-ledger
```

## 自己進化エージェント構成（8ステップ安全運用）

本リポジトリには評価改ざんを防止する安全ゲートと、学習・初見分離型の自己進化ループを組み込んでいます。詳細は `AGENTS.md` および `.agents/skills/trade-signal-brief/references/evolution_playbook.md` を参照してください。

- **安全憲法（書き換え禁止）**: `AGENTS.md`
- **評価保護フック（fail-closed）**: `.agents/hooks.json` + `.agents/scripts/protect_eval.py`
  - `AGENTS.md` / `hooks.json` / `eval/` / `scripts/eval_5y_backtest.py` / `orchestrator/verifier.py` / `SKILL.md` の `LOCKED-SAFETY` ブロック改変を強制拒否
- **進化対象スキル**: `.agents/skills/trade-signal-brief/SKILL.md`（`EVOLVE-BLOCK` 内のみ・500行以内、`orchestrator/worker_c_integrate.py` の Gemini 要約へ自動連動）
- **固定自動採点 & データセット（ロック対象）**:
  - `eval/check_output.py`（6項目 0/1 採点・`logs/runs/` へ JSON ログ保存）
  - `eval/train_cases.json`（実データ学習課題 5日分） / `eval/holdout_cases.json`（初見テスト専用 3日分）
- **進化台帳・ボツ履歴**: `logs/evolution_wiki.md` / `logs/runs/`
- **即復元コマンド**: `git checkout HEAD~1 -- .agents/skills/trade-signal-brief/SKILL.md`

