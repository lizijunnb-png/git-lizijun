"""LLM 服务并发/吞吐压测：python bench_llm.py [baseUrl ...]

对每个服务测并发 1/2/4/8（各 8 个请求），输出：
- 单路 tok/s（并发1时）
- 各并发下的平均延迟、总吞吐 tok/s、吞吐效率（相对 单路×并发）
用法示例：
  python bench_llm.py http://192.168.2.44:8001 http://192.168.2.44:8003
"""
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

DEFAULTS = [
    ("qwen2.5-VL-32B", "http://192.168.2.44:8001", "/model"),
    ("OmniEdu-9B", "http://192.168.2.44:8003", "omniedu-9b"),
]
PROMPT = "请用三句话解释什么是光合作用。"
MAX_TOKENS = 256
ROUNDS = 8           # 每个并发档位总共发多少个请求
LEVELS = [1, 2, 4, 8]  # 并发档位


def one_request(base_url: str, model: str, timeout: float = 180) -> dict:
    """发一个请求，返回 (耗时s, completion_tokens)。"""
    t0 = time.time()
    r = httpx.post(f"{base_url}/v1/chat/completions",
                   json={"model": model,
                         "messages": [{"role": "user", "content": PROMPT}],
                         "max_tokens": MAX_TOKENS, "temperature": 0},
                   timeout=timeout)
    r.raise_for_status()
    dt = time.time() - t0
    usage = r.json().get("usage") or {}
    return dt, usage.get("completion_tokens", 0)


def bench_level(base_url: str, model: str, workers: int) -> dict:
    """并发 workers，共发 ROUNDS 个请求。"""
    lats, toks, t0 = [], 0, time.time()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futs = [pool.submit(one_request, base_url, model) for _ in range(ROUNDS)]
        for f in futs:
            dt, n = f.result()
            lats.append(dt)
            toks += n
    wall = time.time() - t0
    return {"workers": workers, "wall": wall, "toks": toks,
            "throughput": toks / wall,
            "avg_lat": sum(lats) / len(lats),
            "max_lat": max(lats)}


ALL_RESULTS = []  # [(name, base_url, model, single, rows)]


def bench_service(name: str, base_url: str, model: str):
    print(f"\n===== {name}  {base_url}  (model={model}) =====")
    # 就绪检查
    try:
        httpx.get(f"{base_url}/v1/models", timeout=5).raise_for_status()
    except Exception as e:  # noqa: BLE001
        print(f"服务不可达，跳过: {e}")
        return
    single = None
    rows = []
    for w in LEVELS:
        r = bench_level(base_url, model, w)
        if w == 1:
            single = r["throughput"]
        r["eff"] = r["throughput"] / (single * w) if single and w > 1 else 1.0
        rows.append(r)
        print(f"并发={w}: 总耗时 {r['wall']:5.1f}s | 生成 {r['toks']:5d} tok | "
              f"吞吐 {r['throughput']:6.1f} tok/s | 平均延迟 {r['avg_lat']:5.1f}s | "
              f"最大延迟 {r['max_lat']:5.1f}s | 吞吐效率 {r['eff']*100:5.1f}%")
    print(f"\n结论: 单路速度 ≈ {single:.1f} tok/s；"
          f"最佳并发档 ≈ {max(rows, key=lambda r: r['throughput'])['workers']}（吞吐最高）")
    ALL_RESULTS.append((name, base_url, model, single, rows))


def render_html(path: str, dark: bool = False):
    """生成浅色系 HTML 报告（ECharts 图表 + 表格）；dark=True 时用深色主题。"""
    import datetime
    import json

    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    cards, charts, tables = "", "", ""
    # 浅色主题配色：白卡片 + 深色文字 + 青绿/紫强调
    palette = ["#0891B2", "#7C3AED", "#059669", "#D97706"]

    for idx, (name, url, model, single, rows) in enumerate(ALL_RESULTS):
        color = palette[idx % len(palette)]
        ext = name + (f" · {model}" if model not in name else "")
        best = max(rows, key=lambda r: r["throughput"])
        cards += f"""
        <div class="card">
          <div class="card-title"><span class="dot" style="background:{color}"></span>{ext}</div>
          <div class="url">{url}</div>
          <div class="metrics">
            <div class="metric"><div class="mv">{single:.1f}</div><div class="mk">单路 tok/s</div></div>
            <div class="metric"><div class="mv">{best['throughput']:.1f}</div><div class="mk">峰值吞吐 tok/s</div></div>
            <div class="metric"><div class="mv">{best['workers']}</div><div class="mk">最佳并发档</div></div>
            <div class="metric"><div class="mv">{min(r['eff'] for r in rows if r['workers']>1)*100:.0f}%</div><div class="mk">最低吞吐效率</div></div>
          </div>
        </div>"""
        cid = f"chart{idx}"
        data = [{"w": r["workers"], "tp": round(r["throughput"], 1),
                 "lat": round(r["avg_lat"], 1), "eff": round(r["eff"] * 100, 1)}
                for r in rows]
        charts += f'<div class="card chart-card"><div class="card-title"><span class="dot" style="background:{color}"></span>{ext} · 吞吐 / 延迟 / 效率</div><div id="{cid}" class="chart"></div></div>'
        charts += f'<script>drawChart("{cid}", {json.dumps(data)}, "{color}");</script>'
        tr = "".join(
            f"<tr><td>{r['workers']}</td><td>{r['throughput']:.1f}</td>"
            f"<td>{r['avg_lat']:.1f}</td><td>{r['max_lat']:.1f}</td>"
            f"<td>{r['toks']}</td><td>{r['eff']*100:.1f}%</td></tr>"
            for r in rows)
        tables += f"""
        <div class="card">
          <div class="card-title"><span class="dot" style="background:{color}"></span>{ext} · 明细</div>
          <table>
            <tr><th>并发</th><th>吞吐 (tok/s)</th><th>平均延迟 (s)</th><th>最大延迟 (s)</th><th>生成 token</th><th>吞吐效率</th></tr>
            {tr}
          </table>
          <div class="note">吞吐效率 = 实测吞吐 ÷（单路速度 × 并发数），越接近 100% 说明并发扩容越线性。</div>
        </div>"""

    t = THEMES["dark" if dark else "light"]
    html = f"""<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LLM 并发压测报告 · {now}</title>
<script src="https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js"></script>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ background:{t['bg']}; color:{t['text']}; font-family:'Segoe UI','Microsoft YaHei',sans-serif; padding:32px; }}
  h1 {{ font-size:22px; font-weight:600; color:{t['title']}; letter-spacing:.3px; }}
  .sub {{ color:{t['dim']}; font-size:13px; margin:6px 0 28px; }}
  .sub b {{ color:{t['accent']}; font-weight:600; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(340px,1fr)); gap:16px; }}
  .card {{ background:{t['card']}; border:1px solid {t['border']}; border-radius:12px; padding:18px 20px; {t['shadow']} }}
  .card-title {{ font-size:15px; font-weight:600; color:{t['title']}; display:flex; align-items:center; gap:8px; }}
  .dot {{ width:9px; height:9px; border-radius:50%; display:inline-block; }}
  .url {{ font-size:12px; color:{t['dim']}; margin:6px 0 14px; font-family:Consolas,monospace; }}
  .metrics {{ display:grid; grid-template-columns:repeat(4,1fr); gap:10px; }}
  .metric {{ background:{t['metric']}; border-radius:8px; padding:12px 8px; text-align:center; }}
  .mv {{ font-size:20px; font-weight:700; color:{t['accent']}; }}
  .mk {{ font-size:11px; color:{t['dim']}; margin-top:4px; }}
  .chart {{ width:100%; height:300px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; margin-top:10px; }}
  th {{ text-align:left; color:{t['dim']}; font-weight:500; padding:8px 10px; border-bottom:1px solid {t['border']}; }}
  td {{ padding:8px 10px; border-bottom:1px solid {t['rowline']}; color:{t['text']}; }}
  tr:hover td {{ background:{t['hover']}; }}
  .note {{ font-size:12px; color:{t['dim']}; margin-top:10px; line-height:1.6; }}
  @media (max-width:720px) {{ body {{ padding:16px; }} .metrics {{ grid-template-columns:repeat(2,1fr); }} }}
</style>
</head>
<body>
  <h1>LLM 服务并发压测报告</h1>
  <div class="sub">测试时间 <b>{now}</b> · 每档并发 {ROUNDS} 个请求 × 最长 {MAX_TOKENS} token · 并发档位 {LEVELS} · 客户端从本机直连服务</div>
  <div class="grid">{cards}</div>
  <div class="grid" style="margin-top:16px">{charts}</div>
  <div class="grid" style="margin-top:16px">{tables}</div>
<script>
function drawChart(id, data, color) {{
  const el = document.getElementById(id);
  if (!el || typeof echarts === 'undefined') return;
  const c = echarts.init(el);
  c.setOption({{
    backgroundColor: 'transparent',
    tooltip: {{ trigger: 'axis' }},
    legend: {{ data: ['吞吐 tok/s', '平均延迟 s', '吞吐效率 %'], textStyle: {{ color: '{t['dim']}', fontSize: 12 }}, top: 0 }},
    grid: {{ left: 50, right: 20, top: 36, bottom: 28 }},
    xAxis: {{ type: 'category', data: data.map(d => d.w + ' 并发'), axisLine: {{ lineStyle: {{ color: '{t['axis']}' }} }}, axisLabel: {{ color: '{t['dim']}' }} }},
    yAxis: [
      {{ type: 'value', name: 'tok/s', nameTextStyle: {{ color: '{t['dim']}' }}, axisLabel: {{ color: '{t['dim']}' }}, splitLine: {{ lineStyle: {{ color: '{t['split']}' }} }} }},
      {{ type: 'value', name: 's / %', nameTextStyle: {{ color: '{t['dim']}' }}, axisLabel: {{ color: '{t['dim']}' }}, splitLine: {{ show: false }} }}
    ],
    series: [
      {{ name: '吞吐 tok/s', type: 'bar', barWidth: 26, itemStyle: {{ color: color, borderRadius: [4,4,0,0] }}, data: data.map(d => d.tp) }},
      {{ name: '平均延迟 s', type: 'line', yAxisIndex: 1, itemStyle: {{ color: '{t['warn']}' }}, lineStyle: {{ width: 2 }}, symbolSize: 6, data: data.map(d => d.lat) }},
      {{ name: '吞吐效率 %', type: 'line', yAxisIndex: 1, itemStyle: {{ color: '{t['ok']}' }}, lineStyle: {{ width: 2, type: 'dashed' }}, symbolSize: 6, data: data.map(d => d.eff) }}
    ]
  }});
  window.addEventListener('resize', () => c.resize());
}}
</script>
</body>
</html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"\nHTML 报告已生成: {path}（{'深色' if dark else '浅色'}主题）")


THEMES = {
    "light": {
        "bg": "#F6F8FB", "card": "#FFFFFF", "border": "#E5E9F0", "text": "#1F2937",
        "title": "#0F172A", "dim": "#6B7280", "accent": "#0891B2", "metric": "#F1F5F9",
        "axis": "#CBD5E1", "split": "#EEF2F6", "rowline": "#F1F5F9", "hover": "#F8FAFC",
        "warn": "#D97706", "ok": "#059669",
        "shadow": "box-shadow:0 1px 3px rgba(15,23,42,.06), 0 1px 2px rgba(15,23,42,.04);",
    },
    "dark": {
        "bg": "#0B1120", "card": "#1E293B", "border": "#334155", "text": "#E5E7EB",
        "title": "#F9FAFB", "dim": "#94A3B8", "accent": "#06B6D4", "metric": "#0B1120",
        "axis": "#334155", "split": "#1E293B", "rowline": "#1E293B", "hover": "#0f172a",
        "warn": "#FBBF24", "ok": "#34D399",
        "shadow": "",
    },
}


def save_results(path: str):
    """压测原始数据存 JSON，方便只重绘报告不重新压测。"""
    import json
    data = [{"name": n, "url": u, "model": m, "single": s, "rows": r}
            for n, u, m, s, r in ALL_RESULTS]
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"压测数据已保存: {path}")


def load_results(path: str):
    import json
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    ALL_RESULTS.clear()
    for d in data:
        ALL_RESULTS.append((d["name"], d["url"], d["model"], d["single"], d["rows"]))


if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    raw = sys.argv[1:]
    dark = "--dark" in raw                      # 可选：深色主题
    render_only = "--render" in raw             # 只重绘报告，不重新压测
    urls = [a for a in raw if not a.startswith("--")]
    report = str(base / "bench_report.html")
    data_file = str(base / "bench_results.json")

    if render_only:
        load_results(data_file)
        render_html(report, dark=dark)
    else:
        if urls:  # 命令行给了 baseUrl 列表 -> 用 /v1/models 查模型名
            for url in urls:
                try:
                    mid = httpx.get(f"{url}/v1/models", timeout=5).json()["data"][0]["id"]
                except Exception:  # noqa: BLE001
                    mid = "model"
                bench_service(url, url, mid)
        else:
            for name, url, model in DEFAULTS:
                bench_service(name, url, model)
        if ALL_RESULTS:
            save_results(data_file)
            render_html(report, dark=dark)
