# Evolution Playbook（5エージェント自己進化 運用ガイド）

`SKILL.md` 本体を 500行以内 に保つため、詳細な運用手順・コマンド例はこの `references/` 内に格納します。

## 1. ブリーフ生成スキル（`SKILL.md`）の進化コマンド

### 学習課題（train）の一括採点とログ記録
```bash
python3 eval/check_output.py \
  --cases eval/train_cases.json \
  --outputs /tmp/train_outputs_v1.json \
  --skill-version v1 \
  --log-run
```

### 初見課題（holdout）の一括採点とログ記録（※改善セッションへは非公開）
```bash
python3 eval/check_output.py \
  --cases eval/holdout_cases.json \
  --outputs /tmp/holdout_outputs_v1.json \
  --skill-version v1 \
  --log-run
```

### 単一ケースの標準入力テスト
```bash
python3 eval/check_output.py --cases eval/train_cases.json --case-id train-01 --input - < draft.txt
```

## 2. 定量戦略パラメータの検証（別トラック・固定5年IS/OOS）
`config/brief.json` のパラメータ仮説を検証する場合は、必ずロックされた 5年IS/OOS ハーネスを実行し、In-Sample（3.5年）と Out-of-Sample（1.5年）の両方で Calmar / 収益性・DD が改善することを確認する。

```bash
python3 scripts/eval_5y_backtest.py
```

## 3. 不調時の即復元（1秒ロールバック）
```bash
git checkout HEAD~1 -- .agents/skills/trade-signal-brief/SKILL.md
```
