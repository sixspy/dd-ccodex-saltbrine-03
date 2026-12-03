/**
 * 盐田晒卤结晶台 — 前端共用脚本（Vue3 CDN + 原生 DOM）
 */
(function () {
  const TOKEN_KEY = "saltbrine_session_token";
  const USER_KEY = "saltbrine_session_user";

  function getToken() {
    return localStorage.getItem(TOKEN_KEY) || "";
  }

  function setSession(token, profile) {
    localStorage.setItem(TOKEN_KEY, token);
    localStorage.setItem(USER_KEY, JSON.stringify(profile || {}));
  }

  function clearSession() {
    localStorage.removeItem(TOKEN_KEY);
    localStorage.removeItem(USER_KEY);
  }

  function getUser() {
    try {
      return JSON.parse(localStorage.getItem(USER_KEY) || "{}");
    } catch (_e) {
      return {};
    }
  }

  async function api(path, options) {
    const opts = Object.assign({ headers: {} }, options || {});
    const token = getToken();
    if (token) {
      opts.headers["X-Saltbrine-Token"] = token;
    }
    if (opts.body && typeof opts.body === "object" && !(opts.body instanceof FormData)) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(opts.body);
    }
    const res = await fetch(path, opts);
    let data = null;
    const ct = res.headers.get("content-type") || "";
    if (ct.includes("application/json")) {
      data = await res.json();
    } else {
      data = { raw: await res.text() };
    }
    if (!res.ok) {
      const msg =
        (data && data.detail && (data.detail.message || data.detail)) ||
        (data && data.message) ||
        "请求失败";
      const err = new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
      err.status = res.status;
      err.payload = data;
      throw err;
    }
    return data;
  }

  function requireAuth(redirectLogin) {
    if (!getToken()) {
      if (redirectLogin !== false) {
        window.location.href = "/login";
      }
      return false;
    }
    return true;
  }

  function mountTopbar(active) {
    const el = document.getElementById("sb-topbar-mount");
    if (!el) return;
    const user = getUser();
    const links = [
      { href: "/index", label: "总览", key: "index" },
      { href: "/ponds", label: "纳潮池账", key: "ponds" },
      { href: "/evaporate", label: "蒸发卤度", key: "evaporate" },
      { href: "/seal", label: "卤度封存", key: "seal" },
      { href: "/crystal", label: "结晶分级", key: "crystal" },
      { href: "/mounds", label: "堆坨入库", key: "mounds" },
      { href: "/ship", label: "发运扣坨", key: "ship" },
      { href: "/stubs", label: "外置空桩", key: "stubs" },
    ];
    const nav = links
      .map(function (l) {
        const cls = l.key === active ? "sb-active" : "";
        return '<a class="' + cls + '" href="' + l.href + '">' + l.label + "</a>";
      })
      .join("");
    el.innerHTML =
      '<header class="sb-topbar">' +
      '<span class="sb-brand">盐田晒卤结晶台</span>' +
      '<nav class="sb-nav">' +
      nav +
      "</nav>" +
      '<div class="sb-user">' +
      (user.display_name || user.username || "未命名") +
      " · " +
      (user.role === "writer" ? "写权限" : "只读") +
      '<br><button type="button" class="sb-btn sb-btn-secondary" id="sb-logout-btn" style="margin-top:4px;padding:2px 8px;font-size:12px">退出</button>' +
      "</div>" +
      "</header>";
    const logout = document.getElementById("sb-logout-btn");
    if (logout) {
      logout.addEventListener("click", async function () {
        try {
          await api("/api/auth/logout", { method: "POST" });
        } catch (_e) {
          /* 忽略 */
        }
        clearSession();
        window.location.href = "/login";
      });
    }
  }

  function showAlert(containerId, message, isError) {
    const box = document.getElementById(containerId);
    if (!box) return;
    box.className = "sb-alert " + (isError ? "sb-alert-error" : "sb-alert-ok");
    box.textContent = message;
    box.classList.remove("sb-hidden");
  }

  function formatTon(v) {
    const n = Number(v);
    if (Number.isNaN(n)) return "—";
    return n.toFixed(2) + " 吨";
  }

  function renderTable(tbodyId, rows, columns) {
    const tb = document.getElementById(tbodyId);
    if (!tb) return;
    if (!rows || !rows.length) {
      tb.innerHTML = '<tr><td colspan="' + columns.length + '">暂无数据</td></tr>';
      return;
    }
    tb.innerHTML = rows
      .map(function (row) {
        const tds = columns
          .map(function (col) {
            let val = row[col.key];
            if (col.format) val = col.format(val, row);
            return "<td>" + (val == null ? "—" : val) + "</td>";
          })
          .join("");
        return "<tr>" + tds + "</tr>";
      })
      .join("");
  }

  /* ===== SB-F03：西滩闸链 ↔ 池账木牌锁钉同源灯态（单一数据源 /api/tide/lock-status） ===== */

  function escapeHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function lampBadge(gate) {
    const cls = gate.lamp === "green" ? "sb-lamp-green" : "sb-lamp-red";
    const text = gate.lock_state === "locked" ? "锁钉已锁定 · 写口开" : "锁钉未锁定 · 写口禁";
    return '<span class="sb-lamp ' + cls + '"><span class="sb-lamp-dot"></span>' + text + "</span>";
  }

  function gateCardHtml(gate) {
    const stateText = gate.lock_state === "locked" ? "已锁定" : "未锁定（闸链松扣 " + Number(gate.chain_loose_half_turns || 0) + " 圈）";
    const tempText =
      gate.temp_diff_c == null
        ? "温差未抄录"
        : "锁钉 " + gate.nail_temp_c + "℃ / 木牌 " + gate.plaque_temp_c + "℃（温差 " + gate.temp_diff_c + "℃）";
    const windText = gate.wind_dir ? gate.wind_dir + (gate.wind_level ? " " + gate.wind_level : "") : "风向未抄录";
    const lockInfo = gate.locked_by
      ? "锁钉人：" + escapeHtml(gate.locked_by) + " @ " + gate.locked_at
      : gate.opened_by
        ? "现场状态：" + escapeHtml(gate.opened_by) + " @ " + (gate.opened_at || "—")
        : "—";
    return (
      '<article class="sb-gate-card" data-gate-key="' + escapeHtml(gate.gate_key) + '">' +
      "<h4>" + escapeHtml(gate.gate_name || gate.gate_key) + " " + lampBadge(gate) + "</h4>" +
      '<div class="sb-gate-meta">' +
      "闸键：<b>" + escapeHtml(gate.gate_key) + "</b>｜池账：<b>" + escapeHtml(gate.pond_code) + "</b><br>" +
      "同源编号：<b>" + escapeHtml(gate.source_seal_no) + "</b><br>" +
      "铁链锈蚀编号：" + escapeHtml(gate.chain_rust_no) + "｜木牌锁钉编号：" + escapeHtml(gate.plaque_nail_no) + "<br>" +
      "锁态：<b>" + stateText + "</b><br>" + tempText + "<br>" + windText + "<br>" + lockInfo +
      (gate.note ? "<br>备注：" + escapeHtml(gate.note) : "") +
      "</div>" +
      '<div class="sb-gate-actions">' +
      '<button type="button" class="sb-btn sb-btn-secondary" data-verify-round="1" data-gate="' + escapeHtml(gate.gate_key) + '">手工核对·第1遍</button>' +
      '<button type="button" class="sb-btn sb-btn-secondary" data-verify-round="2" data-gate="' + escapeHtml(gate.gate_key) + '">手工核对·第2遍</button>' +
      "</div></article>"
    );
  }

  async function fetchLockStatus() {
    return await api("/api/tide/lock-status");
  }

  function paintEvapWriteLamp(status, targetGate) {
    const lamp = document.getElementById("sb-evap-write-lamp");
    const text = document.getElementById("sb-evap-write-lamp-text");
    const submit = document.getElementById("sb-evap-submit");
    const hint = document.getElementById("sb-evap-port-hint");
    if (!status) return null;
    const gate = targetGate || status.west_beach || (status.gates || [])[0];
    if (!lamp || !gate) return null;
    // 灯态只认同源锁态载荷：write_port_open 由后端按 lock_state 派生
    const open = gate.write_port_open === true || gate.lock_state === "locked";
    lamp.classList.remove("sb-lamp-red", "sb-lamp-green");
    lamp.classList.add(open ? "sb-lamp-green" : "sb-lamp-red");
    lamp.setAttribute("data-write-port", open ? "open" : "closed");
    lamp.setAttribute("data-gate-key", gate.gate_key);
    if (text) {
      text.textContent =
        (open ? "写口绿灯：" : "写口红灯：") +
        gate.gate_name + "（" + gate.source_seal_no + "）" + (open ? "锁钉已核验，正式采集放行" : "未锁定，正式写口禁开");
    }
    if (submit) submit.disabled = !open;
    if (hint) {
      if (open) {
        hint.className = "sb-alert sb-alert-ok";
        hint.textContent = "池账木牌锁钉已锁定（" + gate.source_seal_no + "），正式写口开启。";
      } else {
        hint.className = "sb-alert sb-alert-error";
        hint.textContent =
          "西滩 " + gate.gate_key + " 池账木牌锁钉未锁定（闸链松扣 " +
          Number(gate.chain_loose_half_turns || 0) + " 圈）；请到「纳潮池账」页核验同源编号并锁钉后再采集。";
      }
    }
    return gate;
  }

  async function renderEvapLamps() {
    const status = await fetchLockStatus();
    const strip = document.getElementById("sb-evap-lock-lamp");
    if (strip) {
      strip.innerHTML = (status.gates || []).map(function (g) {
        return '<div class="sb-lamp-card ' + (g.lamp === "green" ? "sb-lamp-green" : "sb-lamp-red") + '">' +
          '<span class="sb-lamp-dot"></span><div>' +
          '<div class="sb-lamp-text">' + escapeHtml(g.gate_name || g.gate_key) + " " +
          (g.lock_state === "locked" ? "绿灯·已锁" : "红灯·未锁") + "</div>" +
          '<div class="sb-lamp-detail">同源号 ' + escapeHtml(g.source_seal_no) +
          "｜松扣 " + Number(g.chain_loose_half_turns || 0) + " 圈｜" +
          (g.wind_dir || "风向未抄录") + "</div></div></div>";
      }).join("");
    }
    return status;
  }

  async function renderGatePanel() {
    const panel = document.getElementById("sb-gate-panel");
    if (!panel) return null;
    const status = await fetchLockStatus();
    panel.innerHTML = (status.gates || []).map(gateCardHtml).join("") || '<div class="sb-card">暂无闸牌台账</div>';
    const select = document.getElementById("sb-gate-key-select");
    if (select) {
      const current = select.value;
      select.innerHTML = (status.gates || [])
        .map(function (g) {
          return '<option value="' + escapeHtml(g.gate_key) + '">' +
            escapeHtml(g.gate_key) + " " + escapeHtml(g.gate_name || "") + "（" +
            (g.lock_state === "locked" ? "已锁" : "未锁") + "）</option>";
        })
        .join("");
      if (current) select.value = current;
    }
    panel.querySelectorAll("[data-verify-round]").forEach(function (btn) {
      btn.addEventListener("click", async function () {
        const key = btn.getAttribute("data-gate");
        const round = parseInt(btn.getAttribute("data-verify-round"), 10);
        const gate = (status.gates || []).find(function (g) { return g.gate_key === key; });
        try {
          await api("/api/tide/gates/" + encodeURIComponent(key) + "/verify", {
            method: "POST",
            body: {
              round: round,
              chain_rust_no_seen: gate.chain_rust_no,
              plaque_nail_no_seen: gate.plaque_nail_no,
              note: "页面发起第" + round + "遍手工核对（链号/木牌号对读）",
            },
          });
          showAlert("sb-ponds-alert", key + " 第" + round + "遍手工核对一致，已入编年", false);
          renderGatePanel();
        } catch (err) {
          showAlert("sb-ponds-alert", "核对失败：" + err.message, true);
        }
      });
    });
    return status;
  }

  async function renderIndexGateLamp() {
    const mount = document.getElementById("sb-index-gate-lamp");
    if (!mount) return;
    const status = await fetchLockStatus();
    mount.innerHTML = (status.gates || [])
      .map(function (g) {
        return '<div class="sb-lamp-card ' + (g.lamp === "green" ? "sb-lamp-green" : "sb-lamp-red") + '">' +
          '<span class="sb-lamp-dot"></span><div>' +
          '<div class="sb-lamp-text">' + escapeHtml(g.gate_name || g.gate_key) + "：" +
          (g.lock_state === "locked" ? "锁钉已锁定" : "未锁定 · 写口禁") + "</div>" +
          '<div class="sb-lamp-detail">' + escapeHtml(g.source_seal_no) +
          "｜温差 " + (g.temp_diff_c == null ? "—" : g.temp_diff_c + "℃") +
          "｜" + escapeHtml(g.wind_dir || "风向未抄录") + "</div></div></div>";
      })
      .join("");
  }

  async function renderInspectCrossread() {
    const evapBox = document.getElementById("sb-crossread-evap");
    const gateBox = document.getElementById("sb-crossread-gate");
    const verdict = document.getElementById("sb-crossread-verdict");
    if (!evapBox || !gateBox || !verdict) return;
    const [readings, status] = await Promise.all([
      api("/api/evap/readings"),
      fetchLockStatus(),
    ]);
    const latest = (readings.items || [])[0];
    const west = status.west_beach;
    if (latest) {
      evapBox.innerHTML =
        "<b>蒸发最新正式点</b><br>池：" + escapeHtml(latest.pool_code) +
        "<br>卤度：" + latest.brix_value + "°Brix" +
        "<br>采样：" + escapeHtml(latest.sampled_at) +
        "<br>操作员：" + escapeHtml(latest.operator_name) +
        "<br>来源：" + escapeHtml(latest.refract_source) +
        (latest.tide_ledger_id ? "<br>关联池账ID：" + latest.tide_ledger_id : "");
    } else {
      evapBox.textContent = "蒸发最新点：暂无正式采集";
    }
    if (west) {
      gateBox.innerHTML =
        "<b>池账木牌留影（同源锁钉）</b><br>闸：" + escapeHtml(west.gate_name || west.gate_key) +
        "<br>同源号：" + escapeHtml(west.source_seal_no) +
        "<br>锁态：<b>" + (west.lock_state === "locked" ? "已锁定" : "未锁定（松扣 " + Number(west.chain_loose_half_turns || 0) + " 圈）") + "</b>" +
        "<br>温差：" + (west.temp_diff_c == null ? "—" : west.temp_diff_c + "℃") +
        "｜风向：" + escapeHtml(west.wind_dir || "—");
    } else {
      gateBox.textContent = "池账木牌：暂无台账";
    }
    // 对读判定：最新点所属受控闸必须已锁；未锁闸出现新正式点即冲突（TDC-03）。
    let matchedGate = null;
    if (latest) {
      matchedGate = (status.gates || []).find(function (g) {
        return latest.pool_code && latest.pool_code.indexOf(g.pond_code) === 0;
      });
    }
    if (matchedGate && matchedGate.lock_state !== "locked") {
      verdict.textContent = "对读冲突";
      verdict.className = "sb-crossread-verdict sb-crossread-conflict";
    } else if (matchedGate && matchedGate.lock_state === "locked") {
      verdict.textContent = "对读一致";
      verdict.className = "sb-crossread-verdict sb-crossread-ok";
    } else {
      verdict.textContent = "常规册对读";
      verdict.className = "sb-crossread-verdict sb-crossread-ok";
    }
  }

  async function pageIndex() {
    requireAuth();
    mountTopbar("index");
    const data = await api("/api/dashboard/summary");
    const meta = await api("/api/meta");
    document.getElementById("sb-meta-name").textContent = meta.name;
    document.getElementById("sb-meta-chain").textContent = meta.main_chain;
    document.getElementById("sb-stat-ponds").textContent = (data.ponds || []).length;
    document.getElementById("sb-stat-unsealed").textContent = data.unsealed_evap_count || 0;
    document.getElementById("sb-stat-yards").textContent = (data.yards || []).length;
    document.getElementById("sb-stat-ships").textContent = (data.recent_shipments || []).length;
    renderTable("sb-ship-tbody", data.recent_shipments, [
      { key: "ship_code" },
      { key: "consignee" },
      { key: "ship_ton", format: formatTon },
      { key: "shipped_at" },
    ]);
    await renderIndexGateLamp();
  }

  async function pageLogin() {
    const form = document.getElementById("sb-login-form");
    if (!form) return;
    form.addEventListener("submit", async function (ev) {
      ev.preventDefault();
      const fd = new FormData(form);
      try {
        const res = await api("/api/auth/login", {
          method: "POST",
          body: {
            username: fd.get("username"),
            password: fd.get("password"),
          },
        });
        setSession(res.token, {
          username: res.username,
          role: res.role,
          display_name: res.display_name,
        });
        window.location.href = "/index";
      } catch (err) {
        showAlert("sb-login-alert", err.message || "登录失败", true);
      }
    });
  }

  async function pagePonds() {
    requireAuth();
    mountTopbar("ponds");
    const list = await api("/api/tide/ledgers");
    renderTable("sb-tide-tbody", list.items, [
      { key: "pond_code" },
      { key: "tide_date" },
      { key: "inflow_cubic" },
      { key: "salinity_start" },
      { key: "salinity_end" },
      { key: "recorder" },
    ]);
    await renderGatePanel();
    const user = getUser();
    const form = document.getElementById("sb-tide-form");
    if (form && user.role === "writer" && !form.dataset.sbWired) {
      form.dataset.sbWired = "1";
      form.classList.remove("sb-hidden");
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/tide/ledgers", {
            method: "POST",
            body: {
              pond_code: fd.get("pond_code"),
              tide_date: fd.get("tide_date"),
              inflow_cubic: parseFloat(fd.get("inflow_cubic")),
              salinity_start: parseFloat(fd.get("salinity_start")),
              salinity_end: parseFloat(fd.get("salinity_end")),
              note: fd.get("note") || "",
            },
          });
          showAlert("sb-ponds-alert", "纳潮账已登记", false);
          pagePonds();
        } catch (err) {
          showAlert("sb-ponds-alert", err.message, true);
        }
      });
    }

    const lockForm = document.getElementById("sb-gate-lock-form");
    if (lockForm && user.role === "writer" && !lockForm.dataset.sbWired) {
      lockForm.dataset.sbWired = "1";
      lockForm.classList.remove("sb-hidden");
      lockForm.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const fd = new FormData(lockForm);
        const key = (fd.get("gate_key") || "XT-03").toString().trim();
        try {
          await api("/api/tide/gates/" + encodeURIComponent(key) + "/lock", {
            method: "POST",
            body: {
              nail_no: fd.get("nail_no"),
              chain_no: fd.get("chain_no"),
              temp_nail_c: parseFloat(fd.get("temp_nail_c")),
              temp_plaque_c: parseFloat(fd.get("temp_plaque_c")),
              wind_dir: fd.get("wind_dir"),
              wind_level: fd.get("wind_level"),
              footprint_code: fd.get("footprint_code") || "",
              note: fd.get("note") || "",
            },
          });
          showAlert("sb-ponds-alert", key + " 同源锁钉核验通过，池账已锁定；蒸发写口转绿", false);
          await renderGatePanel();
        } catch (err) {
          showAlert("sb-ponds-alert", "锁钉被拒：" + err.message, true);
        }
      });
    }
  }

  async function pageEvaporate() {
    requireAuth();
    mountTopbar("evaporate");
    const list = await api("/api/evap/readings");
    renderTable("sb-evap-tbody", list.items, [
      { key: "pool_code" },
      { key: "sampled_at" },
      { key: "brix_value" },
      { key: "refract_source" },
      { key: "operator_name" },
      { key: "id", format: function () { return "正式册"; } },
    ]);
    const form = document.getElementById("sb-evap-form");
    const user = getUser();

    let lockStatus = null;
    try {
      lockStatus = await renderEvapLamps();
    } catch (_e) {
      lockStatus = null;
    }
    const tideList = await api("/api/tide/ledgers").catch(function () { return { items: [] }; });
    const ledgerPond = {};
    (tideList.items || []).forEach(function (r) { ledgerPond[String(r.id)] = r.pond_code; });

    const ledgerInput = form ? form.querySelector('input[name="tide_ledger_id"]') : null;
    const poolInput = form ? form.querySelector('input[name="pool_code"]') : null;
    if (ledgerInput && !ledgerInput.value) {
      const xt = (tideList.items || []).find(function (r) { return r.pond_code === "XT-03"; });
      if (xt) ledgerInput.value = String(xt.id);
    }

    function resolveTargetGate() {
      if (!lockStatus) return null;
      const lid = ledgerInput && ledgerInput.value ? parseInt(ledgerInput.value, 10) : null;
      if (lid && ledgerPond[String(lid)]) {
        const byPond = (lockStatus.gates || []).find(function (g) {
          return g.pond_code === ledgerPond[String(lid)];
        });
        if (byPond) return byPond;
      }
      const pool = poolInput && poolInput.value ? poolInput.value.trim().toUpperCase() : "";
      if (pool) {
        const matches = (lockStatus.gates || [])
          .filter(function (g) { return pool.indexOf(g.pond_code) === 0; })
          .sort(function (a, b) { return b.pond_code.length - a.pond_code.length; });
        if (matches.length) return matches[0];
      }
      return lockStatus.west_beach || (lockStatus.gates || [])[0] || null;
    }

    function refreshPort() {
      const target = resolveTargetGate();
      const gate = paintEvapWriteLamp(lockStatus, target);
      if (user.role !== "writer") {
        const submit = document.getElementById("sb-evap-submit");
        const hint = document.getElementById("sb-evap-port-hint");
        if (submit) submit.disabled = true;
        if (hint) {
          hint.className = "sb-alert sb-alert-error";
          hint.textContent = "当前为只读席，身份鉴权禁止代签蒸发写口；请使用写权限账号（salter/cailu）。";
        }
      }
      return gate;
    }
    try {
      refreshPort();
    } catch (lampErr) {
      console.error("写口灯态渲染失败", lampErr);
    }
    if (ledgerInput && !ledgerInput.dataset.sbWired) {
      ledgerInput.dataset.sbWired = "1";
      ledgerInput.addEventListener("input", refreshPort);
    }
    if (poolInput && !poolInput.dataset.sbWired) {
      poolInput.dataset.sbWired = "1";
      poolInput.addEventListener("input", refreshPort);
    }

    if (form && user.role === "writer" && !form.dataset.sbWired) {
      form.dataset.sbWired = "1";
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/evap/readings/manual", {
            method: "POST",
            body: {
              pool_code: fd.get("pool_code"),
              brix_value: parseFloat(fd.get("brix_value")),
              surface_temp_c: parseFloat(fd.get("surface_temp_c")),
              tide_ledger_id: fd.get("tide_ledger_id")
                ? parseInt(fd.get("tide_ledger_id"), 10)
                : null,
            },
          });
          showAlert("sb-evap-alert", "正式卤度采集已保存入正式册（锁态事务核验通过）", false);
          pageEvaporate();
        } catch (err) {
          showAlert("sb-evap-alert", err.message, true);
          refreshPort();
        }
      });
    }
  }

  async function pageSeal() {
    requireAuth();
    mountTopbar("seal");
    const sealed = await api("/api/seal/list");
    renderTable("sb-seal-tbody", sealed.items, [
      { key: "seal_code" },
      { key: "pool_code" },
      { key: "sealed_brix" },
      { key: "witness" },
      { key: "status" },
    ]);
    const unsealed = await api("/api/evap/unsealed");
    const tb = document.getElementById("sb-unsealed-tbody");
    const user = getUser();
    if (tb) {
      if (!unsealed.items || !unsealed.items.length) {
        tb.innerHTML = '<tr><td colspan="5">全部采集已封存</td></tr>';
      } else {
        tb.innerHTML = unsealed.items
          .map(function (row) {
            const btn =
              user.role === "writer"
                ? '<button type="button" class="sb-btn" data-seal-id="' +
                  row.id +
                  '">封存快照</button>'
                : "—";
            return (
              "<tr><td>" +
              row.id +
              "</td><td>" +
              row.pool_code +
              "</td><td>" +
              row.brix_value +
              "</td><td>" +
              row.sampled_at +
              "</td><td>" +
              btn +
              "</td></tr>"
            );
          })
          .join("");
      }
      tb.querySelectorAll("[data-seal-id]").forEach(function (btn) {
        btn.addEventListener("click", async function () {
          const id = parseInt(btn.getAttribute("data-seal-id"), 10);
          try {
            await api("/api/seal/create", {
              method: "POST",
              body: { evap_reading_id: id, witness: "" },
            });
            showAlert("sb-seal-alert", "快照已封存", false);
            pageSeal();
          } catch (err) {
            showAlert("sb-seal-alert", err.message, true);
          }
        });
      });
    }
  }

  async function pageCrystal() {
    requireAuth();
    mountTopbar("crystal");
    const certs = await api("/api/crystal/certs");
    renderTable("sb-cert-tbody", certs.items, [
      { key: "cert_code" },
      { key: "seal_code" },
      { key: "grade_class" },
      { key: "net_ton", format: formatTon },
      { key: "qualified", format: function (v) {
          return v ? "合格" : "不合格";
        } },
    ]);
    const form = document.getElementById("sb-grade-form");
    const user = getUser();
    if (form && user.role === "writer") {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/crystal/issue", {
            method: "POST",
            body: {
              brine_seal_id: parseInt(fd.get("brine_seal_id"), 10),
              grade_class: fd.get("grade_class"),
              net_ton: parseFloat(fd.get("net_ton")),
              moisture_pct: parseFloat(fd.get("moisture_pct")),
            },
          });
          showAlert("sb-crystal-alert", "正式分级证已签发", false);
          pageCrystal();
        } catch (err) {
          showAlert("sb-crystal-alert", err.message, true);
        }
      });
    }
  }

  async function pageMounds() {
    requireAuth();
    mountTopbar("mounds");
    const mounds = await api("/api/mound/list");
    renderTable("sb-mound-tbody", mounds.items, [
      { key: "mound_code" },
      { key: "yard_slot" },
      { key: "cert_code" },
      { key: "stacked_ton", format: formatTon },
      { key: "remain_ton", format: formatTon },
    ]);
    const form = document.getElementById("sb-mound-form");
    const user = getUser();
    if (form && user.role === "writer") {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/mound/stack", {
            method: "POST",
            body: {
              grade_cert_id: parseInt(fd.get("grade_cert_id"), 10),
              yard_slot: fd.get("yard_slot"),
              stacked_ton: parseFloat(fd.get("stacked_ton")),
            },
          });
          showAlert("sb-mound-alert", "堆坨入库完成", false);
          pageMounds();
        } catch (err) {
          showAlert("sb-mound-alert", err.message, true);
        }
      });
    }
  }

  async function pageShip() {
    requireAuth();
    mountTopbar("ship");
    const ships = await api("/api/ship/list");
    renderTable("sb-ship-tbody", ships.items, [
      { key: "ship_code" },
      { key: "mound_code" },
      { key: "ship_ton", format: formatTon },
      { key: "consignee" },
      { key: "shipped_at" },
    ]);
    const form = document.getElementById("sb-ship-form");
    const user = getUser();
    if (form && user.role === "writer") {
      form.addEventListener("submit", async function (ev) {
        ev.preventDefault();
        const fd = new FormData(form);
        try {
          await api("/api/ship/dispatch", {
            method: "POST",
            body: {
              mound_id: parseInt(fd.get("mound_id"), 10),
              ship_ton: parseFloat(fd.get("ship_ton")),
              consignee: fd.get("consignee"),
            },
          });
          showAlert("sb-ship-alert", "发运扣坨已记账", false);
          pageShip();
        } catch (err) {
          showAlert("sb-ship-alert", err.message, true);
        }
      });
    }
  }

  async function pageStubs() {
    requireAuth();
    mountTopbar("stubs");
    async function refresh() {
      const r = await api("/api/stubs/refract/status");
      const h = await api("/api/stubs/humidity/status");
      document.getElementById("sb-refract-status").textContent = JSON.stringify(r, null, 2);
      document.getElementById("sb-humidity-status").textContent = JSON.stringify(h, null, 2);
    }
    await refresh();
    renderInspectCrossread().catch(function (err) {
      const v = document.getElementById("sb-crossread-verdict");
      if (v) {
        v.textContent = "对读失败";
        v.className = "sb-crossread-verdict sb-crossread-conflict";
      }
      console.error("crossread failed", err);
    });
    const user = getUser();
    if (user.role === "writer") {
      document.getElementById("sb-stub-actions").classList.remove("sb-hidden");
    }
    document.getElementById("sb-refract-connect").addEventListener("click", async function () {
      const cable = document.getElementById("sb-cable-id").value;
      await api("/api/stubs/refract/connect", { method: "POST", body: { cable_id: cable } });
      await refresh();
    });
    document.getElementById("sb-humidity-pair").addEventListener("click", async function () {
      const sn = document.getElementById("sb-sensor-sn").value;
      await api("/api/stubs/humidity/pair", { method: "POST", body: { sensor_sn: sn } });
      await refresh();
    });
  }

  /** 页面入口由 body[data-sb-page] 决定 */
  document.addEventListener("DOMContentLoaded", function () {
    const page = document.body.getAttribute("data-sb-page");
    const map = {
      login: pageLogin,
      index: pageIndex,
      ponds: pagePonds,
      evaporate: pageEvaporate,
      seal: pageSeal,
      crystal: pageCrystal,
      mounds: pageMounds,
      ship: pageShip,
      stubs: pageStubs,
    };
    if (page && map[page]) {
      map[page]().catch(function (err) {
        console.error(err);
        if (page !== "login") {
          showAlert("sb-global-alert", err.message || "加载失败", true);
        }
      });
    }
  });

  window.SaltbrineUI = {
    api: api,
    getToken: getToken,
    requireAuth: requireAuth,
    mountTopbar: mountTopbar,
    showAlert: showAlert,
    renderTable: renderTable,
  };
})();