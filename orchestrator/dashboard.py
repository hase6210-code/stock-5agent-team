"""Self-contained interactive HTML Dashboard generator for the 5-Agent Stock Team."""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from orchestrator.models import ExecutionPlan, IntegratedSignal, MacroSnapshot, VerificationReport


def build_dashboard_html(
    plan: ExecutionPlan,
    signals: List[IntegratedSignal],
    verification: VerificationReport,
    ledger: Optional[Dict[str, Any]],
    output_path: Path,
    active_days: int = 1,
    macro: Optional[MacroSnapshot] = None,
) -> Path:
    payload = {
        "run_id": plan.run_id,
        "created_at": plan.created_at,
        "iteration": verification.iteration,
        "approved": verification.approved,
        "active_days": active_days,
        "target_days": 15,
        "max_positions": 10,
        "macro": macro.to_dict() if macro else None,
        "checks": [
            {"name": c.name, "passed": c.passed, "detail": c.detail}
            for c in verification.checks
        ],
        "signals": [s.to_dict() for s in signals],
        "ledger": ledger or {"open_positions": {}, "closed_trades": [], "stats": {}},
    }
    data_json = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")

    html = f"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
<meta name="apple-mobile-web-app-title" content="5-Agent Stock" />
<meta name="theme-color" content="#0b101b" />
<title>5-Agent Stock Dashboard</title>
<style>
  :root {{
    --bg: #0b101b;
    --panel: #131b2e;
    --panel-2: #19233c;
    --border: #253352;
    --text: #e6edf7;
    --muted: #8fa1c2;
    --green: #22c55e;
    --green-bg: rgba(34,197,94,0.14);
    --amber: #f59e0b;
    --amber-bg: rgba(245,158,11,0.14);
    --red: #ef4444;
    --red-bg: rgba(239,68,68,0.14);
    --blue: #38bdf8;
    --accent: #6366f1;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Hiragino Sans", sans-serif;
    line-height: 1.5;
  }}
  .wrap {{ max-width: 1280px; margin: 0 auto; padding: 20px; }}
  .header {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 12px; margin-bottom: 18px;
  }}
  .title h1 {{ margin: 0; font-size: 22px; letter-spacing: 0.2px; }}
  .title .sub {{ color: var(--muted); font-size: 13px; margin-top: 2px; }}
  .badge {{
    display: inline-flex; align-items: center; gap: 6px;
    padding: 4px 10px; border-radius: 999px; font-size: 12px; font-weight: 700;
  }}
  .badge.buy {{ background: var(--green-bg); color: var(--green); border: 1px solid rgba(34,197,94,0.35); }}
  .badge.watch {{ background: var(--amber-bg); color: var(--amber); border: 1px solid rgba(245,158,11,0.35); }}
  .badge.avoid {{ background: var(--red-bg); color: var(--red); border: 1px solid rgba(239,68,68,0.35); }}
  .badge.ok {{ background: var(--green-bg); color: var(--green); border: 1px solid rgba(34,197,94,0.35); }}
  .badge.warn {{ background: var(--red-bg); color: var(--red); border: 1px solid rgba(239,68,68,0.35); }}
  .kpi-grid {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
    gap: 12px; margin-bottom: 18px;
  }}
  .kpi {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    padding: 14px 16px;
  }}
  .kpi .label {{ font-size: 12px; color: var(--muted); }}
  .kpi .val {{ font-size: 24px; font-weight: 700; margin-top: 4px; }}
  .kpi .hint {{ font-size: 11px; color: var(--muted); margin-top: 2px; }}
  .detail-panel {{
    display: grid; grid-template-columns: 1.7fr 1fr; gap: 16px;
    background: var(--panel); border: 1px solid var(--border); border-radius: 14px;
    padding: 18px; margin-bottom: 20px;
  }}
  @media (max-width: 960px) {{ .detail-panel {{ grid-template-columns: 1fr; }} }}
  .chart-header {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline;
    gap: 10px; margin-bottom: 10px;
  }}
  .chart-header h2 {{ margin: 0; font-size: 18px; }}
  .legend {{ display: flex; flex-wrap: wrap; gap: 12px; font-size: 12px; color: var(--muted); }}
  .legend span {{ display: inline-flex; align-items: center; gap: 5px; }}
  .dot {{ width: 10px; height: 3px; border-radius: 2px; display: inline-block; }}
  .chart-box {{
    position: relative; background: #0e1525; border: 1px solid var(--border);
    border-radius: 10px; padding: 8px; overflow: hidden;
  }}
  .tooltip {{
    position: absolute; pointer-events: none; display: none;
    background: rgba(11,16,27,0.95); border: 1px solid var(--border);
    border-radius: 8px; padding: 8px 10px; font-size: 12px; color: var(--text);
    box-shadow: 0 8px 20px rgba(0,0,0,0.45); z-index: 10; white-space: nowrap;
  }}
  .detail-side {{ display: flex; flex-direction: column; gap: 12px; }}
  .mini-card {{
    background: var(--panel-2); border: 1px solid var(--border); border-radius: 10px;
    padding: 12px;
  }}
  .mini-card h3 {{ margin: 0 0 8px 0; font-size: 13px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.5px; }}
  .kv-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 8px; font-size: 13px; }}
  .kv .k {{ color: var(--muted); font-size: 11px; }}
  .kv .v {{ font-weight: 700; }}
  .list {{ margin: 0; padding-left: 18px; font-size: 12.5px; color: var(--text); }}
  .list li {{ margin-bottom: 4px; }}
  .list a {{ color: var(--blue); text-decoration: none; }}
  .list a:hover {{ text-decoration: underline; }}
  .controls {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 10px; margin-bottom: 14px;
  }}
  .tabs {{ display: flex; flex-wrap: wrap; gap: 8px; }}
  .tab {{
    background: var(--panel); color: var(--muted); border: 1px solid var(--border);
    padding: 6px 12px; border-radius: 8px; cursor: pointer; font-size: 13px; font-weight: 600;
  }}
  .tab.active {{ background: var(--accent); color: #fff; border-color: var(--accent); }}
  .search {{
    background: var(--panel); color: var(--text); border: 1px solid var(--border);
    padding: 7px 12px; border-radius: 8px; font-size: 13px; min-width: 220px;
  }}
  .cards {{
    display: grid; grid-template-columns: repeat(auto-fill, minmax(265px, 1fr));
    gap: 12px; margin-bottom: 22px;
  }}
  .card {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    padding: 14px; cursor: pointer; transition: transform 0.12s, border-color 0.12s;
  }}
  .card:hover {{ transform: translateY(-2px); border-color: var(--blue); }}
  .card.selected {{ border-color: var(--accent); box-shadow: 0 0 0 2px rgba(99,102,241,0.35); }}
  .card-top {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; }}
  .sym {{ font-size: 16px; font-weight: 800; }}
  .name {{ font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 160px; }}
  .price-row {{ display: flex; justify-content: space-between; align-items: baseline; margin: 10px 0 6px; }}
  .price {{ font-size: 18px; font-weight: 700; }}
  .chg.up {{ color: var(--green); font-size: 13px; font-weight: 600; }}
  .chg.down {{ color: var(--red); font-size: 13px; font-weight: 600; }}
  .card-meta {{ display: flex; justify-content: space-between; font-size: 11.5px; color: var(--muted); margin-top: 6px; }}
  .flag-pill {{
    margin-top: 6px; font-size: 11px; color: var(--amber); background: var(--amber-bg);
    padding: 2px 7px; border-radius: 6px; display: inline-block;
  }}
  .theme-pill {{
    display: inline-block; font-size: 10.5px; font-weight: 600;
    padding: 2px 7px; border-radius: 6px; margin-top: 5px;
    background: rgba(99,102,241,0.16); color: #a5b4fc; border: 1px solid rgba(99,102,241,0.32);
  }}
  .theme-pill.defensive {{
    background: var(--green-bg); color: var(--green); border-color: rgba(34,197,94,0.35);
  }}
  .theme-pill.crowded {{
    background: var(--amber-bg); color: var(--amber); border-color: rgba(245,158,11,0.35);
  }}
  .macro-radar {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px;
    padding: 12px 16px; margin-bottom: 16px;
  }}
  .macro-radar.ok {{ border-color: rgba(34,197,94,0.4); }}
  .macro-radar.warn {{ border-color: rgba(245,158,11,0.65); background: rgba(245,158,11,0.06); }}
  .macro-radar.danger {{ border-color: rgba(239,68,68,0.75); background: rgba(239,68,68,0.08); }}
  .macro-head {{
    display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center;
    gap: 8px; margin-bottom: 10px;
  }}
  .macro-head h2 {{ margin: 0; font-size: 14px; letter-spacing: 0.2px; }}
  .macro-items {{
    display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 10px;
  }}
  .macro-item {{
    background: var(--panel-2); border: 1px solid var(--border); border-radius: 9px;
    padding: 8px 12px; display: flex; justify-content: space-between; align-items: center; gap: 8px;
  }}
  .macro-item .mk {{ font-size: 11.5px; color: var(--muted); }}
  .macro-item .mv {{ font-size: 15px; font-weight: 700; margin-top: 2px; }}
  .bottom-grid {{ display: grid; grid-template-columns: 1.3fr 1fr; gap: 16px; }}
  @media (max-width: 900px) {{ .bottom-grid {{ grid-template-columns: 1fr; }} }}
  .panel {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 16px;
  }}
  .panel h3 {{ margin: 0 0 12px 0; font-size: 15px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12.5px; }}
  th, td {{ text-align: left; padding: 8px 6px; border-bottom: 1px solid var(--border); }}
  th {{ color: var(--muted); font-weight: 600; }}
  .footer-note {{ margin-top: 18px; font-size: 12px; color: var(--muted); text-align: center; }}
  .header-right {{ display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }}
  .guide-btn {{
    background: var(--panel-2); color: var(--text); border: 1px solid var(--border);
    padding: 6px 12px; border-radius: 999px; cursor: pointer; font-size: 12px; font-weight: 700;
  }}
  .guide-btn:hover {{ border-color: var(--blue); color: var(--blue); }}
  .modal-backdrop {{
    position: fixed; inset: 0; background: rgba(4, 8, 16, 0.78);
    display: none; align-items: center; justify-content: center; padding: 14px; z-index: 100;
  }}
  .modal-backdrop.open {{ display: flex; }}
  .modal {{
    background: var(--panel); border: 1px solid var(--border); border-radius: 14px;
    max-width: 680px; width: 100%; max-height: 86vh; overflow-y: auto;
    padding: 20px; box-shadow: 0 20px 50px rgba(0,0,0,0.6);
  }}
  .modal-head {{
    display: flex; justify-content: space-between; align-items: center;
    border-bottom: 1px solid var(--border); padding-bottom: 10px; margin-bottom: 14px;
  }}
  .modal-head h2 {{ margin: 0; font-size: 17px; }}
  .modal-close {{
    background: transparent; border: 1px solid var(--border); color: var(--muted);
    border-radius: 8px; padding: 4px 10px; cursor: pointer; font-size: 13px;
  }}
  .modal h3 {{ margin: 14px 0 6px; font-size: 14px; color: var(--blue); }}
  .modal p, .modal li {{ font-size: 13px; color: var(--text); }}
  .modal ul, .modal ol {{ margin: 0 0 8px; padding-left: 20px; }}
  @media (max-width: 640px) {{
    .wrap {{ padding: 12px; }}
    .title h1 {{ font-size: 18px; }}
    .kpi-grid {{ grid-template-columns: 1fr 1fr; gap: 8px; }}
    .kpi {{ padding: 10px 12px; }}
    .kpi .val {{ font-size: 20px; }}
    .detail-panel {{ padding: 12px; gap: 12px; }}
    .chart-box {{ padding: 4px; touch-action: pan-y; }}
    #mainChart {{ height: 240px; }}
    .tabs {{ flex-wrap: nowrap; overflow-x: auto; -webkit-overflow-scrolling: touch; padding-bottom: 4px; width: 100%; }}
    .tab {{ flex: 0 0 auto; padding: 8px 12px; }}
    .search {{ width: 100%; min-width: 0; padding: 10px 12px; font-size: 16px; }}
    .cards {{ grid-template-columns: 1fr; gap: 10px; }}
    .kv-grid {{ grid-template-columns: 1fr; }}
    table {{ font-size: 11.5px; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <div class="header">
    <div class="title">
      <h1>5-Agent Stock Signal &amp; Paper Trading Dashboard</h1>
      <div class="sub" id="runMeta"></div>
    </div>
    <div class="header-right">
      <div id="verifierBadge"></div>
      <button class="guide-btn" onclick="openGuide()">？ 見方ガイド</button>
    </div>
  </div>

  <div class="macro-radar ok" id="macroRadar"></div>

  <div class="kpi-grid" id="kpiGrid"></div>

  <div class="detail-panel">
    <div>
      <div class="chart-header">
        <div>
          <h2 id="detailTitle">-</h2>
          <div class="sub" id="detailSub" style="font-size:12.5px;color:var(--muted);"></div>
        </div>
        <div class="legend">
          <span><i class="dot" style="background:#38bdf8;"></i>終値</span>
          <span><i class="dot" style="background:#22c55e;"></i>SMA20</span>
          <span><i class="dot" style="background:#f59e0b;"></i>SMA50</span>
          <span><i class="dot" style="background:#4ade80;height:2px;"></i>TP</span>
          <span><i class="dot" style="background:#ef4444;height:2px;"></i>SL</span>
        </div>
      </div>
      <div class="chart-box" id="chartBox">
        <svg id="mainChart" viewBox="0 0 760 320" width="100%" height="320"></svg>
        <div class="tooltip" id="chartTooltip"></div>
      </div>
    </div>
    <div class="detail-side" id="detailSide"></div>
  </div>

  <div class="controls">
    <div class="tabs" id="filterTabs"></div>
    <input type="text" class="search" id="searchInput" placeholder="銘柄コード・名前・テーマで検索 (例: AAPL, 電力, トヨタ)" />
  </div>

  <div class="cards" id="stockCards"></div>

  <div class="bottom-grid">
    <div class="panel">
      <h3>ペーパートレード（仮想運用ポジション）</h3>
      <div id="portfolioTable"></div>
    </div>
    <div class="panel">
      <h3 id="verifierTitle">独立 Skeptic / Verifier 監査チェック（全10項目）</h3>
      <ul class="list" id="verifierList"></ul>
    </div>
  </div>

  <div class="footer-note">
    ※ 本ダッシュボードは情報整理およびペーパートレード検証用です。投資の最終判断はご自身で行ってください。
  </div>
</div>

<div class="modal-backdrop" id="guideModal" onclick="if(event.target===this) closeGuide();">
  <div class="modal">
    <div class="modal-head">
      <h2>ダッシュボードの見方ガイド（毎朝5分）</h2>
      <button class="modal-close" onclick="closeGuide()">閉じる</button>
    </div>
    <h3>1. 毎朝のチェック手順（4ステップ）</h3>
    <ol>
      <li>右上が緑の <strong>VERIFIER APPROVED</strong> であることを確認（赤の日はデータ異常のため何もしない）。</li>
      <li>下のタブで <strong>BUY</strong> をタップして買い候補だけを見る。</li>
      <li>銘柄カードをタップし、上のチャート・<strong>1年BT</strong>・<strong>最新ニュース</strong>を確認する。</li>
      <li>一番下の「ペーパートレード」で仮想保有銘柄の損益と TP/SL までの距離を確認する。</li>
    </ol>
    <h3>2. チャートの線の意味（指でなぞると日付・価格表示）</h3>
    <ul>
      <li><strong style="color:#38bdf8;">水色実線</strong>: 終値（毎日の株価）</li>
      <li><strong style="color:#22c55e;">緑点線 (SMA20)</strong> / <strong style="color:#f59e0b;">黄点線 (SMA50)</strong>: 短期・中期の平均株価。終値 &gt; 緑 &gt; 黄 で右肩上がりが理想。</li>
      <li><strong style="color:#4ade80;">緑横線 (TP)</strong>: 利確目安ライン ／ <strong style="color:#ef4444;">赤横線 (SL)</strong>: 損切り防衛ライン</li>
    </ul>
    <h3>3. 判定バッジと主要指標</h3>
    <ul>
      <li><strong>BUY（緑）</strong>: 全基準に合格 ／ <strong>WATCH（黄）</strong>: 様子見・警戒フラグあり ／ <strong>AVOID（赤）</strong>: 見送り</li>
      <li><strong>R:R (1:1.75)</strong>: 損1に対して利確1.75の設計。勝率40%前後でもトータルプラスを狙える比率。</li>
      <li><strong>1年BT</strong>: 過去1年の相性テスト。大きくマイナスの銘柄は BUY でも慎重に判断。</li>
      <li><strong>RSI14</strong>: 45〜65 が健全圏。72以上は高値掴み防止のため自動で BUY 除外。</li>
    </ul>
    <h3>4. 実運用（Phase 2a）へ進む卒業目安（1ヶ月版）</h3>
    <p>過去5年検証（未知1.5年 Calmar 1.15）はクリア済み。残りは <strong>累計15営業日の安定稼働（承認率90%以上）＆ 全体損益 -8%以内</strong> を達成したら、超少額の実運用へ移行します。</p>
  </div>
</div>

<script>
function openGuide() {{ document.getElementById("guideModal").classList.add("open"); }}
function closeGuide() {{ document.getElementById("guideModal").classList.remove("open"); }}
const DATA = {data_json};
let currentFilter = "ALL";
let searchQuery = "";
let selectedSymbol = DATA.signals.length ? DATA.signals[0].symbol : null;

const fmt = (n) => (n === null || n === undefined) ? "-" : Number(n).toLocaleString("en-US", {{ maximumFractionDigits: 2 }});
const esc = (s) => String(s || "").replace(/[&<>"']/g, m => ({{"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}})[m]);

function renderMacroRadar() {{
  const el = document.getElementById("macroRadar");
  const m = DATA.macro;
  if (!m) {{
    el.style.display = "none";
    return;
  }}
  el.className = "macro-radar " + (m.danger_active ? "danger" : (m.warning_active ? "warn" : "ok"));
  const overallBadge = m.danger_active
    ? `<span class="badge avoid">DANGER 危険警戒</span>`
    : (m.warning_active ? `<span class="badge watch">WARN 警戒点灯</span>` : `<span class="badge ok">ALL CLEAR 正常圏</span>`);
  const statusBadge = (st) => {{
    if (st === "DANGER") return `<span class="badge avoid">危険</span>`;
    if (st === "WARN") return `<span class="badge watch">警戒</span>`;
    if (st === "N/A") return `<span class="badge" style="color:var(--muted);border:1px solid var(--border);">N/A</span>`;
    return `<span class="badge ok">正常</span>`;
  }};
  const tnxVal = (m.us10y_yield !== null && m.us10y_yield !== undefined) ? `${{Number(m.us10y_yield).toFixed(2)}}%` : "N/A";
  const wtiVal = (m.wti_oil !== null && m.wti_oil !== undefined) ? `$${{Number(m.wti_oil).toFixed(2)}}` : "N/A";
  const capexList = m.capex_cut_symbols || [];
  const capexVal = capexList.length ? `${{capexList.length}}件 (${{esc(capexList.join(", "))}})` : "0件";

  el.innerHTML = `
    <div class="macro-head">
      <h2>2027 機関投資家マクロ警告レーダー（ウォール街14社・3大トリガー）</h2>
      ${{overallBadge}}
    </div>
    <div class="macro-items">
      <div class="macro-item">
        <div><div class="mk">米10年債利回り (^TNX) / 警戒 4.85%</div><div class="mv">${{tnxVal}}</div></div>
        ${{statusBadge(m.us10y_status)}}
      </div>
      <div class="macro-item">
        <div><div class="mk">WTI原油先物 (CL=F) / 警戒 $105</div><div class="mv">${{wtiVal}}</div></div>
        ${{statusBadge(m.wti_status)}}
      </div>
      <div class="macro-item">
        <div><div class="mk">Big Tech CapEx削減警戒 (6社監視)</div><div class="mv">${{capexVal}}</div></div>
        ${{statusBadge(m.capex_cut_status)}}
      </div>
    </div>
  `;
}}

function renderHeader() {{
  document.getElementById("runMeta").textContent =
    `Run ID: ${{DATA.run_id}} | 更新 (UTC): ${{DATA.created_at.slice(0,19).replace("T"," ")}} | 監視銘柄: ${{DATA.signals.length}}`;
  document.getElementById("verifierBadge").innerHTML = DATA.approved
    ? `<span class="badge ok">VERIFIER APPROVED (Iter ${{DATA.iteration}})</span>`
    : `<span class="badge warn">VERIFIER NEEDS REVIEW (Iter ${{DATA.iteration}})</span>`;

  const buys = DATA.signals.filter(s => s.action === "BUY").length;
  const watches = DATA.signals.filter(s => s.action === "WATCH").length;
  const avoids = DATA.signals.filter(s => s.action === "AVOID").length;
  const stats = DATA.ledger.stats || {{}};
  const closedCount = stats.closed_count || 0;
  const activeDays = DATA.active_days || 1;
  const targetDays = DATA.target_days || 15;
  const maxPos = DATA.max_positions || 10;
  const pctPhase1 = Math.min(100, Math.round((activeDays / targetDays) * 100));

  document.getElementById("kpiGrid").innerHTML = `
    <div class="kpi"><div class="label">BUY 候補（検証済み）</div><div class="val" style="color:var(--green)">${{buys}}</div><div class="hint">WATCH ${{watches}} / AVOID ${{avoids}}</div></div>
    <div class="kpi"><div class="label">仮想保有ポジション</div><div class="val">${{stats.open_count || 0}} / ${{maxPos}}</div><div class="hint">決済済み: ${{closedCount}}回（SL 2.5x / TP 5.5x）</div></div>
    <div class="kpi"><div class="label">ペーパートレード勝率</div><div class="val">${{stats.win_rate_pct || 0}}%</div><div class="hint">5年BT未知1.5年: +23.4% / Calmar 1.15</div></div>
    <div class="kpi"><div class="label">Phase 1 卒業進捗</div><div class="val">${{pctPhase1}}%</div><div class="hint">${{activeDays}} / ${{targetDays}} 営業日（12月末目標）</div></div>
  `;
}}

function renderTabs() {{
  const tabs = [
    ["ALL", `すべて (${{DATA.signals.length}})`],
    ["BUY", `BUY (${{DATA.signals.filter(s => s.action === "BUY").length}})`],
    ["CORE_2027", `2027本命 (${{DATA.signals.filter(s => s.core_2027).length}})`],
    ["WATCH", `WATCH (${{DATA.signals.filter(s => s.action === "WATCH").length}})`],
    ["AVOID", `AVOID (${{DATA.signals.filter(s => s.action === "AVOID").length}})`],
    ["JP", `日本株 (${{DATA.signals.filter(s => s.market === "JP").length}})`],
    ["US", `米国株 (${{DATA.signals.filter(s => s.market === "US").length}})`],
  ];
  const container = document.getElementById("filterTabs");
  container.innerHTML = tabs.map(([k, label]) =>
    `<button class="tab ${{currentFilter === k ? "active" : ""}}" onclick="setFilter('${{k}}')">${{label}}</button>`
  ).join("");
}}

function setFilter(k) {{
  currentFilter = k;
  renderTabs();
  renderCards();
}}

function sparklineSvg(hist, action) {{
  if (!hist || hist.length < 2) return `<svg width="100%" height="44"></svg>`;
  const pts = hist.slice(-60);
  const vals = pts.map(p => p.c);
  const min = Math.min(...vals), max = Math.max(...vals);
  const span = (max - min) || 1;
  const W = 230, H = 44, pad = 4;
  const coords = pts.map((p, i) => {{
    const x = pad + (i / (pts.length - 1)) * (W - pad * 2);
    const y = H - pad - ((p.c - min) / span) * (H - pad * 2);
    return `${{x.toFixed(1)}},${{y.toFixed(1)}}`;
  }}).join(" ");
  const color = action === "BUY" ? "#22c55e" : (action === "WATCH" ? "#f59e0b" : "#94a3b8");
  return `<svg viewBox="0 0 ${{W}} ${{H}}" width="100%" height="44" style="display:block;">
    <polyline fill="none" stroke="${{color}}" stroke-width="2" points="${{coords}}" />
  </svg>`;
}}

function themePillHtml(s) {{
  const label = s.theme_short_label || s.theme_label || s.theme || "";
  if (!label) return "";
  const extraCls = s.defensive ? "defensive" : (s.crowded_group === "BIG_TECH_AI" ? "crowded" : "");
  return `<div class="theme-pill ${{extraCls}}">${{esc(label)}}</div>`;
}}

function renderCards() {{
  const q = searchQuery.trim().toLowerCase();
  const filtered = DATA.signals.filter(s => {{
    if (currentFilter === "BUY" || currentFilter === "WATCH" || currentFilter === "AVOID") {{
      if (s.action !== currentFilter) return false;
    }} else if (currentFilter === "CORE_2027") {{
      if (!s.core_2027) return false;
    }} else if (currentFilter === "JP" || currentFilter === "US") {{
      if (s.market !== currentFilter) return false;
    }}
    if (q) {{
      const hay = `${{s.symbol}} ${{s.name}} ${{s.theme_label || ""}} ${{s.theme_short_label || ""}}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }}
    return true;
  }});

  document.getElementById("stockCards").innerHTML = filtered.map(s => {{
    const cls = s.action.toLowerCase();
    const chgCls = s.change_1d_pct >= 0 ? "up" : "down";
    const bt = s.backtest || {{}};
    const flagHtml = (s.risk_flags && s.risk_flags.length)
      ? `<div class="flag-pill">警戒: ${{esc(s.risk_flags[0])}}</div>` : "";
    return `
      <div class="card ${{s.symbol === selectedSymbol ? "selected" : ""}}" onclick="selectStock('${{esc(s.symbol)}}')">
        <div class="card-top">
          <div>
            <div class="sym">${{esc(s.symbol)}} <span style="font-size:11px;color:var(--muted);font-weight:600;">${{esc(s.market)}}</span></div>
            <div class="name">${{esc(s.name)}}</div>
          </div>
          <span class="badge ${{cls}}">${{esc(s.action)}}</span>
        </div>
        ${{themePillHtml(s)}}
        <div class="price-row">
          <div class="price">${{fmt(s.close)}} <span style="font-size:11px;color:var(--muted);">${{esc(s.currency)}}</span></div>
          <div class="chg ${{chgCls}}">${{s.change_1d_pct >= 0 ? "+" : ""}}${{s.change_1d_pct}}%</div>
        </div>
        ${{sparklineSvg(s.history, s.action)}}
        <div class="card-meta">
          <span>スコア: <strong>${{s.confidence_score}}</strong></span>
          <span>RSI: ${{s.rsi14}}</span>
          <span>1年BT: ${{(bt.total_return_pct || 0) >= 0 ? "+" : ""}}${{bt.total_return_pct || 0}}%</span>
        </div>
        ${{flagHtml}}
      </div>
    `;
  }}).join("");
}}

function selectStock(sym) {{
  selectedSymbol = sym;
  renderCards();
  renderDetail();
}}

function renderDetail() {{
  const s = DATA.signals.find(x => x.symbol === selectedSymbol) || DATA.signals[0];
  if (!s) return;

  const cls = s.action.toLowerCase();
  const themeBadge = s.theme_label
    ? `<span class="theme-pill ${{s.defensive ? "defensive" : (s.crowded_group === "BIG_TECH_AI" ? "crowded" : "")}}" style="margin-left:6px;">${{esc(s.theme_label)}}</span>`
    : "";
  document.getElementById("detailTitle").innerHTML =
    `${{esc(s.symbol)}} <span style="font-weight:400;color:var(--muted);font-size:15px;">${{esc(s.name)}}</span> <span class="badge ${{cls}}" style="margin-left:6px;">${{esc(s.action)}}</span>${{themeBadge}}`;
  document.getElementById("detailSub").textContent =
    `終値: ${{fmt(s.close)}} ${{s.currency}} (${{s.change_1d_pct >= 0 ? "+" : ""}}${{s.change_1d_pct}}%) | トレンド: ${{s.trend}} | RSI14: ${{s.rsi14}} | ニュース: ${{s.news_sentiment}}`;

  // Draw Main SVG Chart
  const svg = document.getElementById("mainChart");
  const hist = s.history || [];
  if (hist.length < 2) {{
    svg.innerHTML = `<text x="380" y="160" fill="#8fa1c2" text-anchor="middle">チャートデータなし</text>`;
  }} else {{
    const W = 760, H = 320, padL = 58, padR = 72, padT = 20, padB = 30;
    const vals = [];
    hist.forEach(p => {{
      vals.push(p.c);
      if (p.s20) vals.push(p.s20);
      if (p.s50) vals.push(p.s50);
    }});
    if (s.stop_loss) vals.push(s.stop_loss);
    if (s.take_profit) vals.push(s.take_profit);
    const min = Math.min(...vals) * 0.985;
    const max = Math.max(...vals) * 1.015;
    const span = (max - min) || 1;
    const xOf = (i) => padL + (i / (hist.length - 1)) * (W - padL - padR);
    const yOf = (v) => H - padB - ((v - min) / span) * (H - padT - padB);

    let grid = "";
    for (let g = 0; g <= 4; g++) {{
      const v = min + (span * g) / 4;
      const y = yOf(v);
      grid += `<line x1="${{padL}}" y1="${{y}}" x2="${{W - padR}}" y2="${{y}}" stroke="#1f2d47" stroke-dasharray="3,3" />`;
      grid += `<text x="${{padL - 8}}" y="${{y + 4}}" fill="#8fa1c2" font-size="11" text-anchor="end">${{fmt(v)}}</text>`;
    }}
    // X axis labels (start, mid, end)
    const idxs = [0, Math.floor(hist.length / 2), hist.length - 1];
    idxs.forEach(idx => {{
      grid += `<text x="${{xOf(idx)}}" y="${{H - 8}}" fill="#8fa1c2" font-size="11" text-anchor="middle">${{hist[idx].d}}</text>`;
    }});

    const linePts = (key) => hist
      .map((p, i) => p[key] !== null && p[key] !== undefined ? `${{xOf(i).toFixed(1)}},${{yOf(p[key]).toFixed(1)}}` : null)
      .filter(Boolean).join(" ");

    const closePts = linePts("c");
    const areaPts = `${{xOf(0).toFixed(1)}},${{H - padB}} ${{closePts}} ${{xOf(hist.length - 1).toFixed(1)}},${{H - padB}}`;

    let levels = "";
    if (s.take_profit) {{
      const y = yOf(s.take_profit);
      levels += `<line x1="${{padL}}" y1="${{y}}" x2="${{W - padR}}" y2="${{y}}" stroke="#4ade80" stroke-width="1.3" stroke-dasharray="5,4" />`;
      levels += `<text x="${{W - padR + 6}}" y="${{y + 4}}" fill="#4ade80" font-size="11" font-weight="700">TP ${{fmt(s.take_profit)}}</text>`;
    }}
    if (s.stop_loss) {{
      const y = yOf(s.stop_loss);
      levels += `<line x1="${{padL}}" y1="${{y}}" x2="${{W - padR}}" y2="${{y}}" stroke="#ef4444" stroke-width="1.3" stroke-dasharray="5,4" />`;
      levels += `<text x="${{W - padR + 6}}" y="${{y + 4}}" fill="#ef4444" font-size="11" font-weight="700">SL ${{fmt(s.stop_loss)}}</text>`;
    }}

    svg.innerHTML = `
      <defs>
        <linearGradient id="areaGrad" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stop-color="#38bdf8" stop-opacity="0.28" />
          <stop offset="100%" stop-color="#38bdf8" stop-opacity="0.01" />
        </linearGradient>
      </defs>
      ${{grid}}
      <polygon points="${{areaPts}}" fill="url(#areaGrad)" />
      <polyline fill="none" stroke="#f59e0b" stroke-width="1.4" stroke-dasharray="4,3" points="${{linePts("s50")}}" />
      <polyline fill="none" stroke="#22c55e" stroke-width="1.5" stroke-dasharray="4,3" points="${{linePts("s20")}}" />
      <polyline fill="none" stroke="#38bdf8" stroke-width="2.2" points="${{closePts}}" />
      ${{levels}}
      <line id="hoverLine" x1="0" y1="${{padT}}" x2="0" y2="${{H - padB}}" stroke="#94a3b8" stroke-dasharray="2,2" style="display:none;" />
      <circle id="hoverDot" cx="0" cy="0" r="4.5" fill="#38bdf8" stroke="#fff" stroke-width="1.5" style="display:none;" />
    `;

    const tip = document.getElementById("chartTooltip");
    const showPoint = (clientX, clientY) => {{
      const rect = svg.getBoundingClientRect();
      const relX = ((clientX - rect.left) / rect.width) * W;
      const ratio = Math.max(0, Math.min(1, (relX - padL) / (W - padL - padR)));
      const idx = Math.round(ratio * (hist.length - 1));
      const p = hist[idx];
      const cx = xOf(idx), cy = yOf(p.c);
      const hl = document.getElementById("hoverLine");
      const hd = document.getElementById("hoverDot");
      hl.setAttribute("x1", cx); hl.setAttribute("x2", cx); hl.style.display = "block";
      hd.setAttribute("cx", cx); hd.setAttribute("cy", cy); hd.style.display = "block";
      tip.style.display = "block";
      tip.innerHTML = `<strong>${{p.d}}</strong><br>終値: ${{fmt(p.c)}}<br>SMA20: ${{fmt(p.s20)}} / SMA50: ${{fmt(p.s50)}}`;
      const leftPx = Math.min(rect.width - 175, Math.max(8, clientX - rect.left + 12));
      const topPx = Math.max(8, clientY - rect.top - 58);
      tip.style.left = leftPx + "px";
      tip.style.top = topPx + "px";
    }};
    const hidePoint = () => {{
      tip.style.display = "none";
      const hl = document.getElementById("hoverLine");
      const hd = document.getElementById("hoverDot");
      if (hl) hl.style.display = "none";
      if (hd) hd.style.display = "none";
    }};
    svg.onmousemove = (e) => showPoint(e.clientX, e.clientY);
    svg.onmouseleave = hidePoint;
    svg.ontouchstart = (e) => {{
      if (e.touches && e.touches[0]) showPoint(e.touches[0].clientX, e.touches[0].clientY);
    }};
    svg.ontouchmove = (e) => {{
      if (e.touches && e.touches[0]) showPoint(e.touches[0].clientX, e.touches[0].clientY);
    }};
    svg.ontouchend = hidePoint;
  }}

  const bt = s.backtest || {{}};
  const newsHtml = (s.top_headlines && s.top_headlines.length)
    ? s.top_headlines.map(h => `<li>[${{esc(h.sentiment)}}] <a href="${{esc(h.link)}}" target="_blank" rel="noopener">${{esc(h.title)}}</a></li>`).join("")
    : "<li>直近ニュースなし</li>";
  const reasonHtml = (s.technical_reasons || []).map(r => `<li>${{esc(r)}}</li>`).join("");

  document.getElementById("detailSide").innerHTML = `
    <div class="mini-card">
      <h3>リスク管理＆1年バックテスト</h3>
      <div class="kv-grid">
        <div class="kv"><div class="k">Entry / 損切り(SL)</div><div class="v">${{fmt(s.entry_price)}} / <span style="color:var(--red)">${{fmt(s.stop_loss)}}</span></div></div>
        <div class="kv"><div class="k">利確目安(TP) / R:R</div><div class="v"><span style="color:var(--green)">${{fmt(s.take_profit)}}</span> / 1:${{s.risk_reward || "-"}}</div></div>
        <div class="kv"><div class="k">1年BT 勝率 (回数)</div><div class="v">${{bt.win_rate_pct || 0}}% (${{bt.trades || 0}}回)</div></div>
        <div class="kv"><div class="k">1年BT 収益率 / 最大DD</div><div class="v">${{(bt.total_return_pct || 0) >= 0 ? "+" : ""}}${{bt.total_return_pct || 0}}% / -${{bt.max_drawdown_pct || 0}}%</div></div>
      </div>
    </div>
    <div class="mini-card">
      <h3>テクニカル根拠</h3>
      <ul class="list">${{reasonHtml}}</ul>
    </div>
    <div class="mini-card">
      <h3>最新ニュース (${{esc(s.news_sentiment)}})</h3>
      <ul class="list">${{newsHtml}}</ul>
    </div>
  `;
}}

function renderBottom() {{
  const openPos = Object.values(DATA.ledger.open_positions || {{}});
  document.getElementById("portfolioTable").innerHTML = openPos.length === 0
    ? `<p style="color:var(--muted);font-size:13px;">現在保有中の仮想ポジションはありません。</p>`
    : `<table>
        <tr><th>銘柄</th><th>Entry</th><th>現在値 (損益)</th><th>SL</th><th>TP</th></tr>
        ${{openPos.map(p => `
          <tr onclick="selectStock('${{esc(p.symbol)}}')" style="cursor:pointer;">
            <td><strong>${{esc(p.symbol)}}</strong> ${{esc(p.name)}}</td>
            <td>${{fmt(p.entry_price)}}</td>
            <td style="color:${{p.unrealized_pnl_pct >= 0 ? "var(--green)" : "var(--red)"}}">${{fmt(p.last_price)}} (${{p.unrealized_pnl_pct >= 0 ? "+" : ""}}${{p.unrealized_pnl_pct}}%)</td>
            <td>${{fmt(p.stop_loss)}}</td>
            <td>${{fmt(p.take_profit)}}</td>
          </tr>
        `).join("")}}
      </table>`;

  document.getElementById("verifierTitle").textContent =
    `独立 Skeptic / Verifier 監査チェック（全${{DATA.checks.length}}項目）`;
  document.getElementById("verifierList").innerHTML = DATA.checks.map(c =>
    `<li><strong style="color:${{c.passed ? "var(--green)" : "var(--red)"}}">[${{c.passed ? "PASS" : "FAIL"}}]</strong> ${{esc(c.name)}}: <span style="color:var(--muted)">${{esc(c.detail)}}</span></li>`
  ).join("");
}}

document.getElementById("searchInput").addEventListener("input", (e) => {{
  searchQuery = e.target.value;
  renderCards();
}});

renderHeader();
renderMacroRadar();
renderTabs();
renderCards();
renderDetail();
renderBottom();
</script>
</body>
</html>
"""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(html, encoding="utf-8")
    return output_path
