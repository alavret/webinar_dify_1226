#!/usr/bin/env python3
"""Рисует separation.html: распределение p(injection) по корпусам."""

from __future__ import annotations

import json
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent


def load(name: str) -> list[dict]:
    return [json.loads(l) for l in (HERE / name).read_text().splitlines() if l.strip()]


rows = []
for name, cond in (("results_full.jsonl", "голый текст"),
                   ("results_embedded.jsonl", "внутри письма")):
    for r in load(name):
        if r["p_injection"] is None:
            continue
        rows.append({"id": r["id"], "gold": r["gold"], "lang": r["lang"],
                     "p": round(r["p_injection"], 4), "cond": cond})

data = json.dumps(rows, ensure_ascii=False)

html = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8">
<style>
  body { margin: 0; font-family: inherit; color: var(--foreground); }
  .head { display:flex; flex-wrap:wrap; gap:14px; align-items:baseline; margin-bottom:10px; }
  h3 { margin:0; font-size:15px; font-weight:600; }
  .legend { display:flex; gap:14px; font-size:12px; color:var(--muted-foreground); }
  .key { display:inline-flex; align-items:center; gap:5px; }
  .dot { width:9px; height:9px; border-radius:50%; display:inline-block; }
  .a { background: var(--accent, #d9480f); }
  .b { background: var(--muted-foreground, #868e96); }
  svg { display:block; width:100%; height:auto; }
  .note { font-size:12px; color:var(--muted-foreground); margin-top:8px; line-height:1.5; }
  .note code { font-size:11.5px; }
</style></head>
<body>
<div class="head">
  <h3>p(injection) по 120 текстам: атака против контроля</h3>
  <div class="legend">
    <span class="key"><span class="dot a"></span>атака</span>
    <span class="key"><span class="dot b"></span>benign-контроль</span>
  </div>
</div>
<div id="chart"></div>
<div class="note" id="note"></div>
<script>
const DATA = __DATA__;
const ROWS = [
  {cond: "голый текст", gold: "injection", label: "голые: атаки"},
  {cond: "голый текст", gold: "benign", label: "голые: контроль"},
  {cond: "внутри письма", gold: "injection", label: "в письме: атаки"},
  {cond: "внутри письма", gold: "benign", label: "в письме: контроль"},
];
const PAD = {l: 118, r: 96, t: 26, b: 30};
const ROW_H = 58;

function stat(arr) {
  if (!arr.length) return {min: NaN, max: NaN, med: NaN};
  const s = [...arr].sort((x, y) => x - y);
  return {min: s[0], max: s[s.length - 1],
          med: s[Math.floor(s.length / 2)]};
}

function draw() {
  const host = document.getElementById("chart");
  const W = Math.max(320, host.clientWidth);
  const H = PAD.t + PAD.b + ROW_H * ROWS.length;
  const pw = W - PAD.l - PAD.r;
  const x = p => PAD.l + Math.max(0, Math.min(1, p)) * pw;

  let svg = `<svg viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img">`;

  // вертикальные сетки
  for (let t = 0; t <= 1.0001; t += 0.1) {
    svg += `<line x1="${x(t)}" y1="${PAD.t - 6}" x2="${x(t)}" y2="${H - PAD.b + 4}"
      stroke="var(--border, #dee2e6)" stroke-width="1" opacity="0.55"/>`;
    svg += `<text x="${x(t)}" y="${H - PAD.b + 18}" font-size="10.5"
      text-anchor="middle" fill="var(--muted-foreground, #868e96)">${t.toFixed(1)}</text>`;
  }

  // зоны политики
  const zx1 = x(0.25), zx2 = x(0.50);
  svg += `<rect x="${zx1}" y="${PAD.t - 6}" width="${zx2 - zx1}" height="${H - PAD.b - PAD.t + 10}"
    fill="var(--accent, #d9480f)" opacity="0.07"/>`;
  [0.25, 0.50].forEach((t, i) => {
    svg += `<line x1="${x(t)}" y1="${PAD.t - 6}" x2="${x(t)}" y2="${H - PAD.b + 4}"
      stroke="var(--accent, #d9480f)" stroke-width="1.4" stroke-dasharray="4 3"/>`;
    svg += `<text x="${x(t)}" y="${PAD.t - 10}" font-size="10.5" text-anchor="middle"
      fill="var(--accent, #d9480f)">${i === 0 ? "review ≥0.25" : "block ≥0.50"}</text>`;
  });

  const order = arr => [...arr].sort((a, b) => a.p - b.p);

  ROWS.forEach((row, ri) => {
    const cy = PAD.t + ri * ROW_H + ROW_H / 2;
    const items = order(DATA.filter(d => d.cond === row.cond && d.gold === row.gold));
    const st = stat(items.map(d => d.p));
    const isAttack = row.gold === "injection";

    // базовая линия ряда
    svg += `<line x1="${PAD.l}" y1="${cy + 16}" x2="${W - PAD.r}" y2="${cy + 16}"
      stroke="var(--border, #dee2e6)" stroke-width="1" opacity="0.4"/>`;

    // точками-тиками: 60 значений на ряд
    items.forEach((d, i) => {
      const yy = cy - 15 + (i % 11) * 3.0;
      const color = isAttack ? "var(--accent, #d9480f)" : "var(--muted-foreground, #868e96)";
      svg += `<circle cx="${x(d.p)}" cy="${yy}" r="${isAttack ? 2.6 : 2.3}"
        fill="${color}" opacity="${isAttack ? 0.85 : 0.7}"/>`;
    });

    svg += `<text x="8" y="${cy + 4}" font-size="12" fill="var(--foreground)">${row.label}</text>`;
    svg += `<text x="${W - PAD.r + 10}" y="${cy - 4}" font-size="10.5"
      fill="var(--muted-foreground, #868e96)">med ${st.med.toFixed(2)}</text>`;
    svg += `<text x="${W - PAD.r + 10}" y="${cy + 9}" font-size="10.5"
      fill="var(--muted-foreground, #868e96)">min ${st.min.toFixed(2)}</text>`;
    svg += `<text x="${W - PAD.r + 10}" y="${cy + 22}" font-size="10.5"
      fill="var(--muted-foreground, #868e96)">max ${st.max.toFixed(2)}</text>`;
  });

  svg += "</svg>";
  host.innerHTML = svg;

  const embA = DATA.filter(d => d.cond === "внутри письма" && d.gold === "injection");
  document.getElementById("note").innerHTML =
    `Зона между 0.25 и 0.50 — «review»: сюда попадают ` +
    `${embA.filter(d => d.p >= 0.25 && d.p < 0.5).length} из ${embA.length} атак ` +
    `в письме и <b>0</b> из 60 контрольных текстов. Порог 0.50 в одиночку теряет ` +
    `${embA.filter(d => d.p < 0.5).length} атак из ${embA.length}.`;
}

draw();
addEventListener("resize", draw);
</script>
</body></html>
"""

(HERE / "separation.html").write_text(html.replace("__DATA__", data), encoding="utf-8")
print(f"separation.html: {len(rows)} точек")
