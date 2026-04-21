async function postJson(url, body) {
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body || {})
  });
  if (!resp.ok) throw new Error(await resp.text());
  return await resp.json();
}

function filtersFromUI() {
  return {
    company_id: document.querySelector("#company_id").value || null,
    fiscal_year: document.querySelector("#fiscal_year").value || null,
    period: document.querySelector("#period").value || null,
  };
}

function renderResults(el, items) {
  if (!items || items.length === 0) {
    el.innerHTML = `<p class="muted">无结果</p>`;
    return;
  }
  el.innerHTML = items.map((x) => {
    const c = x.company;
    const r = x.report;
    const hit = x.hit;
    const snippet = x.snippet_html ? `<div class="muted" style="margin-top:6px; line-height:1.5">${x.snippet_html}</div>` : "";
    return `
      <div class="item">
        <div><a href="${x.link}">${r.title}</a></div>
        <div class="muted">${c.exchange} ${c.code} ${c.name}（${c.board}） · ${r.fiscal_year} · ${r.period === "annual" ? "年报" : "半年报"} · ${r.publish_date} · score=${hit.score.toFixed(3)}</div>
        ${snippet}
      </div>
    `;
  }).join("");
}

function renderList(el, reports) {
  if (!reports || reports.length === 0) {
    el.innerHTML = `<p class="muted">无结果</p>`;
    return;
  }
  el.innerHTML = reports.map((r) => {
    return `
      <div class="item">
        <div><a href="/report/${r.id}">${r.title}</a></div>
        <div class="muted">${r.source} · ${r.fiscal_year} · ${r.period === "annual" ? "年报" : "半年报"} · ${r.publish_date}</div>
      </div>
    `;
  }).join("");
}

document.querySelector("#btn-sync")?.addEventListener("click", async () => {
  const btn = document.querySelector("#btn-sync");
  const status = document.querySelector("#sync-status");
  const prog = document.querySelector("#sync-progress");
  const progText = document.querySelector("#sync-progress-text");
  const logEl = document.querySelector("#sync-log");

  btn.disabled = true;
  logEl.textContent = "";
  prog.value = 0;
  prog.max = 100;
  progText.textContent = "";
  status.textContent = "已创建任务，等待开始…";
  try {
    const res = await postJson("/api/tasks", { type: "sync_sample", params: {} });
    const taskId = res.task_id;
    status.textContent = `任务已创建：${taskId}`;

    const es = new EventSource(`/api/tasks/${taskId}/events`);
    es.onmessage = (evt) => {
      try {
        const data = JSON.parse(evt.data);
        const p = data.payload || {};
        if (data.event_type === "log") {
          const line = `[${data.level}] ${p.msg || ""} ${p.title ? ("· " + p.title) : ""}`;
          logEl.textContent += line + "\n";
          logEl.scrollTop = logEl.scrollHeight;
        }
        if (data.event_type === "progress") {
          const current = p.current ?? 0;
          const total = p.total ?? 0;
          if (total > 0) {
            prog.max = total;
            prog.value = current;
            progText.textContent = `${current}/${total}`;
          }
        }
      } catch (e) {
        // ignore
      }
    };
    es.addEventListener("done", (evt) => {
      status.textContent = "任务结束";
      es.close();
      btn.disabled = false;
    });
    es.addEventListener("error", () => {
      status.textContent = "任务事件流异常（可能已结束或网络问题）";
      es.close();
      btn.disabled = false;
    });
  } catch (e) {
    status.textContent = `失败：${e}`;
  } finally {
    // 由 SSE 事件流结束时恢复按钮
  }
});

function parseCsvInts(s) {
  return (s || "")
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean)
    .map((x) => parseInt(x, 10))
    .filter((x) => !Number.isNaN(x));
}

function parseCsvStrings(s) {
  return (s || "")
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);
}

function renderLeaders(el, leaders) {
  if (!leaders || leaders.length === 0) {
    el.innerHTML = `<p class="muted">暂无数据（可点击“查看龙头”或刷新）</p>`;
    return;
  }
  el.innerHTML = leaders
    .map((l) => {
      const mc = l.market_cap == null ? "" : ` · 市值=${l.market_cap}`;
      return `<div class="item"><div>${l.rank}. ${l.stock_code} ${l.stock_name}${mc}</div></div>`;
    })
    .join("");
}

async function runTaskWithSSE({ type, params, statusEl, progEl, progTextEl, logEl }) {
  const res = await postJson("/api/tasks", { type, params });
  const taskId = res.task_id;
  statusEl.textContent = `任务已创建：${taskId}`;

  const es = new EventSource(`/api/tasks/${taskId}/events`);
  es.onmessage = (evt) => {
    try {
      const data = JSON.parse(evt.data);
      const p = data.payload || {};
      if (data.event_type === "log") {
        const line = `[${data.level}] ${p.msg || ""} ${p.title ? "· " + p.title : ""}`;
        logEl.textContent += line + "\n";
        logEl.scrollTop = logEl.scrollHeight;
      }
      if (data.event_type === "progress") {
        const current = p.current ?? 0;
        const total = p.total ?? 0;
        if (total > 0) {
          progEl.max = total;
          progEl.value = current;
          progTextEl.textContent = `${current}/${total}`;
        }
      }
    } catch (e) {}
  };
  es.addEventListener("done", () => {
    statusEl.textContent = "任务结束";
    es.close();
  });
  es.addEventListener("error", () => {
    statusEl.textContent = "任务事件流异常（可能已结束或网络问题）";
    es.close();
  });
}

document.querySelector("#btn-sw-preview")?.addEventListener("click", async () => {
  const sector = document.querySelector("#sw_sector_code").value;
  const topN = parseInt(document.querySelector("#sw_top_n").value || "3", 10);
  const out = document.querySelector("#sw-leaders");
  const logEl = document.querySelector("#sw-log");
  logEl.textContent = "";
  if (!sector) {
    out.innerHTML = `<p class="muted">请先选择板块</p>`;
    return;
  }
  out.innerHTML = `<p class="muted">加载中…</p>`;
  try {
    const resp = await fetch(`/api/sw/sectors/first/${encodeURIComponent(sector)}/leaders?top_n=${topN}`);
    if (!resp.ok) throw new Error(await resp.text());
    const leaders = await resp.json();
    renderLeaders(out, leaders);
  } catch (e) {
    out.innerHTML = `<p class="muted">失败：${e}</p>`;
  }
});

document.querySelector("#btn-sw-sync")?.addEventListener("click", async () => {
  const sector = document.querySelector("#sw_sector_code").value;
  const topN = parseInt(document.querySelector("#sw_top_n").value || "3", 10);
  const years = parseCsvInts(document.querySelector("#sw_years").value);
  const periods = parseCsvStrings(document.querySelector("#sw_periods").value);

  const statusEl = document.querySelector("#sync-status");
  const progEl = document.querySelector("#sync-progress");
  const progTextEl = document.querySelector("#sync-progress-text");
  const logEl = document.querySelector("#sync-log");
  logEl.textContent = "";
  progEl.value = 0;
  progEl.max = 100;
  progTextEl.textContent = "";

  if (!sector) {
    statusEl.textContent = "请先选择板块";
    return;
  }

  statusEl.textContent = "创建任务中…";
  try {
    await runTaskWithSSE({
      type: "sync_sw_sector_first",
      params: { sector_code: sector, top_n: topN, years, periods },
      statusEl,
      progEl,
      progTextEl,
      logEl,
    });
  } catch (e) {
    statusEl.textContent = `失败：${e}`;
  }
});

document.querySelector("#btn-sw-refresh-all")?.addEventListener("click", async () => {
  const topN = parseInt(document.querySelector("#sw_top_n").value || "3", 10);
  const statusEl = document.querySelector("#sync-status");
  const progEl = document.querySelector("#sync-progress");
  const progTextEl = document.querySelector("#sync-progress-text");
  const logEl = document.querySelector("#sw-log");
  logEl.textContent = "";
  progEl.value = 0;
  progEl.max = 100;
  progTextEl.textContent = "";

  statusEl.textContent = "创建刷新任务中…";
  try {
    await runTaskWithSSE({
      type: "refresh_sw_leaders_first",
      params: { top_n: topN },
      statusEl,
      progEl,
      progTextEl,
      logEl,
    });
  } catch (e) {
    statusEl.textContent = `失败：${e}`;
  }
});

document.querySelector("#btn-search")?.addEventListener("click", async () => {
  const q = document.querySelector("#q").value || "";
  const resultsEl = document.querySelector("#results");
  resultsEl.innerHTML = `<p class="muted">搜索中…</p>`;
  try {
    const res = await postJson("/api/search", { q, filters: filtersFromUI() });
    renderResults(resultsEl, res);
  } catch (e) {
    resultsEl.innerHTML = `<p class="muted">失败：${e}</p>`;
  }
});

document.querySelector("#btn-list")?.addEventListener("click", async () => {
  const listEl = document.querySelector("#list");
  listEl.innerHTML = `<p class="muted">加载中…</p>`;
  const f = filtersFromUI();
  const params = new URLSearchParams();
  if (f.company_id) params.set("company_id", f.company_id);
  if (f.fiscal_year) params.set("fiscal_year", f.fiscal_year);
  if (f.period) params.set("period", f.period);
  try {
    const resp = await fetch(`/api/reports?${params.toString()}`);
    if (!resp.ok) throw new Error(await resp.text());
    const reports = await resp.json();
    renderList(listEl, reports);
  } catch (e) {
    listEl.innerHTML = `<p class="muted">失败：${e}</p>`;
  }
});

