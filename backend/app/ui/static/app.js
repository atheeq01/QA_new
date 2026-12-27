(function () {
  "use strict";

  const SESSION_ID = "default";
  let state = null;
  let selectedCaseId = null;

  function esc(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function showBanner(msg) {
    const el = document.getElementById("banner");
    if (!msg) {
      el.style.display = "none";
      return;
    }
    el.textContent = msg;
    el.style.display = "block";
  }

  async function api(url, method = "GET", body = null) {
    const opts = { method, headers: {} };
    if (body !== null) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(url, opts);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      throw new Error(data.detail || `Request failed (${resp.status})`);
    }
    return data;
  }

  function switchView(viewName) {
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.classList.toggle("on", btn.dataset.view === viewName);
    });
    document.querySelectorAll(".view").forEach((sec) => {
      sec.classList.toggle("active", sec.id === `view-${viewName}`);
    });
  }

  function initTheme() {
    const saved = localStorage.getItem("erp-qa-theme");
    const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    const theme = saved || (prefersDark ? "dark" : "light");
    document.documentElement.dataset.theme = theme;
    const toggle = document.getElementById("dark-toggle");
    toggle.checked = theme === "dark";
    toggle.addEventListener("change", () => {
      const next = toggle.checked ? "dark" : "light";
      document.documentElement.dataset.theme = next;
      localStorage.setItem("erp-qa-theme", next);
    });
  }

  function renderControlsTable(controls) {
    if (!controls || !controls.length) return "";
    const rows = controls
      .map((c) => {
        const right = c.type === "Button" ? `${esc(c.type)}, ${c.enabled ? "enabled" : "disabled"}` : esc(c.type);
        return `<div class="row"><span>${esc(c.name)}</span><strong class="mute">${right}</strong></div>`;
      })
      .join("");
    return `<div class="card">${rows}</div>`;
  }

  function renderChat() {
    const thread = document.getElementById("chat-thread");
    const actions = document.getElementById("chat-actions");
    const msgs = (state && state.messages) || [];

    if (!msgs.length) {
      thread.innerHTML = `<div class="mute">Paste a user story and type <strong>check screen</strong>, or start from <strong>New run</strong>.</div>`;
    } else {
      thread.innerHTML = msgs
        .map((m) => {
          if (m.role === "user") {
            return `<div class="me">${esc(m.text)}</div>`;
          }
          let textHtml = esc(m.text);
          if (textHtml.startsWith("I have one doubt.")) {
            textHtml = `<strong>I have one doubt.</strong>${textHtml.slice("I have one doubt.".length)}`;
          }
          return `<div>${textHtml}</div>${renderControlsTable(m.controls)}`;
        })
        .join("");
    }

    const activeCount = (state && state.active_case_count) || 0;
    actions.innerHTML = "";
    if (activeCount > 0) {
      const reviewBtn = document.createElement("button");
      reviewBtn.type = "button";
      reviewBtn.className = "go";
      reviewBtn.textContent = `Review ${activeCount} cases`;
      reviewBtn.onclick = () => switchView("review");
      actions.appendChild(reviewBtn);
    }
    const checkBtn = document.createElement("button");
    checkBtn.type = "button";
    checkBtn.textContent = "Check screen again";
    checkBtn.onclick = async () => {
      try {
        showBanner("");
        state = await api("/api/chat", "POST", { session_id: SESSION_ID, text: "check screen" });
        renderAll();
      } catch (err) {
        showBanner(err.message);
      }
    };
    actions.appendChild(checkBtn);
  }

  function renderReview() {
    const cases = (state && state.cases) || [];
    const activeCount = (state && state.active_case_count) || 0;
    document.getElementById("review-heading").textContent =
      activeCount > 0 ? `Review ${activeCount} test cases` : "Review test cases";

    const listEl = document.getElementById("review-list");
    const detailEl = document.getElementById("review-detail");
    const actionsEl = document.getElementById("review-actions");

    if (!cases.length) {
      listEl.innerHTML = `<div class="row"><span class="mute">No drafted cases yet. Use Chat or New run.</span></div>`;
      detailEl.style.display = "none";
      actionsEl.innerHTML = "";
      return;
    }

    detailEl.style.display = "block";
    if (!selectedCaseId || !cases.some((c) => c.id === selectedCaseId)) {
      selectedCaseId = cases[0].id;
    }

    listEl.innerHTML = cases
      .map((c) => {
        const cls = c.status === "Rejected" ? "mute" : "ok";
        const sel = c.id === selectedCaseId ? "selected" : "";
        return `<div class="row clickable ${sel}" data-id="${esc(c.id)}"><span>${esc(c.title)}</span><strong class="${cls}">${esc(c.status)}</strong></div>`;
      })
      .join("");

    listEl.querySelectorAll(".row.clickable").forEach((row) => {
      row.addEventListener("click", () => {
        selectedCaseId = row.dataset.id;
        renderReview();
      });
    });

    const current = cases.find((c) => c.id === selectedCaseId) || cases[0];
    const stepsHtml = (current.steps || [])
      .map((s) => `<li>${esc(s.action)} ${esc(s.target)}${s.value ? `: ${esc(s.value)}` : ""}</li>`)
      .join("");
    detailEl.innerHTML = `<strong>${esc(current.title)}</strong><ol>${stepsHtml}</ol><div class="mute">Expected: ${esc(current.expected)}</div>`;

    actionsEl.innerHTML = "";
    const approveBtn = document.createElement("button");
    const live = state.build_mode === "live";
    const confirmation = document.createElement("input");
    approveBtn.type = "button";
    approveBtn.className = state.is_approved ? "" : "go";
    approveBtn.textContent = state.is_approved ? `Approved (${activeCount})` : `Approve ${activeCount} cases`;
    approveBtn.disabled = state.is_approved || activeCount === 0 || live;
    if (live && !state.is_approved && activeCount > 0) {
      const label = document.createElement("label");
      label.className = "card run-confirmation";
      confirmation.type = "checkbox";
      confirmation.addEventListener("change", () => {
        approveBtn.disabled = !confirmation.checked;
      });
      const text = document.createElement("span");
      text.textContent = `I confirm that ${state.target_url} uses the ${state.test_db} test database.`;
      label.append(confirmation, text);
      actionsEl.appendChild(label);
    }
    approveBtn.onclick = async () => {
      try {
        showBanner("");
        state = await api("/api/cases/approve", "POST", {
          session_id: SESSION_ID,
          digest: state.current_digest,
          confirm_test_database: live && confirmation.checked,
        });
        renderAll();
      } catch (err) {
        showBanner(err.message);
      }
    };
    actionsEl.appendChild(approveBtn);

    const editBtn = document.createElement("button");
    editBtn.type = "button";
    editBtn.textContent = "Edit case";
    editBtn.onclick = () => {
      document.getElementById("edit-title").value = current.title;
      document.getElementById("edit-expected").value = current.expected;
      document.getElementById("review-edit-box").style.display = "flex";
    };
    actionsEl.appendChild(editBtn);

    const rejectBtn = document.createElement("button");
    rejectBtn.type = "button";
    rejectBtn.textContent = "Reject case";
    rejectBtn.onclick = async () => {
      try {
        showBanner("");
        state = await api(`/api/cases/${encodeURIComponent(current.id)}/reject`, "POST", {
          session_id: SESSION_ID,
        });
        renderAll();
      } catch (err) {
        showBanner(err.message);
      }
    };
    actionsEl.appendChild(rejectBtn);

    if (state.is_approved) {
      const runBtn = document.createElement("button");
      runBtn.type = "button";
      runBtn.className = "go";
      runBtn.textContent = "Run approved cases";
      runBtn.onclick = async () => {
        try {
          showBanner("");
          state = await api("/api/runs/execute", "POST", {
            session_id: SESSION_ID,
          });
          renderAll();
          switchView("results");
        } catch (err) {
          showBanner(err.message);
        }
      };
      actionsEl.appendChild(runBtn);
    }
  }

  function renderResults() {
    const results = (state && state.results) || [];
    const subtitle = document.getElementById("results-subtitle");
    const summary = document.getElementById("results-summary");
    const cards = document.getElementById("results-cards");
    const footer = document.getElementById("results-footer");

    if (!results.length) {
      subtitle.textContent = "No run results yet. Approve and run cases from Review cases.";
      summary.style.display = "none";
      cards.innerHTML = "";
      footer.innerHTML = "";
      return;
    }

    summary.style.display = "block";
    subtitle.textContent = `Test database: ${state.test_db || "ERP_Test"} · Build: ${state.build_mode || "live"}`;
    summary.innerHTML = results
      .map((r) => {
        const cls = r.status === "PASS" ? "ok" : r.status === "FAIL" ? "bad" : "mute";
        return `<div class="row"><span>${esc(r.title)}</span><strong class="${cls}">${esc(r.status_label)}</strong></div>`;
      })
      .join("");

    const displayedRunId = (state && state.latest_run_id) || "";
    cards.innerHTML = results
      .filter((r) => r.status !== "PASS")
      .map((r) => {
        const apiHtml =
          r.api_calls && r.api_calls.length
            ? `<b>API call</b><pre>${r.api_calls
                .map((c) => `${esc(c.method)} ${esc(c.url)}\n<span class="bad">${esc(c.response || c.status)}</span>`)
                .join("\n")}</pre>`
            : `<p class="mute">No API call evidence recorded.</p>`;

        const logHtml =
          r.logs && r.logs.length
            ? `<b>Log</b><pre>${r.logs
                .map((l) => `${esc(l.timestamp)} ${esc(l.level)} ${esc(l.message)}`)
                .join("\n")}</pre>`
            : `<p class="mute">No log evidence recorded.</p>`;

        const shotBase = state.latest_run_id
          ? `/api/reports/${encodeURIComponent(SESSION_ID)}/${encodeURIComponent(state.latest_run_id)}`
          : `/api/reports/${encodeURIComponent(SESSION_ID)}`;
        const shotHtml = r.screenshot
          ? `<div class="shot"><img src="${shotBase}/${encodeURIComponent(
              r.screenshot
            )}" alt="${esc(r.screenshot_caption)}" /><span class="mute">${esc(r.screenshot_caption)}</span></div>`
          : "";

        const triageLabel = r.triage_decision
          ? `<p class="mute">Saved decision: <strong>${esc(r.triage_decision.replaceAll("_", " "))}</strong></p>`
          : "";

        return `
          <div class="card">
            <strong>${esc(r.title)}</strong>
            <p>${esc(r.summary)}</p>
            <p><b>Expected:</b> ${esc(r.expected)}<br><b>Observed:</b> ${esc(r.observed)}</p>
            ${apiHtml}
            ${logHtml}
            ${shotHtml}
            <p class="mute">Possible cause, not yet proven: ${esc(
              r.possible_cause || "inspect logs and screen state."
            )}</p>
            <div class="btns">
              <button type="button" class="go triage-btn" data-case="${esc(r.case_id)}" data-run="${esc(displayedRunId)}" data-decision="app_bug">App bug</button>
              <button type="button" class="triage-btn" data-case="${esc(r.case_id)}" data-run="${esc(displayedRunId)}" data-decision="expected_behaviour">Expected behaviour</button>
              <button type="button" class="triage-btn" data-case="${esc(r.case_id)}" data-run="${esc(displayedRunId)}" data-decision="wrong_test">Wrong test</button>
            </div>
            ${triageLabel}
          </div>
        `;
      })
      .join("");

    cards.querySelectorAll(".triage-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          showBanner("");
          const payload = {
            session_id: SESSION_ID,
            decision: btn.dataset.decision,
          };
          if (btn.dataset.run) {
            payload.run_id = btn.dataset.run;
          }
          state = await api(`/api/results/${encodeURIComponent(btn.dataset.case)}/triage`, "POST", payload);
          renderAll();
        } catch (err) {
          showBanner(err.message);
        }
      });
    });

    footer.innerHTML = state.report_url
      ? `<a class="btn-link" href="${esc(state.report_url)}" target="_blank" rel="noopener">Open HTML report</a>`
      : "";
  }

  function renderAll() {
    renderChat();
    renderReview();
    renderResults();
  }

  function bindEvents() {
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    document.getElementById("chat-send").addEventListener("click", async () => {
      const input = document.getElementById("chat-input");
      const text = input.value.trim();
      if (!text) return;
      try {
        showBanner("");
        state = await api("/api/chat", "POST", { session_id: SESSION_ID, text });
        input.value = "";
        renderAll();
      } catch (err) {
        showBanner(err.message);
      }
    });

    document.getElementById("new-run-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        showBanner("");
        state = await api("/api/runs/draft", "POST", {
          session_id: SESSION_ID,
          app: document.getElementById("run-app").value,
          engine: document.getElementById("run-engine").value,
          ai_provider: document.getElementById("run-provider").value,
          target_url: document.getElementById("run-target").value.trim(),
          requirement_file: document.getElementById("run-req").value,
          compare_changes: document.getElementById("run-diff").value,
          test_db: document.getElementById("run-db").value,
          build_mode: "live",
        });
        renderAll();
        switchView("review");
      } catch (err) {
        showBanner(err.message);
      }
    });

    document.getElementById("edit-cancel").addEventListener("click", () => {
      document.getElementById("review-edit-box").style.display = "none";
    });

    document.getElementById("edit-save").addEventListener("click", async () => {
      if (!selectedCaseId) return;
      try {
        showBanner("");
        state = await api(`/api/cases/${encodeURIComponent(selectedCaseId)}/edit`, "POST", {
          session_id: SESSION_ID,
          patch: {
            title: document.getElementById("edit-title").value.trim(),
            expected: document.getElementById("edit-expected").value.trim(),
          },
        });
        document.getElementById("review-edit-box").style.display = "none";
        renderAll();
      } catch (err) {
        showBanner(err.message);
      }
    });
  }

  async function init() {
    initTheme();
    bindEvents();
    try {
      state = await api(`/api/state?session_id=${encodeURIComponent(SESSION_ID)}`);
      renderAll();
    } catch (err) {
      showBanner(err.message);
    }
  }

  init();
})();
