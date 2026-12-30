const STORE_DB = "taiwan-stock-radar-brokers";
const STORE_NAME = "rows";

function fmtLots(shares) {
  const number = Number(shares);
  if (!Number.isFinite(number)) return "—";
  return (number / 1000).toLocaleString("zh-TW", { maximumFractionDigits: 1 });
}

function signedLots(shares) {
  const number = Number(shares);
  if (!Number.isFinite(number)) return "—";
  const lots = number / 1000;
  const sign = lots > 0 ? "+" : "";
  return sign + lots.toLocaleString("zh-TW", { maximumFractionDigits: 1 });
}

function openStore() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(STORE_DB, 1);
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) db.createObjectStore(STORE_NAME);
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function saveRows(rows) {
  const db = await openStore();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readwrite");
    tx.objectStore(STORE_NAME).put(rows || [], "current");
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
  db.close();
}

async function loadRows() {
  const db = await openStore();
  const rows = await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readonly");
    const request = tx.objectStore(STORE_NAME).get("current");
    request.onsuccess = () => resolve(request.result || []);
    request.onerror = () => reject(request.error);
  });
  db.close();
  return rows;
}

async function clearRows() {
  const db = await openStore();
  await new Promise((resolve, reject) => {
    const tx = db.transaction(STORE_NAME, "readwrite");
    tx.objectStore(STORE_NAME).delete("current");
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
  db.close();
}

function fillSelect(id, values, selected) {
  const node = document.getElementById(id);
  if (!node) return;
  node.innerHTML = "";
  (values || []).forEach((value) => {
    const option = document.createElement("option");
    option.value = value;
    option.textContent = value;
    if (value === selected) option.selected = true;
    node.appendChild(option);
  });
}

function renderTable(target, columns, rows, signedKey) {
  const node = document.getElementById(target);
  if (!node) return;
  if (!rows || !rows.length) {
    node.innerHTML = "<p class='muted'>沒有資料。</p>";
    return;
  }
  const head = columns.map((col) => "<th>" + escapeHtml(col.label) + "</th>").join("");
  const body = rows.map((row) => {
    const cells = columns.map((col) => {
      const raw = row[col.key];
      const text = col.format ? col.format(raw, row) : raw;
      const klass = col.key === signedKey ? signedClass(raw) : "";
      return "<td class='" + klass + "'>" + escapeHtml(text) + "</td>";
    }).join("");
    return "<tr>" + cells + "</tr>";
  }).join("");
  node.innerHTML = "<table><thead><tr>" + head + "</tr></thead><tbody>" + body + "</tbody></table>";
}

function renderBrokerPage(data) {
  const inventory = data.inventory || {};
  const metrics = document.getElementById("broker-metrics");
  if (metrics) {
    metrics.innerHTML = [
      ["股票", inventory.stock_count || 0],
      ["交易日", inventory.date_count || 0],
      ["分點", inventory.branch_count || 0],
      ["彙總列", inventory.row_count || 0],
    ].map(([label, value]) => (
      "<div class='metric'><div class='label'>" + label + "</div><div class='value'>" + value + "</div></div>"
    )).join("");
  }
  const inventoryNode = document.getElementById("broker-inventory");
  if (inventoryNode) {
    if (!inventory.row_count) {
      inventoryNode.textContent = "尚無資料。";
    } else {
      inventoryNode.innerHTML =
        "<p>股票：" + escapeHtml((inventory.stocks || []).join("、")) + "</p>" +
        "<p>日期：" + escapeHtml((inventory.dates || []).join("、")) + "</p>" +
        "<p>分點數：" + escapeHtml(inventory.branch_count) + "。資料只存在這個瀏覽器，伺服器不長期保存。</p>";
    }
  }
  const filters = document.querySelector(".broker-filters");
  if (filters) filters.hidden = !(inventory.stocks || []).length;
  fillSelect("stock-select", inventory.stocks, data.stock);
  const dates = (inventory.dates || []).filter((day) => {
    if (!data.stock) return true;
    return (data.rows || []).some((row) => row.stock === data.stock && String(row.date).slice(0, 10) === day);
  });
  fillSelect("date-select", dates.length ? dates : inventory.dates, data.date);
  fillSelect("broker-select", data.brokers || inventory.brokers, data.broker);

  const rankCols = [
    { key: "broker", label: "分點" },
    { key: "buy_qty", label: "買進（張）", format: fmtLots },
    { key: "sell_qty", label: "賣出（張）", format: fmtLots },
    { key: "net_qty", label: "買賣超（張）", format: signedLots },
    { key: "buy_price", label: "買進均價", format: (value, row) => Number(row.buy_qty) ? fmtNum(value, 2) : "—" },
    { key: "sell_price", label: "賣出均價", format: (value, row) => Number(row.sell_qty) ? fmtNum(value, 2) : "—" },
  ];
  renderTable("buy-rank", rankCols, (data.ranking && data.ranking.buy) || [], "net_qty");
  renderTable("sell-rank", rankCols, (data.ranking && data.ranking.sell) || [], "net_qty");

  const estimateCols = [
    { key: "日期", label: "日期" },
    { key: "股票", label: "股票" },
    { key: "估算剩餘股數", label: "估算剩餘股數", format: (value) => fmtNum(value, 0) },
    { key: "估算均價", label: "估算均價", format: (value) => fmtNum(value, 2) },
    { key: "已配對估算損益", label: "已配對估算損益", format: (value) => fmtNum(value, 0) },
    { key: "未配對賣出股數", label: "未配對賣出股數", format: (value) => fmtNum(value, 0) },
  ];
  renderTable("branch-estimate", estimateCols, data.estimate || [], "已配對估算損益");
}

async function analyzeCurrent() {
  const rows = await loadRows();
  if (!rows.length) {
    renderBrokerPage({ inventory: {}, ranking: {}, estimate: [], rows: [] });
    setBanner("broker-status", "尚未載入分點資料。請先依下方步驟下載官方 CSV。", "");
    return;
  }
  const payload = {
    rows,
    stock: document.getElementById("stock-select").value || null,
    date: document.getElementById("date-select").value || null,
    broker: document.getElementById("broker-select").value || null,
  };
  const response = await fetch("/api/brokers/analyze", {
    method: "POST",
    headers: { "Content-Type": "application/json", Accept: "application/json" },
    body: JSON.stringify(payload),
  });
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || "計算失敗");
  renderBrokerPage(data);
  setBanner("broker-status", "已載入 " + data.inventory.stock_count + " 檔、" + data.inventory.date_count + " 個交易日、" + data.inventory.branch_count + " 個分點。", "safe");
}

async function importFiles(event) {
  event.preventDefault();
  const input = document.getElementById("broker-files");
  if (!input.files.length) {
    setBanner("broker-status", "請選擇至少一個官方 CSV。", "warn");
    return;
  }
  const form = new FormData();
  Array.from(input.files).forEach((file) => form.append("files", file));
  form.append("fallback_date", document.getElementById("fallback-date").value || "");
  const existing = await loadRows();
  if (existing.length) form.append("existing_rows", JSON.stringify(existing));
  setBanner("broker-status", "正在解析官方日報…", "");
  const response = await fetch("/api/brokers/import", { method: "POST", body: form });
  const data = await response.json();
  if (!response.ok) {
    setBanner("broker-status", data.detail || "匯入失敗", "warn");
    return;
  }
  await saveRows(data.rows || []);
  renderBrokerPage(data);
  const extra = (data.errors || []).length ? " 部分檔案未匯入：" + data.errors.join("；") : "";
  setBanner("broker-status", "匯入完成：" + data.inventory.stock_count + " 檔、" + data.inventory.date_count + " 日、" + data.inventory.branch_count + " 個分點。" + extra, data.errors && data.errors.length ? "warn" : "safe");
}

async function exportCsv() {
  const rows = await loadRows();
  if (!rows.length) {
    setBanner("broker-status", "沒有可下載的資料。", "warn");
    return;
  }
  const response = await fetch("/api/brokers/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ rows }),
  });
  if (!response.ok) {
    setBanner("broker-status", "匯出失敗", "warn");
    return;
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = "broker_branches.csv";
  link.click();
  URL.revokeObjectURL(url);
}

document.addEventListener("DOMContentLoaded", async () => {
  if (document.body.dataset.page !== "brokers") return;
  const form = document.getElementById("broker-form");
  if (form) form.addEventListener("submit", (event) => importFiles(event).catch((error) => setBanner("broker-status", error.message, "warn")));
  const exportBtn = document.getElementById("export-csv");
  if (exportBtn) exportBtn.addEventListener("click", () => exportCsv().catch((error) => setBanner("broker-status", error.message, "warn")));
  const clearBtn = document.getElementById("clear-local");
  if (clearBtn) clearBtn.addEventListener("click", async () => {
    await clearRows();
    renderBrokerPage({ inventory: {}, ranking: {}, estimate: [], rows: [] });
    setBanner("broker-status", "已清除這個瀏覽器保存的分點資料。", "");
  });
  ["stock-select", "date-select", "broker-select"].forEach((id) => {
    const node = document.getElementById(id);
    if (node) node.addEventListener("change", () => analyzeCurrent().catch((error) => setBanner("broker-status", error.message, "warn")));
  });
  try {
    await analyzeCurrent();
  } catch (error) {
    setBanner("broker-status", error.message || "無法讀取本機資料", "warn");
  }
});
