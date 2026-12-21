(() => {
  const state = {
    tab: "overview",
    users: [],
    activeUserId: "",
    activeProfile: null,
    schedules: [],
    diagnostics: null,
    dryRunLocked: false,
    rawHtmlMode: false,
    lastPreviewHtml: "",
    pollTimer: null,
  };

  const $ = (id) => document.getElementById(id);

  function esc(val) {
    return String(val ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  let toastTimer = null;
  function notify(msg, isError = false) {
    const el = $("toast");
    el.textContent = msg;
    el.className = isError ? "toast error" : "toast";
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 4000);
  }

  async function api(path, options = {}) {
    const opts = { headers: { "Content-Type": "application/json" }, ...options };
    const res = await fetch(path, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `HTTP ${res.status}`);
    }
    return data;
  }

  function linesToList(text) {
    return String(text || "")
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  function csvToList(text) {
    return String(text || "")
      .split(/[,\n]/)
      .map((s) => s.trim())
      .filter(Boolean);
  }

  function statusBadge(status) {
    const s = String(status || "").toLowerCase();
    if (["active", "completed", "processed"].includes(s)) return `<span class="badge badge-ok">${esc(s)}</span>`;
    if (["due", "running", "intro-sent"].includes(s)) return `<span class="badge badge-warn">${esc(s)}</span>`;
    if (["backed_off", "failed", "quarantined"].includes(s)) return `<span class="badge badge-danger">${esc(s)}</span>`;
    return `<span class="badge badge-neutral">${esc(s || "unknown")}</span>`;
  }

  function setTab(tab) {
    state.tab = tab;
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tab);
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `tab-${tab}`);
    });
    const activeBtn = document.querySelector(`.nav-btn[data-tab="${tab}"]`);
    $("view-title").textContent = activeBtn ? activeBtn.textContent : tab;
    loadTabData(tab);
  }

  function applyDiagnosticsMetadata(diag) {
    state.diagnostics = diag;
    const locked = Boolean(diag && diag.runtime && diag.runtime.dry_run_locked);
    state.dryRunLocked = locked;
    ["daemon-dry-run", "rc-tick-dry", "rc-prompt-dry", "rc-cmd-dry"].forEach((id) => {
      const cb = $(id);
      if (!cb) return;
      if (locked) cb.checked = true;
      cb.disabled = locked;
    });
    const minInterval = (diag && diag.runtime && diag.runtime.min_interval_minutes) || 30;
    $("sf-every-minutes").min = String(minInterval);
    $("sf-every-minutes-label").textContent = `Every Minutes (>=${minInterval})`;

    const codes = (diag && diag.quotas && diag.quotas.spot_metal_codes) || [];
    const checked = new Set(Array.from(document.querySelectorAll("#pf-metals-group input:checked")).map((cb) => cb.value));
    $("pf-metals-group").innerHTML = codes
      .map(
        (code) =>
          `<label class="metal-pill"><input type="checkbox" value="${esc(code)}" ${checked.has(code) ? "checked" : ""}> ${esc(code)}</label>`
      )
      .join("");
    updateQuotaBadges();
  }

  async function ensureDiagnostics() {
    const diag = await api("/api/diagnostics");
    applyDiagnosticsMetadata(diag);
    return diag;
  }

  async function loadOverview() {
    const data = await api("/api/overview");
    const m = data.metrics;
    const cards = [
      ["Users", m.users_total],
      ["Active Scheds", m.active_schedules],
      ["Due Now", m.due_schedules],
      ["Backed Off", m.backed_off_schedules],
      ["Quarantined", m.quarantined_emails],
      ["Webhooks 24h", m.webhooks_24h],
    ];
    $("metrics-grid").innerHTML = cards
      .map(([k, v]) => `<div class="metric-card"><div class="metric-label">${esc(k)}</div><div class="metric-value">${esc(v)}</div></div>`)
      .join("");

    renderDaemonStatus(data.daemon);
    renderJobsTables(data.jobs || []);
    renderActivity(data.activity || []);
  }

  function renderDaemonStatus(d) {
    const running = Boolean(d.running);
    const locked = Boolean(d.dry_run_locked);
    state.dryRunLocked = locked;
    $("daemon-dot").classList.toggle("running", running);
    $("daemon-pill-text").textContent = running ? `Running (${d.in_flight_count} active)` : "Daemon Stopped";
    const dryOn = locked || Boolean(d.config && d.config.dry_run);
    $("topbar-dryrun-badge").textContent = `Dry-Run: ${dryOn ? (locked ? "LOCKED ON" : "ON") : "OFF"}`;
    $("topbar-dryrun-badge").className = dryOn ? "badge badge-ok" : "badge badge-danger";
    $("daemon-dry-run").checked = dryOn;
    $("daemon-dry-run").disabled = locked;
    const inFlight = (d.in_flight_users || []).join(", ") || "none";
    $("daemon-status-strip").textContent = running
      ? `RUNNING since ${d.started_at} | schedule=${d.config.schedule_seconds}s | poll=${d.config.poll_seconds}s | workers=${d.config.workers} | in_flight=[${inFlight}]`
      : `STOPPED | dry_run_default=${dryOn ? "ON" : "OFF"}${locked ? " (locked)" : ""} | in_flight=[${inFlight}]`;
  }

  function renderJobsTables(jobs) {
    $("overview-jobs-body").innerHTML = jobs.length
      ? jobs
          .slice(0, 12)
          .map(
            (j) =>
              `<tr><td>${esc(j.kind)}</td><td>${esc(j.user_id || "all")}</td><td>${statusBadge(j.status)}</td><td>${j.dry_run ? "yes" : "no"}</td><td>${esc(j.summary)}</td><td>${esc(j.started_at)}</td></tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="hint">No jobs yet.</td></tr>`;

    $("jobs-console-list").innerHTML = jobs.length
      ? jobs
          .map(
            (j) =>
              `<div class="job-card"><div class="job-meta"><strong>${esc(j.kind.toUpperCase())} (${esc(j.user_id || "all")})</strong><span>${statusBadge(j.status)} ${esc(j.started_at)}</span></div><div class="hint">${esc(j.summary)}</div>${
                j.output ? `<pre class="job-output">${esc(j.output)}</pre>` : ""
              }${j.error ? `<pre class="job-output" style="color:#9f2d20">${esc(j.error)}</pre>` : ""}</div>`
          )
          .join("")
      : `<div class="hint">No runs yet.</div>`;
  }

  function renderActivity(items) {
    $("activity-list").innerHTML = items.length
      ? items
          .map(
            (a) =>
              `<div class="activity-item ${a.level === "error" ? "error" : ""}"><strong>[${esc(a.kind)}]</strong> ${
                a.user_id ? `<code>${esc(a.user_id)}</code> ` : ""
              }${esc(a.message)} <span class="hint">(${esc(a.timestamp)})</span></div>`
          )
          .join("")
      : `<div class="hint">No daemon activity recorded yet.</div>`;
  }

  function clearActiveUserPanels() {
    state.activeProfile = null;
    state.schedules = [];
    $("ob-state-text").textContent = "No user selected";
    $("thread-meta").textContent = "No thread data";
    $("profile-form").reset();
    $("tickers-editor").innerHTML = "";
    $("feeds-editor").innerHTML = "";
    document.querySelectorAll("#pf-metals-group input").forEach((cb) => {
      cb.checked = false;
    });
    updateQuotaBadges();
    $("schedules-table-body").innerHTML = `<tr><td colspan="8" class="hint">No user selected.</td></tr>`;
    $("preview-meta-text").textContent = "No user selected";
    $("preview-frame").srcdoc = "";
    $("preview-raw").textContent = "";
    $("rate-limits-list").innerHTML = `<div class="hint">No user selected.</div>`;
  }

  async function loadUsers() {
    const data = await api("/api/users");
    state.users = data.users || [];
    const sel = $("active-user-select");
    const prev = state.activeUserId;
    sel.innerHTML = state.users.length
      ? state.users.map((u) => `<option value="${esc(u.user_id)}">${esc(u.user_id)} (${esc(u.email || "no-email")})</option>`).join("")
      : `<option value="">No users</option>`;

    if (prev && state.users.some((u) => u.user_id === prev)) {
      state.activeUserId = prev;
    } else if (state.users.length) {
      state.activeUserId = state.users[0].user_id;
    } else {
      state.activeUserId = "";
    }
    sel.value = state.activeUserId;

    $("users-table-body").innerHTML = state.users.length
      ? state.users
          .map((u) => {
            const st = u.onboarding_completed ? "active" : u.intro_sent_at ? "intro-sent" : "new";
            return `<tr>
              <td><strong>${esc(u.user_id)}</strong></td>
              <td>${statusBadge(st)}</td>
              <td>${esc(u.email || "-")}</td>
              <td>${esc(u.reply_to || "-")}</td>
              <td>${esc(u.timezone)}</td>
              <td>${esc(u.active_schedules)}</td>
              <td class="btn-row">
                <button class="btn btn-sm" data-select-user="${esc(u.user_id)}">Select</button>
                <button class="btn btn-sm" data-edit-user="${esc(u.user_id)}">Edit</button>
                <button class="btn btn-danger btn-sm" data-del-user="${esc(u.user_id)}">Delete</button>
              </td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="7" class="hint">No users configured yet. Create one on the right.</td></tr>`;

    if (state.activeUserId) {
      await loadActiveUserDetails();
    } else {
      clearActiveUserPanels();
    }
  }

  async function loadActiveUserDetails() {
    if (!state.activeUserId) {
      clearActiveUserPanels();
      return;
    }
    const data = await api(`/api/users/${encodeURIComponent(state.activeUserId)}`);
    state.activeProfile = data.profile;
    populateLifecycle(data.profile);
    populateProfileForm(data.profile);
  }

  function populateLifecycle(p) {
    const ob = p.onboarding || {};
    const status = ob.completed ? "Completed (Active)" : ob.intro_sent_at ? `Intro Sent (${ob.intro_sent_at})` : "New (Intro Not Sent)";
    $("ob-state-text").textContent = status;
    const th = (p.inbox || {}).thread || {};
    $("thread-meta").textContent = JSON.stringify(th, null, 2);
  }

  function addTickerRow(item = { symbol: "", label: "", category: "" }) {
    const row = document.createElement("div");
    row.className = "dyn-row dyn-row-ticker";
    row.innerHTML = `
      <input type="text" class="input tk-sym" placeholder="AAPL" value="${esc(item.symbol || "")}">
      <input type="text" class="input tk-lbl" placeholder="Apple Inc" value="${esc(item.label || "")}">
      <input type="text" class="input tk-cat" placeholder="equities" value="${esc(item.category || "")}">
      <button type="button" class="btn btn-danger btn-sm rm-row">x</button>
    `;
    row.querySelector(".rm-row").addEventListener("click", () => {
      row.remove();
      updateQuotaBadges();
    });
    $("tickers-editor").appendChild(row);
    updateQuotaBadges();
  }

  function addFeedRow(item = { name: "", url: "" }) {
    const row = document.createElement("div");
    row.className = "dyn-row dyn-row-feed";
    row.innerHTML = `
      <input type="text" class="input fd-name" placeholder="Reuters" value="${esc(item.name || "")}">
      <input type="url" class="input fd-url" placeholder="https://example.com/rss" value="${esc(item.url || "")}">
      <button type="button" class="btn btn-danger btn-sm rm-row">x</button>
    `;
    row.querySelector(".rm-row").addEventListener("click", () => {
      row.remove();
      updateQuotaBadges();
    });
    $("feeds-editor").appendChild(row);
    updateQuotaBadges();
  }

  function updateQuotaBadges() {
    const q = (state.diagnostics && state.diagnostics.quotas) || {};
    const tCount = document.querySelectorAll("#tickers-editor .dyn-row").length;
    const cCount = csvToList($("pf-crypto").value).length;
    const mCount = document.querySelectorAll("#pf-metals-group input:checked").length;
    const topCount = linesToList($("pf-topics").value).length;
    const fCount = document.querySelectorAll("#feeds-editor .dyn-row").length;
    $("tracking-quotas").innerHTML = [
      `Tickers ${tCount}/${q.max_tickers ?? "?"}`,
      `Crypto ${cCount}/${q.max_crypto ?? "?"}`,
      `Metals ${mCount}/${q.max_spot_metals ?? "?"}`,
      `Topics ${topCount}/${q.max_topics ?? "?"}`,
      `Feeds ${fCount}/${q.max_feeds ?? "?"}`,
    ]
      .map((txt) => `<span class="badge badge-neutral">${esc(txt)}</span>`)
      .join("");
  }

  function populateProfileForm(p) {
    $("pf-agent-name").value = (p.agent || {}).name || "";
    $("pf-agent-tone").value = (p.agent || {}).tone || "";
    $("pf-user-tz").value = (p.user || {}).timezone || "UTC";
    const st = p.strategy || {};
    $("pf-risk").value = st.risk_tolerance || "";
    $("pf-horizon").value = st.time_horizon || "";
    $("pf-suggestions").checked = Boolean(st.allow_agent_suggestions);
    $("pf-styles").value = (st.styles || []).join("\n");
    $("pf-notes").value = st.notes || "";

    const tr = p.tracking || {};
    $("tickers-editor").innerHTML = "";
    (tr.tickers || []).forEach((t) => addTickerRow(typeof t === "string" ? { symbol: t } : t));
    $("pf-crypto").value = (tr.crypto_ids || []).join(", ");
    const metals = new Set(tr.spot_metals || []);
    document.querySelectorAll("#pf-metals-group input").forEach((cb) => {
      cb.checked = metals.has(cb.value);
    });
    $("pf-topics").value = (tr.topics || []).join("\n");
    $("feeds-editor").innerHTML = "";
    (tr.news_feeds || []).forEach((f) => addFeedRow(typeof f === "string" ? { url: f } : f));

    const br = p.briefing || {};
    $("pf-format-prefs").value = (br.format_preferences || []).join("\n");
    $("pf-sections").value = (br.include_sections || []).join("\n");
    $("pf-feedback").value = (p.feedback_rules || []).join("\n");
    updateQuotaBadges();
  }

  function collectProfilePatch() {
    const tickers = Array.from(document.querySelectorAll("#tickers-editor .dyn-row"))
      .map((row) => ({
        symbol: row.querySelector(".tk-sym").value.trim(),
        label: row.querySelector(".tk-lbl").value.trim(),
        category: row.querySelector(".tk-cat").value.trim(),
      }))
      .filter((t) => t.symbol);
    const news_feeds = Array.from(document.querySelectorAll("#feeds-editor .dyn-row"))
      .map((row) => ({
        name: row.querySelector(".fd-name").value.trim(),
        url: row.querySelector(".fd-url").value.trim(),
      }))
      .filter((f) => f.url);
    const spot_metals = Array.from(document.querySelectorAll("#pf-metals-group input:checked")).map((cb) => cb.value);
    return {
      replace_lists: true,
      updates: {
        agent: {
          name: $("pf-agent-name").value.trim(),
          tone: $("pf-agent-tone").value.trim(),
        },
        user: { timezone: $("pf-user-tz").value.trim() || "UTC" },
        strategy: {
          styles: linesToList($("pf-styles").value),
          risk_tolerance: $("pf-risk").value.trim(),
          time_horizon: $("pf-horizon").value.trim(),
          allow_agent_suggestions: $("pf-suggestions").checked,
          notes: $("pf-notes").value.trim(),
        },
        tracking: {
          tickers,
          crypto_ids: csvToList($("pf-crypto").value),
          spot_metals,
          topics: linesToList($("pf-topics").value),
          news_feeds,
        },
        briefing: {
          format_preferences: linesToList($("pf-format-prefs").value),
          include_sections: linesToList($("pf-sections").value),
        },
        feedback_rules: linesToList($("pf-feedback").value),
      },
    };
  }

  async function loadSchedules() {
    if (!state.activeUserId) {
      $("schedules-table-body").innerHTML = `<tr><td colspan="8" class="hint">Select a user first.</td></tr>`;
      return;
    }
    const data = await api(`/api/users/${encodeURIComponent(state.activeUserId)}/schedules`);
    state.schedules = data.schedules || [];
    $("schedules-table-body").innerHTML = state.schedules.length
      ? state.schedules
          .map((s) => {
            const timing =
              s.kind === "interval"
                ? `every ${s.every_minutes}m`
                : s.kind === "daily"
                ? `daily ${(s.times || []).join(",")}`
                : `once ${s.run_at || ""}`;
            const fails = s.failure_count ? `${s.failure_count} (${s.backoff_until || ""})` : "0";
            return `<tr>
              <td><code>${esc(s.id)}</code></td>
              <td>${esc(s.label)}</td>
              <td>${statusBadge(s.status)}</td>
              <td>${esc(timing)}<div class="hint">${esc((s.days || ["all"]).join(","))} ${esc(s.timezone || "")}</div></td>
              <td>${esc(s.next_run_at || "-")}</td>
              <td>${s.alert_only ? '<span class="badge badge-warn">alert</span>' : "-"}</td>
              <td>${esc(fails)}${s.last_error ? `<div class="hint">${esc(s.last_error.slice(0, 60))}</div>` : ""}</td>
              <td class="btn-row">
                <button class="btn btn-sm" data-edit-sched="${esc(s.id)}">Edit</button>
                <button class="btn btn-sm" data-toggle-sched="${esc(s.id)}" data-enabled="${s.enabled ? "1" : "0"}">${s.enabled ? "Pause" : "Enable"}</button>
                <button class="btn btn-sm" data-run-sched="${esc(s.id)}">Run</button>
                ${s.failure_count ? `<button class="btn btn-sm" data-reset-backoff="${esc(s.id)}">Reset</button>` : ""}
                <button class="btn btn-danger btn-sm" data-del-sched="${esc(s.id)}">Del</button>
              </td>
            </tr>`;
          })
          .join("")
      : `<tr><td colspan="8" class="hint">No schedules configured for ${esc(state.activeUserId)}.</td></tr>`;
  }

  function updateScheduleKindFields() {
    const kind = $("sf-kind").value;
    $("sf-wrap-minutes").classList.toggle("hidden", kind !== "interval");
    $("sf-wrap-times").classList.toggle("hidden", kind !== "daily");
    $("sf-wrap-run-at").classList.toggle("hidden", kind !== "once");
  }

  function clearScheduleForm() {
    $("schedule-form").reset();
    $("sf-kind").value = "interval";
    $("sf-days").value = "all";
    $("sf-enabled").checked = true;
    updateScheduleKindFields();
  }

  function nonEmptyJson(obj) {
    return obj && typeof obj === "object" && Object.keys(obj).length > 0 ? JSON.stringify(obj) : "";
  }

  function fillScheduleForm(s) {
    $("sf-id").value = s.id || "";
    $("sf-label").value = s.label || "";
    $("sf-kind").value = s.kind || "interval";
    $("sf-tz").value = s.timezone || "";
    $("sf-every-minutes").value = s.every_minutes || "";
    $("sf-times").value = (s.times || []).join(", ");
    $("sf-run-at").value = s.run_at || "";
    $("sf-days").value = (s.days || ["all"]).join(", ");
    $("sf-win-start").value = s.window_start || "";
    $("sf-win-end").value = s.window_end || "";
    const sc = s.scope || {};
    $("sf-tickers").value = (sc.tickers || []).join(", ");
    $("sf-crypto").value = (sc.crypto_ids || []).join(", ");
    $("sf-metals").value = (sc.spot_metals || []).join(", ");
    $("sf-topics").value = (sc.topics || []).join(", ");
    $("sf-instructions").value = sc.instructions || "";
    $("sf-enabled").checked = Boolean(s.enabled);
    $("sf-start-now").checked = false;
    $("sf-alert-only").checked = Boolean(s.alert_only);
    const th = s.alert_thresholds || {};
    $("sf-pct-change").value = th.pct_change_1d ?? "";
    $("sf-price-above").value = nonEmptyJson(th.price_above);
    $("sf-price-below").value = nonEmptyJson(th.price_below);
    $("sf-catalyst").value = th.catalyst_threshold ?? "";
    updateScheduleKindFields();
  }

  function parseJsonObjectField(raw, label) {
    let parsed;
    try {
      parsed = JSON.parse(raw);
    } catch (_err) {
      throw new Error(`${label} must be valid JSON (e.g. {"XAU": 2900}).`);
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error(`${label} must be a JSON object mapping symbols to numeric prices.`);
    }
    return parsed;
  }

  function buildSchedulePayload() {
    const kind = $("sf-kind").value;
    const payload = {
      schedule_id: $("sf-id").value.trim(),
      label: $("sf-label").value.trim(),
      kind,
      days: csvToList($("sf-days").value),
      enabled: $("sf-enabled").checked,
      start_immediately: $("sf-start-now").checked,
      alert_only: $("sf-alert-only").checked,
      instructions: $("sf-instructions").value.trim(),
    };
    const tz = $("sf-tz").value.trim();
    if (tz) payload.timezone = tz;
    const ws = $("sf-win-start").value.trim();
    const we = $("sf-win-end").value.trim();
    if (ws || we) {
      payload.window_start = ws || null;
      payload.window_end = we || null;
    }
    if (kind === "interval") {
      const mins = Number.parseInt($("sf-every-minutes").value, 10);
      if (!Number.isFinite(mins)) {
        throw new Error("Interval schedules require a valid integer in Every Minutes.");
      }
      payload.every_minutes = mins;
    } else if (kind === "daily") {
      payload.times = csvToList($("sf-times").value);
    } else if (kind === "once") {
      payload.run_at = $("sf-run-at").value.trim();
    }
    const tickers = csvToList($("sf-tickers").value);
    const crypto_ids = csvToList($("sf-crypto").value);
    const spot_metals = csvToList($("sf-metals").value);
    const topics = csvToList($("sf-topics").value);
    if (tickers.length) payload.tickers = tickers;
    if (crypto_ids.length) payload.crypto_ids = crypto_ids;
    if (spot_metals.length) payload.spot_metals = spot_metals;
    if (topics.length) payload.topics = topics;

    const th = {};
    if ($("sf-pct-change").value !== "") th.pct_change_1d = parseFloat($("sf-pct-change").value);
    if ($("sf-price-above").value.trim()) th.price_above = parseJsonObjectField($("sf-price-above").value.trim(), "Price Above");
    if ($("sf-price-below").value.trim()) th.price_below = parseJsonObjectField($("sf-price-below").value.trim(), "Price Below");
    if ($("sf-catalyst").value !== "") th.catalyst_threshold = parseFloat($("sf-catalyst").value);
    if (Object.keys(th).length) payload.alert_thresholds = th;
    return payload;
  }

  async function loadPreview() {
    if (!state.activeUserId) return;
    const data = await api(`/api/users/${encodeURIComponent(state.activeUserId)}/preview`);
    state.lastPreviewHtml = data.html || "";
    $("preview-meta-text").textContent = data.exists
      ? `Updated ${data.updated_at} (${data.bytes} bytes)`
      : `No saved preview for ${state.activeUserId}`;
    $("preview-frame").srcdoc = data.exists ? data.html : "<p style='font-family:sans-serif;padding:16px;color:#666'>No briefing preview available yet.</p>";
    $("preview-raw").textContent = data.html || "";
  }

  async function loadJobs() {
    const data = await api("/api/runs/jobs");
    renderJobsTables(data.jobs || []);
  }

  async function loadSecurity() {
    const [diag, webhooks, emails] = await Promise.all([
      ensureDiagnostics(),
      api("/api/webhooks?limit=100"),
      api(`/api/emails?limit=100${$("email-filter-status").value ? `&status=${encodeURIComponent($("email-filter-status").value)}` : ""}`),
    ]);
    renderDiagnostics(diag);
    renderWebhooks(webhooks.events || []);
    renderEmails(emails.emails || []);
    if (state.activeUserId) {
      const rl = await api(`/api/users/${encodeURIComponent(state.activeUserId)}/rate-limits`);
      renderRateLimits(rl);
    }
  }

  function renderRateLimits(rl) {
    $("rate-limits-list").innerHTML = (rl.buckets || [])
      .map((b) => {
        const pct = Math.min(100, Math.round((b.used / Math.max(1, b.limit)) * 100));
        const cls = pct >= 100 ? "full" : pct >= 70 ? "warn" : "";
        return `<div class="rl-row">
          <div class="rl-top">
            <span><strong>${esc(b.bucket)}</strong> (${esc(b.window)})</span>
            <span class="btn-row"><code>${b.used}/${b.limit}</code> <button class="btn btn-ghost btn-sm" data-clear-rl="${esc(b.bucket)}">Clear</button></span>
          </div>
          <div class="rl-bar"><div class="rl-fill ${cls}" style="width:${pct}%"></div></div>
        </div>`;
      })
      .join("");
  }

  function renderDiagnostics(d) {
    const providerChips = Object.entries(d.providers || {})
      .map(([k, v]) => `<span class="badge ${v ? "badge-ok" : "badge-neutral"}">${esc(k)}: ${v ? "set" : "unset"}</span>`)
      .join("");
    const tiers = d.models && d.models.tiers ? d.models.tiers : {};
    const allow = (d.models && d.models.allowed_models) || [];
    const warning = d.guard && d.guard.warning ? `<div class="hint mt-sm">${esc(d.guard.warning)}</div>` : "";
    $("diagnostics-view").innerHTML = `
      <div class="diag-section"><h3>Providers &amp; Keys (Configured Only)</h3><div class="diag-chips">${providerChips}</div></div>
      <div class="diag-section"><h3>Guard &amp; Safety</h3><div class="diag-chips">
        <span class="badge badge-neutral">mode: ${esc(d.guard.mode)}</span>
        <span class="badge badge-neutral">model: ${esc(d.guard.model)}</span>
        <span class="badge ${d.guard.configured ? "badge-ok" : "badge-warn"}">jev: ${d.guard.configured ? "configured" : "inactive"}</span>
      </div>${warning}</div>
      <div class="diag-section"><h3>Model Tiers</h3><div class="mono-box">fast: ${esc(tiers.fast)}\nstandard: ${esc(tiers.standard)}\ndeep: ${esc(tiers.deep)}\nallowlist: ${esc(allow.join(", ") || "(unrestricted)")}</div></div>
      <div class="diag-section"><h3>Runtime Constants</h3><div class="diag-chips">
        <span class="badge badge-neutral">lead_time: ${esc(d.runtime.schedule_lead_time_seconds)}s</span>
        <span class="badge badge-neutral">min_interval: ${esc(d.runtime.min_interval_minutes)}m</span>
        <span class="badge ${d.runtime.dry_run_locked ? "badge-warn" : "badge-neutral"}">dry_run_locked: ${d.runtime.dry_run_locked ? "yes" : "no"}</span>
      </div></div>
    `;
  }

  function renderEmails(items) {
    $("emails-table-body").innerHTML = items.length
      ? items
          .map(
            (e) => `<tr>
              <td><code>${esc(e.email_id)}</code></td>
              <td>${esc(e.user_id)}</td>
              <td>${statusBadge(e.status)}</td>
              <td>${esc(e.processed_at)}</td>
              <td class="btn-row">
                <button class="btn btn-sm" data-mark-email="${esc(e.email_id)}" data-uid="${esc(e.user_id)}" data-status="${e.status === "quarantined" ? "processed" : "quarantined"}">${
              e.status === "quarantined" ? "Mark Processed" : "Quarantine"
            }</button>
                <button class="btn btn-danger btn-sm" data-del-email="${esc(e.email_id)}" data-uid="${esc(e.user_id)}">Delete</button>
              </td>
            </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="hint">No processed or quarantined emails recorded.</td></tr>`;
  }

  function renderWebhooks(events) {
    $("webhooks-table-body").innerHTML = events.length
      ? events.map((w) => `<tr><td><code>${esc(w.svix_id)}</code></td><td>${esc(w.event_type)}</td><td>${esc(w.received_at)}</td></tr>`).join("")
      : `<tr><td colspan="3" class="hint">No webhook events recorded.</td></tr>`;
  }

  async function loadTabData(tab) {
    try {
      if (tab === "overview") await loadOverview();
      else if (tab === "users") await loadUsers();
      else if (tab === "profile") await loadActiveUserDetails();
      else if (tab === "schedules") await loadSchedules();
      else if (tab === "console") {
        await Promise.all([loadJobs(), loadPreview()]);
      } else if (tab === "security") await loadSecurity();
    } catch (err) {
      notify(err.message, true);
    }
  }

  function clearUserForm() {
    $("user-form").reset();
    $("uf-timezone").value = "UTC";
    $("uf-clear-reply-to").checked = false;
  }

  function bindEvents() {
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => setTab(btn.dataset.tab));
    });

    $("btn-refresh-all").addEventListener("click", async () => {
      await ensureDiagnostics();
      await loadUsers();
      await loadOverview();
      await loadTabData(state.tab);
      notify("Refreshed.");
    });

    $("active-user-select").addEventListener("change", async (e) => {
      state.activeUserId = e.target.value;
      await loadActiveUserDetails();
      await loadTabData(state.tab);
    });

    $("btn-daemon-start").addEventListener("click", async () => {
      try {
        const res = await api("/api/daemon/start", {
          method: "POST",
          body: JSON.stringify({
            schedule_seconds: parseInt($("daemon-schedule-sec").value, 10) || 2,
            poll_seconds: parseInt($("daemon-poll-sec").value, 10) || 0,
            workers: parseInt($("daemon-workers").value, 10) || 8,
            dry_run: state.dryRunLocked ? true : $("daemon-dry-run").checked,
          }),
        });
        renderDaemonStatus(res.daemon);
        notify("Daemon started.");
        loadOverview();
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("btn-daemon-stop").addEventListener("click", async () => {
      try {
        const res = await api("/api/daemon/stop", { method: "POST" });
        renderDaemonStatus(res.daemon);
        notify("Daemon stopped.");
        loadOverview();
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("daemon-dry-run").addEventListener("change", async (e) => {
      try {
        const res = await api("/api/daemon/config", {
          method: "POST",
          body: JSON.stringify({ dry_run: e.target.checked }),
        });
        renderDaemonStatus(res.daemon);
        notify(`Global dry-run ${e.target.checked ? "ON" : "OFF"}.`);
      } catch (err) {
        e.target.checked = true;
        notify(err.message, true);
      }
    });

    $("btn-uf-clear").addEventListener("click", clearUserForm);

    $("user-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const payload = {
          user_id: $("uf-user-id").value.trim(),
          email: $("uf-email").value.trim(),
          reply_to: $("uf-reply-to").value.trim(),
          timezone: $("uf-timezone").value.trim() || "UTC",
          clear_reply_to: $("uf-clear-reply-to").checked,
        };
        const res = await api("/api/users", { method: "POST", body: JSON.stringify(payload) });
        state.activeUserId = res.user.user_id;
        clearUserForm();
        await loadUsers();
        notify(`Saved user '${res.user.user_id}'.`);
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("users-table-body").addEventListener("click", async (e) => {
      const selUid = e.target.dataset.selectUser;
      const editUid = e.target.dataset.editUser;
      const delUid = e.target.dataset.delUser;
      if (selUid) {
        state.activeUserId = selUid;
        $("active-user-select").value = selUid;
        await loadActiveUserDetails();
        notify(`Selected '${selUid}'.`);
      } else if (editUid) {
        const user = state.users.find((u) => u.user_id === editUid);
        if (user) {
          $("uf-user-id").value = user.user_id || "";
          $("uf-email").value = user.email || "";
          $("uf-reply-to").value = user.reply_to || "";
          $("uf-timezone").value = user.timezone || "UTC";
          $("uf-clear-reply-to").checked = false;
          $("uf-email").focus();
        }
      } else if (delUid && confirm(`Delete user '${delUid}' and all their schedules and email records?`)) {
        try {
          await api(`/api/users/${encodeURIComponent(delUid)}`, { method: "DELETE" });
          await loadUsers();
          notify(`Deleted user '${delUid}'.`);
        } catch (err) {
          notify(err.message, true);
        }
      }
    });

    const updateOb = async (body, label) => {
      if (!state.activeUserId) return;
      try {
        await api(`/api/users/${encodeURIComponent(state.activeUserId)}/onboarding`, {
          method: "POST",
          body: JSON.stringify(body),
        });
        await loadUsers();
        notify(label);
      } catch (err) {
        notify(err.message, true);
      }
    };
    $("btn-ob-complete").addEventListener("click", () => updateOb({ completed: true }, "Onboarding marked completed."));
    $("btn-ob-incomplete").addEventListener("click", () => updateOb({ completed: false }, "Onboarding marked incomplete."));
    $("btn-ob-reset-intro").addEventListener("click", () => updateOb({ reset_intro: true }, "Intro timestamp cleared."));

    $("btn-reset-thread").addEventListener("click", async () => {
      if (!state.activeUserId || !confirm(`Reset email thread for '${state.activeUserId}'?`)) return;
      try {
        await api(`/api/users/${encodeURIComponent(state.activeUserId)}/thread/reset`, { method: "POST" });
        await loadActiveUserDetails();
        notify("Thread reset.");
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("btn-add-ticker").addEventListener("click", () => addTickerRow());
    $("btn-add-feed").addEventListener("click", () => addFeedRow());
    ["pf-crypto", "pf-topics"].forEach((id) => $(id).addEventListener("input", updateQuotaBadges));
    $("pf-metals-group").addEventListener("change", updateQuotaBadges);

    $("profile-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.activeUserId) return notify("Select a user first.", true);
      try {
        const res = await api(`/api/users/${encodeURIComponent(state.activeUserId)}/profile`, {
          method: "PUT",
          body: JSON.stringify(collectProfilePatch()),
        });
        state.activeProfile = res.profile;
        populateProfileForm(res.profile);
        notify("Profile saved.");
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("sf-kind").addEventListener("change", updateScheduleKindFields);
    $("btn-sched-clear").addEventListener("click", clearScheduleForm);
    $("btn-sched-new").addEventListener("click", () => {
      clearScheduleForm();
      $("sf-id").focus();
    });

    $("schedule-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.activeUserId) return notify("Select a user first.", true);
      try {
        const payload = buildSchedulePayload();
        await api(`/api/users/${encodeURIComponent(state.activeUserId)}/schedules`, {
          method: "POST",
          body: JSON.stringify(payload),
        });
        await loadSchedules();
        notify(`Saved schedule '${payload.schedule_id}'.`);
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("btn-sched-pause-all").addEventListener("click", async () => {
      if (!state.activeUserId) return;
      try {
        await api(`/api/users/${encodeURIComponent(state.activeUserId)}/schedules/pause-all`, { method: "POST" });
        await loadSchedules();
        notify("Paused all schedules.");
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("btn-sched-resume-all").addEventListener("click", async () => {
      if (!state.activeUserId) return;
      try {
        await api(`/api/users/${encodeURIComponent(state.activeUserId)}/schedules/resume-all`, { method: "POST" });
        await loadSchedules();
        notify("Resumed schedules.");
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("schedules-table-body").addEventListener("click", async (e) => {
      const uid = state.activeUserId;
      if (!uid) return;
      const editId = e.target.dataset.editSched;
      const toggleId = e.target.dataset.toggleSched;
      const delId = e.target.dataset.delSched;
      const resetId = e.target.dataset.resetBackoff;
      const runId = e.target.dataset.runSched;
      try {
        if (editId) {
          const found = state.schedules.find((s) => s.id === editId);
          if (found) fillScheduleForm(found);
        } else if (toggleId) {
          const nextEnabled = e.target.dataset.enabled !== "1";
          await api(`/api/users/${encodeURIComponent(uid)}/schedules/${encodeURIComponent(toggleId)}/toggle`, {
            method: "POST",
            body: JSON.stringify({ enabled: nextEnabled }),
          });
          await loadSchedules();
          notify(`${nextEnabled ? "Enabled" : "Paused"} '${toggleId}'.`);
        } else if (resetId) {
          await api(`/api/users/${encodeURIComponent(uid)}/schedules/${encodeURIComponent(resetId)}/reset-backoff`, {
            method: "POST",
          });
          await loadSchedules();
          notify(`Backoff cleared for '${resetId}'.`);
        } else if (runId) {
          const dry = state.dryRunLocked ? true : $("daemon-dry-run").checked;
          await api("/api/runs/tick", {
            method: "POST",
            body: JSON.stringify({ user_id: uid, run_schedule_id: runId, dry_run: dry }),
          });
          notify(`Triggered '${runId}' (dry_run=${dry}).`);
          setTimeout(loadJobs, 600);
        } else if (delId && confirm(`Delete schedule '${delId}'?`)) {
          await api(`/api/users/${encodeURIComponent(uid)}/schedules/${encodeURIComponent(delId)}`, { method: "DELETE" });
          await loadSchedules();
          notify(`Deleted '${delId}'.`);
        }
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("btn-run-tick").addEventListener("click", async () => {
      try {
        const scope = $("rc-tick-scope").value;
        const user_id = scope === "all" ? null : state.activeUserId;
        if (scope !== "all" && !user_id) return notify("Select a user first.", true);
        await api("/api/runs/tick", {
          method: "POST",
          body: JSON.stringify({
            user_id,
            run_schedule_id: $("rc-tick-schedule").value.trim() || null,
            dry_run: state.dryRunLocked ? true : $("rc-tick-dry").checked,
          }),
        });
        notify("Tick job started.");
        setTimeout(() => {
          loadJobs();
          loadPreview();
        }, 700);
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("btn-run-prompt").addEventListener("click", async () => {
      if (!state.activeUserId) return notify("Select a user first.", true);
      const prompt = $("rc-prompt-text").value.trim();
      if (!prompt) return notify("Enter a prompt.", true);
      try {
        await api("/api/runs/prompt", {
          method: "POST",
          body: JSON.stringify({
            user_id: state.activeUserId,
            prompt,
            dry_run: state.dryRunLocked ? true : $("rc-prompt-dry").checked,
          }),
        });
        notify("Prompt job started.");
        setTimeout(() => {
          loadJobs();
          loadPreview();
        }, 700);
      } catch (err) {
        notify(err.message, true);
      }
    });

    document.querySelectorAll(".cmd-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!state.activeUserId) return notify("Select a user first.", true);
        try {
          const res = await api(`/api/users/${encodeURIComponent(state.activeUserId)}/command`, {
            method: "POST",
            body: JSON.stringify({
              command: btn.dataset.cmd,
              dry_run: state.dryRunLocked ? true : $("rc-cmd-dry").checked,
            }),
          });
          notify(`Command ${res.command} executed (dry_run=${res.dry_run}).`);
          loadPreview();
          loadSchedules();
        } catch (err) {
          notify(err.message, true);
        }
      });
    });

    $("btn-refresh-jobs").addEventListener("click", loadJobs);
    $("btn-refresh-preview").addEventListener("click", loadPreview);
    $("btn-toggle-raw-html").addEventListener("click", () => {
      state.rawHtmlMode = !state.rawHtmlMode;
      $("preview-frame").classList.toggle("hidden", state.rawHtmlMode);
      $("preview-raw").classList.toggle("hidden", !state.rawHtmlMode);
      $("btn-toggle-raw-html").textContent = state.rawHtmlMode ? "Rendered" : "Raw HTML";
    });

    $("email-filter-status").addEventListener("change", loadSecurity);
    $("btn-refresh-emails").addEventListener("click", loadSecurity);
    $("btn-refresh-webhooks").addEventListener("click", loadSecurity);

    $("emails-table-body").addEventListener("click", async (e) => {
      const uid = e.target.dataset.uid;
      const markId = e.target.dataset.markEmail;
      const delId = e.target.dataset.delEmail;
      try {
        if (markId) {
          await api("/api/emails/status", {
            method: "POST",
            body: JSON.stringify({ user_id: uid, email_id: markId, status: e.target.dataset.status }),
          });
          await loadSecurity();
          notify(`Updated email '${markId}'.`);
        } else if (delId) {
          await api(`/api/emails/${encodeURIComponent(uid)}/${encodeURIComponent(delId)}`, { method: "DELETE" });
          await loadSecurity();
          notify(`Removed email '${delId}'.`);
        }
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("rate-limits-list").addEventListener("click", async (e) => {
      const bucket = e.target.dataset.clearRl;
      if (!bucket || !state.activeUserId) return;
      try {
        await api(`/api/users/${encodeURIComponent(state.activeUserId)}/rate-limits/clear`, {
          method: "POST",
          body: JSON.stringify({ bucket }),
        });
        await loadSecurity();
        notify(`Cleared '${bucket}' rate-limit events.`);
      } catch (err) {
        notify(err.message, true);
      }
    });

    $("btn-clear-all-rl").addEventListener("click", async () => {
      if (!state.activeUserId) return;
      try {
        await api(`/api/users/${encodeURIComponent(state.activeUserId)}/rate-limits/clear`, {
          method: "POST",
          body: JSON.stringify({}),
        });
        await loadSecurity();
        notify("Cleared all rate-limit events.");
      } catch (err) {
        notify(err.message, true);
      }
    });
  }

  async function init() {
    bindEvents();
    clearScheduleForm();
    await ensureDiagnostics();
    await loadUsers();
    await loadOverview();
    state.pollTimer = setInterval(() => {
      if (state.tab === "overview") loadOverview().catch(() => {});
      if (state.tab === "console") loadJobs().catch(() => {});
    }, 5000);
  }

  init();
})();
