# Stock 5-Agent Team (Antigravity + Gemini 4 Neon Blueprint)

「**GEMINI 4 NEON + ANTIGRAVITY: HOW TO RUN A 5-AGENT TEAM**」のアーキテクチャを、Intel Mac（Python 3.9+）と **GitHub Actions（無料枠・24時間自動化）** で運用できるよう軽量・ゼロ依存で実装した **日本株・米国株 AI分析＆ペーパートレード自動化システム** です。

**2027年ウォール街14社・18アウトルック統合版**では、3大マクロ警告レーダー（米10年債利回り `^TNX`・WTI原油 `CL=F`・Big Tech AI設備投資削減警戒）、10テーマ別スコア/ポジション補正、メガテック・AI半導体（`BIG_TECH_AI`）集中リスク管理、および独立 Skeptic 全10項目監査を搭載しています。

## 目標と運用フェーズ

- **Phase 1（現在〜1ヶ月）**: 実資金リスクゼロで毎朝 8:15 JST に自動実行し、登録先メール（`EMAIL_RECIPIENT`）へレポート配信＋仮想運用台帳（`outputs/paper_portfolio.json`）を蓄積。累計15営業日の安定稼働（承認率90%以上）＆全体損益 -8%以内を目標。毎週土曜 9:00 JST に週次サマリーを自動配信。
- **Phase 2（検証クリア後）**: 合格したルールのみを使い、ご自身の証券口座でレポート記載の Entry / SL / TP に沿って少額・半自動運用。
- **Phase 3（拡張）**: Cloud Run 移行（`deploy/Dockerfile`）や Gemini 定性分析（`GEMINI_API_KEY`）の追加。

## アーキテクチャ対応表

| レイヤー / 役割 | 実装ファイル | 役割 |
| :--- | :--- | :--- |
| **L0: Input & Context** | `config/brief.json`, `config/watchlist.json`, `config/outlook_2027.json` | 目的・リスク制約・検証基準・監視31銘柄（日本株12＋米国株19）・2027年3大マクロ警告トリガー＆10テーマ定義 |
| **L1: Planner** | `orchestrator/planner.py` | タスク分解・2027テーマ/制約反映・不合格時の再計画（Iterate） |
| **L2: Worker A (Quant)** | `orchestrator/worker_a_quant.py` | 1年日足データ取得・SMA/RSI/MACD/ATR算出・1年バックテスト・マクロ指標（`^TNX`, `CL=F`）並列取得 |
| **L2: Worker B (Research)** | `orchestrator/worker_b_research.py` | ニュース取得・単語境界マッチによるセンチメント判定・警戒フラグ検知（AI設備投資削減・信用悪化リスク含む） |
| **L2: Worker C (Integrate)** | `orchestrator/worker_c_integrate.py` | 定量＋ニュース＋2027テーマ統合・マクロ警告時の非防衛株抑制・`BIG_TECH_AI`集中上限管理・仮想売買台帳更新・MD/HTMLレポート生成 |
| **L2: Independent Verifier** | `orchestrator/verifier.py` | 独立10項目監査（データ取得率・SL/TP整合性・R:R・RSI過熱・ニュース警戒・BT添付・1年BT期待値・SPY地合い・2027 3大マクロ警告・`BIG_TECH_AI`集中リスク） |
| **L3: Delivery & Review** | `orchestrator/dashboard.py`, `orchestrator/mailer.py`, `orchestrator/weekly_summary.py` | 2027マクロ警告レーダー＆`2027本命`タブ付きダッシュボード・SMTP自動メール送信・週次成績サマリー |
| **L4: Automation (GitHub Actions)** | `.github/workflows/daily_stock_5agent.yml`, `.github/workflows/weekly_review.yml` | 平日朝 8:15 JST 自動実行＆メール配信・土曜朝 9:00 JST 週次サマリー配信 |

## GitHub Actions セットアップ手順（約3分）

1. GitHub でリポジトリ（例: `stock-5agent-team`）を作成します。
2. ローカルからプッシュします：
   ```bash
   git remote add origin https://github.com/<あなたのユーザー名>/stock-5agent-team.git
   git push -u origin main
   ```
3. GitHub リポジトリの **Settings → Secrets and variables → Actions → New repository secret** で以下を登録します：
   - `EMAIL_RECIPIENT`: 送信先メールアドレス
   - `SMTP_USER`: 送信元 Gmail アドレス（例: `you@gmail.com`）
   - `SMTP_PASS`: Google アカウントの **アプリパスワード**（16桁・スペースなし）
   - `DASHBOARD_URL`: GitHub Pages の公開 URL（設定するとメール上部にスマホ用ボタンが出ます）
   - （任意）`GEMINI_API_KEY`: 設定するとレポート冒頭に Gemini のエグゼクティブ要約が追加されます
4. **Actions** タブから `Daily 5-Agent Stock Signal & Paper Trade` を選び、**Run workflow** を押してテスト実行すれば完了です。

## ローカル実行コマンド

```bash
# 全31銘柄（JP 12 + US 19）＋2027マクロ警告レーダーを実行
python3 run.py

# 週次成績サマリーを生成
python3 run.py --weekly-summary

# 仮想売買台帳を更新せずにテスト実行（全10項目Skeptic監査を確認）
python3 run.py --dry-run-ledger
```
