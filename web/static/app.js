const UP = "#ff5c61";
const DOWN = "#3ecf8e";
const FLAT = "#9aabc0";
const QUAD_COLORS = {
  "價量齊揚": UP,
  "逆勢抗跌": "#f0b429",
  "資金撤出／修正": DOWN,
  "資金進場／股價未漲": "#5aa7ff",
  "近軸／持平": FLAT,
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function signedClass(value) {
  const number = Number(value);
  if (!Number.isFinite(number) || number === 0) return "flat";
  return number > 0 ? "up" : "down";
}

function fmtYi(value, digits = 2) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  const sign = number > 0 ? "+" : "";
  return sign + number.toLocaleString("zh-TW", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

function fmtNum(value, digits = 2) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return number.toLocaleString("zh-TW", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

async function getJson(url) {
  const response = await fetch(url, { headers: { Accept: "application/json" } });
  if (!response.ok) {
    throw new Error("資料讀取失敗（HTTP " + response.status + "）");
  }
  return response.json();
}

function setBanner(id, text, kind) {
  const node = document.getElementById(id);
  if (!node) return;
  node.textContent = text;
  node.className = "banner" + (kind ? " " + kind : "");
}

function renderWarnings(targetId, warnings) {
  const node = document.getElementById(targetId);
  if (!node) return;
  node.innerHTML = "";
  (warnings || []).slice(0, 6).forEach((item) => {
    const p = document.createElement("p");
    p.className = "warn-item";
    p.textContent = item;
    node.appendChild(p);
  });
}

function metricCard(label, value, delta, polarity) {
  return (
    '<article class="metric"><div class="label">' + escapeHtml(label) +
    '</div><div class="value ' + signedClass(polarity) + '">' + escapeHtml(value) +
    '</div><div class="delta ' + signedClass(polarity) + '">' + escapeHtml(delta || "") +
    "</div></article>"
  );
}

function renderTable(targetId, columns, rows) {
  const node = document.getElementById(targetId);
  if (!node) return;
  if (!rows || !rows.length) {
    node.innerHTML = '<p class="muted">目前沒有可顯示的資料。</p>';
    return;
  }
  const head = columns.map((col) => "<th>" + escapeHtml(col.label) + "</th>").join("");
  const body = rows.map((row) => {
    const cells = columns.map((col) => {
      const raw = row[col.key];
      const text = col.format ? col.format(raw, row) : (raw ?? "—");
      const cls = col.signed ? signedClass(raw) : "";
      return '<td class="' + cls + '">' + escapeHtml(text) + "</td>";
    }).join("");
    return "<tr>" + cells + "</tr>";
  }).join("");
  node.innerHTML = '<div class="table-wrap"><table><thead><tr>' + head + "</tr></thead><tbody>" + body + "</tbody></table></div>";
}

function plotLayout(titleX, titleY) {
  return {
    paper_bgcolor: "rgba(0,0,0,0)",
    plot_bgcolor: "rgba(0,0,0,0)",
    font: { color: "#d5e2ef", family: "Noto Sans TC, sans-serif" },
    margin: { l: 56, r: 18, t: 24, b: 78 },
    xaxis: { title: titleX, gridcolor: "#1d2c42", zeroline: true, zerolinecolor: "#9bb0c7", color: "#c5d2e0" },
    yaxis: { title: titleY, gridcolor: "#1d2c42", zeroline: true, zerolinecolor: "#9bb0c7", color: "#c5d2e0" },
    legend: { orientation: "h" },
    hovermode: "closest",
  };
}

function drawRadar(targetId, sectors, flips) {
  const node = document.getElementById(targetId);
  if (!node) return;
  if (!window.Plotly) {
    node.innerHTML = '<p class="muted">圖表元件尚未載入，下方表格仍可閱讀。</p>';
    return;
  }
  if (!sectors || !sectors.length) {
    node.innerHTML = '<p class="muted">目前無足夠資料繪製板塊泡泡圖。</p>';
    return;
  }
  const flipNames = new Set((flips || []).map((item) => item.sector));
  const sizes = sectors.map((row) => Math.max(Number(row.size_20d) || 0, 0.2));
  const maxSize = Math.max(...sizes, 1);
  const trace = {
    type: "scatter",
    mode: "markers+text",
    x: sectors.map((row) => Number(row.net_5d) || 0),
    y: sectors.map((row) => Number(row.momentum) || 0),
    text: sectors.map((row, index) => (index < 8 || flipNames.has(row.sector) ? row.sector : "")),
    textposition: "top center",
    marker: {
      size: sizes.map((value) => 14 + (value / maxSize) * 36),
      color: sectors.map((row) => {
        const value = Number(row.net_5d) || 0;
        if (value > 0) return UP;
        if (value < 0) return DOWN;
        return FLAT;
      }),
      line: {
        color: sectors.map((row) => (flipNames.has(row.sector) ? "#f5d76e" : "#e6edf3")),
        width: sectors.map((row) => (flipNames.has(row.sector) ? 2.4 : 0.6)),
      },
      opacity: 0.82,
    },
    customdata: sectors.map((row) => [row.sector, row.tide, row.quadrant, row.buy_count, row.stock_count, row.top_name]),
    hovertemplate:
      "%{customdata[0]}<br>潮汐 %{customdata[1]}｜%{customdata[2]}<br>近5日 %{x:+.2f} 億" +
      "<br>力道 %{y:+.2f} 億<br>買超家數 %{customdata[3]}／%{customdata[4]}<br>最大貢獻 %{customdata[5]}<extra></extra>",
  };
  Plotly.newPlot(node, [trace], plotLayout("近5日法人淨買超估算金額（億元）", "力道：近5日 − 近20日平均換算5日（億元）"), {
    responsive: true,
    displayModeBar: false,
  });
}

function drawQuadrant(targetId, rows) {
  const node = document.getElementById(targetId);
  if (!node) return;
  if (!window.Plotly) {
    node.innerHTML = '<p class="muted">圖表元件尚未載入，下方表格仍可閱讀。</p>';
    return;
  }
  if (!rows || !rows.length) {
    node.innerHTML = '<p class="muted">兩日行情不足，暫時無法分類四象限。</p>';
    return;
  }
  const groups = {};
  rows.forEach((row) => {
    const key = row.quadrant || "近軸／持平";
    groups[key] = groups[key] || [];
    groups[key].push(row);
  });
  const traces = Object.keys(groups).map((name) => {
    const items = groups[name];
    return {
      type: "scatter",
      mode: "markers+text",
      name,
      x: items.map((row) => Number(row.share_delta) || 0),
      y: items.map((row) => Number(row.daily_return) || 0),
      text: items.map((row) => row.sector),
      textposition: "top center",
      marker: { size: 12, color: QUAD_COLORS[name] || FLAT, opacity: 0.86 },
      customdata: items.map((row) => [row.sector, row.quadrant_code, row.share_today, row.share_prev, row.return_basis, row.stock_count]),
      hovertemplate:
        "%{customdata[0]}｜%{customdata[1]}<br>成交比重增減 %{x:+.2f} 百分點" +
        "<br>當日漲跌 %{y:+.2f}%<br>當日比重 %{customdata[2]:.2f}%｜前日 %{customdata[3]:.2f}%" +
        "<br>%{customdata[4]}｜成份 %{customdata[5]} 檔<extra></extra>",
    };
  });
  Plotly.newPlot(node, traces, plotLayout("成交比重增減（百分點，當日−前日）", "當日漲跌幅（%）"), {
    responsive: true,
    displayModeBar: false,
  });
}

function snapshotBanner(data, fallback) {
  const bits = [];
  if (data.snapshot_label) bits.push(data.snapshot_label);
  const freshness = (data.freshness && data.freshness.label) || data.reason || fallback;
  if (freshness) bits.push(freshness);
  if (data.refresh_failed) bits.push("即時更新未完成，仍顯示快取");
  return bits.join("｜") || fallback;
}

async function loadHome(refresh) {
  try {
    const data = await getJson("/api/home" + (refresh ? "?refresh=1" : ""));
    setBanner("status", snapshotBanner(data, "資料狀態未知"), data.ok ? "" : "warn");
    renderWarnings("warnings", data.warnings);
    const official = data.official;
    const officialRoot = document.getElementById("official-metrics");
    if (officialRoot) {
      if (!official) {
        officialRoot.innerHTML = metricCard("官方金額", "暫缺", "上市或上櫃彙總尚未取得", 0);
      } else {
        officialRoot.innerHTML = [
          metricCard("外資（官方，億元）", fmtYi(official.foreign_net), official.foreign_net > 0 ? "買超" : official.foreign_net < 0 ? "賣超" : "持平", official.foreign_net),
          metricCard("投信（官方，億元）", fmtYi(official.trust_net), official.trust_net > 0 ? "買超" : official.trust_net < 0 ? "賣超" : "持平", official.trust_net),
          metricCard("自營商（官方，億元）", fmtYi(official.dealer_net), official.dealer_net > 0 ? "買超" : official.dealer_net < 0 ? "賣超" : "持平", official.dealer_net),
          metricCard("合計（官方，億元）", fmtYi(official.total_net), official.total_net > 0 ? "買超" : official.total_net < 0 ? "賣超" : "持平", official.total_net),
        ].join("");
      }
    }
    const header = document.getElementById("digest-header");
    const summary = document.getElementById("digest-summary");
    if (header) header.textContent = (data.digest && data.digest.header) || "—";
    if (summary) summary.textContent = (data.digest && data.digest.summary) || "目前沒有足夠的板塊資金資料可整理。";
    const focus = document.getElementById("focus-metrics");
    if (focus) {
      const topIn = data.top_in || {};
      const topOut = data.top_out || {};
      focus.innerHTML = [
        metricCard("最大流入板塊", topIn.sector || "—", fmtYi(topIn.net_5d) + " 億", topIn.net_5d),
        metricCard("最大流出板塊", topOut.sector || "—", fmtYi(topOut.net_5d) + " 億", topOut.net_5d),
        metricCard("漲潮翻轉", String(data.tide_up || 0), "近5日由負轉正", data.tide_up),
        metricCard("退潮翻轉", String(data.tide_down || 0), "近5日由正轉負", -(data.tide_down || 0)),
      ].join("");
    }
    drawRadar("home-radar-chart", data.sectors, data.flips);
    renderTable("flips-table", [
      { key: "sector", label: "板塊" },
      { key: "flip", label: "翻轉" },
      { key: "prev_net_5d", label: "前次近5日", signed: true, format: (value) => fmtYi(value) },
      { key: "net_5d", label: "近5日", signed: true, format: (value) => fmtYi(value) },
    ], data.flips);
    const list = document.getElementById("alert-list");
    if (list) {
      list.innerHTML = "";
      const alerts = (data.alerts || []).slice(0, 8);
      if (!alerts.length) {
        const item = document.createElement("li");
        item.textContent = "目前沒有達到預設門檻的通知。";
        list.appendChild(item);
      } else {
        alerts.forEach((alert) => {
          const item = document.createElement("li");
          item.textContent = (alert.title || "") + "　" + (alert.detail || "");
          list.appendChild(item);
        });
      }
    }
  } catch (error) {
    setBanner("status", error.message || "首頁資料讀取失敗", "warn");
  }
}

async function loadRadar(classification, refresh) {
  setBanner("radar-status", refresh ? "正在嘗試更新板塊資金…" : "正在讀取板塊快取…");
  try {
    const data = await getJson("/api/radar?classification=" + encodeURIComponent(classification) + (refresh ? "&refresh=1" : ""));
    setBanner("radar-status", snapshotBanner(data, "板塊資料狀態未知"), data.ok ? "" : "warn");
    drawRadar("radar-chart", data.sectors, data.flips);
    renderTable("radar-table", [
      { key: "sector", label: "板塊" },
      { key: "tide", label: "潮汐" },
      { key: "quadrant", label: "狀態" },
      { key: "buy_count", label: "幾檔在買" },
      { key: "net_5d", label: "近5日（億元）", signed: true, format: (value) => fmtYi(value) },
      { key: "momentum", label: "力道（億元）", signed: true, format: (value) => fmtYi(value) },
      { key: "size_20d", label: "規模（億元）", format: (value) => fmtNum(value) },
    ], data.sectors);
  } catch (error) {
    setBanner("radar-status", error.message || "板塊資料讀取失敗", "warn");
  }
}

async function loadQuadrant(classification, refresh) {
  setBanner("quad-status", refresh ? "正在嘗試更新兩日成交行情…" : "正在讀取四象限快取…");
  try {
    const data = await getJson("/api/quadrant?classification=" + encodeURIComponent(classification) + (refresh ? "&refresh=1" : ""));
    const scope = document.getElementById("quad-scope");
    if (scope) scope.textContent = data.scope_note || scope.textContent;
    const label = snapshotBanner(data, data.compare_label || "四象限資料狀態未知");
    setBanner("quad-status", label, data.ok ? "" : "warn");
    drawQuadrant("quad-chart", data.rows);
    const counts = document.getElementById("quad-counts");
    if (counts) {
      const parts = Object.entries(data.counts || {}).map(([name, value]) => name + " " + value);
      counts.textContent = parts.join("｜");
    }
    renderTable("quad-table", [
      { key: "sector", label: "板塊" },
      { key: "quadrant", label: "分類" },
      { key: "share_delta", label: "成交比重增減", signed: true, format: (value) => fmtYi(value) },
      { key: "daily_return", label: "當日漲跌幅%", signed: true, format: (value) => fmtYi(value) },
      { key: "stock_count", label: "成份股數" },
    ], data.rows);
  } catch (error) {
    setBanner("quad-status", error.message || "四象限資料讀取失敗", "warn");
  }
}

function bindSwitch(rootId, loader) {
  const root = document.getElementById(rootId);
  if (!root) return root;
  root.querySelectorAll("button").forEach((button) => {
    button.addEventListener("click", () => {
      root.querySelectorAll("button").forEach((item) => item.classList.remove("active"));
      button.classList.add("active");
      loader(button.dataset.value);
    });
  });
  return root;
}

function activeValue(rootId, fallback) {
  const root = document.getElementById(rootId);
  const active = root && root.querySelector("button.active");
  return (active && active.dataset.value) || fallback;
}

async function loadAlerts(refresh) {
  try {
    const data = await getJson("/api/alerts" + (refresh ? "?refresh=1" : ""));
    const status = (data.snapshot_label ? data.snapshot_label + "｜" : "") + (data.status || "dry-run 開啟，絕不外發訊息。");
    setBanner("dry-run-banner", status, "safe");
    const metrics = document.getElementById("rule-metrics");
    const rules = data.rules || {};
    if (metrics) {
      metrics.innerHTML = [
        metricCard("Dry-run", data.dry_run ? "開啟" : "關閉", "本頁 send_enabled = false", 0),
        metricCard("漲跌翻轉", rules.tide && rules.tide.enabled ? "啟用" : "停用", "板塊近5日由負轉正或由正轉負", 0),
        metricCard("同買／同賣門檻", fmtNum((rules.joint && rules.joint.threshold_yi) || 0, 1) + " 億", "外資與投信近5日", 0),
        metricCard("盤中監看", rules.intraday && rules.intraday.enabled ? "啟用" : "關閉", "觀察名單尚未定案", 0),
      ].join("");
    }
    renderTable("rules-table", [
      { key: "name", label: "規則" },
      { key: "enabled", label: "狀態" },
      { key: "detail", label: "摘要" },
    ], [
      { name: "板塊漲潮／退潮翻轉", enabled: rules.tide && rules.tide.enabled ? "啟用" : "停用", detail: "近5日淨額變號即列入" },
      { name: "外資與投信同買／同賣", enabled: rules.joint && rules.joint.enabled ? "啟用" : "停用", detail: "門檻 " + ((rules.joint && rules.joint.threshold_yi) || "—") + " 億，期間 " + ((rules.joint && rules.joint.window) || "5d") },
      { name: "連買／連賣", enabled: rules.streak && rules.streak.enabled ? "啟用" : "停用", detail: "最少 " + ((rules.streak && rules.streak.min_days) || "—") + " 日" },
      { name: "買多漲少", enabled: rules.muted && rules.muted.enabled ? "啟用" : "停用", detail: "近5日買超 ≥ " + ((rules.muted && rules.muted.min_buy_yi) || "—") + " 億，漲幅 ≤ " + ((rules.muted && rules.muted.max_return_pct) || "—") + "%" },
      { name: "盤中監看", enabled: rules.intraday && rules.intraday.enabled ? "啟用" : "關閉", detail: "watchlist 空白，規則空白" },
    ]);
    const list = document.getElementById("alert-list");
    if (list) {
      list.innerHTML = "";
      const alerts = data.alerts || [];
      if (!alerts.length) {
        const item = document.createElement("li");
        item.textContent = data.ok ? "目前沒有達到門檻的通知。" : "資金流資料暫時無法取得，規則摘要仍可閱讀。";
        list.appendChild(item);
      } else {
        alerts.slice(0, 20).forEach((alert) => {
          const item = document.createElement("li");
          item.textContent = (alert.title || "") + "｜" + (alert.detail || "");
          list.appendChild(item);
        });
      }
    }
    const digest = document.getElementById("digest-md");
    if (digest) digest.textContent = data.digest_markdown || "尚無摘要文字。";
  } catch (error) {
    setBanner("dry-run-banner", error.message || "通知規則讀取失敗", "warn");
  }
}

document.addEventListener("DOMContentLoaded", () => {
  const page = document.body.dataset.page;
  if (page === "home") {
    loadHome();
    const button = document.getElementById("refresh-home");
    if (button) button.addEventListener("click", () => loadHome(true));
  }
  if (page === "radar") {
    loadRadar("theme");
    loadQuadrant("industry");
    bindSwitch("radar-class", loadRadar);
    bindSwitch("quad-class", loadQuadrant);
    const radarBtn = document.getElementById("refresh-radar");
    const quadBtn = document.getElementById("refresh-quad");
    if (radarBtn) radarBtn.addEventListener("click", () => loadRadar(activeValue("radar-class", "theme"), true));
    if (quadBtn) quadBtn.addEventListener("click", () => loadQuadrant(activeValue("quad-class", "industry"), true));
  }
  if (page === "alerts") {
    loadAlerts();
    const button = document.getElementById("refresh-alerts");
    if (button) button.addEventListener("click", () => loadAlerts(true));
  }
});
