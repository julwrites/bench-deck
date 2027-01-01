(() => {
  "use strict";

  const TOKEN_KEY = "bench_deck_token";
  const THEME_KEY = "bench_deck_theme";
  const LAYOUT_KEY = "bench_deck_layout";
  const COMPACT_SLOTS = 6;
  const VALID_STYLES = new Set(["voice", "approve", "stop", "canvas", "clear"]);
  const THEME_ORDER = ["flat", "line", "hardware", "pedalboard"];
  const LAYOUT_ORDER = ["auto", "compact", "tablet", "surface"];
  const LAYOUT_LABELS = {
    auto: "Auto",
    compact: "6-Slot",
    tablet: "Tablet",
    surface: "Surface",
  };
  const THEME_LABELS = {
    flat: "Flat",
    line: "Line",
    hardware: "Hardware",
    pedalboard: "Pedalboard",
  };
  const THEME_COLORS = {
    flat: "#14161a",
    line: "#0d1117",
    hardware: "#bfc6cd",
    pedalboard: "#121316",
  };

  const els = {
    connDot: document.getElementById("conn-dot"),
    statusText: document.getElementById("status-text"),
    padGrid: document.getElementById("pad-grid"),
    bankBar: document.getElementById("bank-bar"),
    sessionBar: document.getElementById("session-bar"),
    quickBar: document.getElementById("quick-bar"),
    themeCycleBtn: document.getElementById("theme-cycle-btn"),
    themePicker: document.getElementById("theme-picker"),
    menuBtn: document.getElementById("menu-btn"),
    menuDialog: document.getElementById("menu-dialog"),
    menuList: document.getElementById("menu-list"),
    qrBtn: document.getElementById("qr-btn"),
    qrDialog: document.getElementById("qr-dialog"),
    qrImg: document.getElementById("qr-img"),
    qrUrlInput: document.getElementById("qr-url-input"),
    qrCopyBtn: document.getElementById("qr-copy-btn"),
    qrHint: document.getElementById("qr-hint"),
    reloadBtn: document.getElementById("reload-btn"),
    unpairBtn: document.getElementById("unpair-btn"),
    pairDialog: document.getElementById("pair-dialog"),
    pairForm: document.getElementById("pair-form"),
    pairInput: document.getElementById("pair-token-input"),
    pairError: document.getElementById("pair-error"),
    textForm: document.getElementById("text-form"),
    textInput: document.getElementById("text-input"),
    textSendBtn: document.getElementById("text-send-btn"),
  };

  let eventSource = null;
  let agyConnected = false;
  let activeTheme = "hardware";
  let activeLayout = "auto";
  let currentManifest = null;
  let currentBank = 0;

  function getSavedTheme() {
    try {
      const saved = localStorage.getItem(THEME_KEY) || "";
      return THEME_ORDER.includes(saved) ? saved : "";
    } catch {
      return "";
    }
  }

  function getSavedLayout() {
    try {
      const saved = localStorage.getItem(LAYOUT_KEY) || "";
      return LAYOUT_ORDER.includes(saved) ? saved : "";
    } catch {
      return "";
    }
  }

  function resolveEffectiveLayout(layout) {
    if (layout !== "auto") {
      return layout;
    }
    const w = window.innerWidth;
    const h = window.innerHeight;
    if (w <= 640 || h <= 540) {
      return "compact";
    }
    if (w >= 960 && h <= 820) {
      return "surface";
    }
    return "tablet";
  }

  function applyLayout(layout, persist = true) {
    const next = LAYOUT_ORDER.includes(layout) ? layout : "auto";
    activeLayout = next;
    const effective = resolveEffectiveLayout(next);
    document.documentElement.dataset.layout = effective;
    document.documentElement.dataset.layoutPref = next;
    document.querySelectorAll("[data-layout-choice]").forEach((btn) => {
      const isSelected = btn.dataset.layoutChoice === next;
      btn.classList.toggle("is-active", isSelected);
      btn.setAttribute("aria-pressed", String(isSelected));
    });
    if (persist) {
      try {
        localStorage.setItem(LAYOUT_KEY, next);
      } catch {
        // Ignore storage errors
      }
    }
    if (currentManifest) {
      renderManifest(currentManifest);
    }
  }

  function applyTheme(theme, persist = true) {
    const next = THEME_ORDER.includes(theme) ? theme : "hardware";
    activeTheme = next;
    document.documentElement.dataset.theme = next;
    if (els.themeCycleBtn) {
      els.themeCycleBtn.textContent = THEME_LABELS[next] || next;
    }
    const metaTheme = document.querySelector('meta[name="theme-color"]');
    if (metaTheme && THEME_COLORS[next]) {
      metaTheme.setAttribute("content", THEME_COLORS[next]);
    }
    document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
      const isSelected = btn.dataset.themeChoice === next;
      btn.classList.toggle("is-active", isSelected);
      btn.setAttribute("aria-pressed", String(isSelected));
    });
    if (persist) {
      try {
        localStorage.setItem(THEME_KEY, next);
      } catch {
        // Ignore storage errors
      }
    }
  }

  function setStatus(msg) {
    els.statusText.textContent = String(msg).slice(0, 72);
  }

  function setConnState(state) {
    els.connDot.classList.remove("online", "warn", "offline");
    els.connDot.classList.add(state);
  }

  function getSavedToken() {
    try {
      return localStorage.getItem(TOKEN_KEY) || "";
    } catch {
      return "";
    }
  }

  function saveToken(token) {
    try {
      localStorage.setItem(TOKEN_KEY, token);
    } catch {
      // Ignore storage quota / private-mode restrictions; session cookie still works.
    }
  }

  function clearToken() {
    try {
      localStorage.removeItem(TOKEN_KEY);
    } catch {
      // Ignore
    }
  }

  function authHeaders(extra = {}) {
    const headers = { "X-Bench-Client": "pwa", ...extra };
    const token = getSavedToken();
    if (token) {
      headers.Authorization = `Bearer ${token}`;
    }
    return headers;
  }

  function openPairDialog(errorMsg = "") {
    if (errorMsg) {
      els.pairError.textContent = errorMsg;
      els.pairError.hidden = false;
    } else {
      els.pairError.hidden = true;
    }
    if (!els.pairDialog.open) {
      els.pairDialog.showModal();
    }
    els.pairInput.focus();
  }

  function closePairDialog() {
    els.pairError.hidden = true;
    els.pairInput.value = "";
    if (els.pairDialog.open) {
      els.pairDialog.close();
    }
  }

  async function establishSession(token) {
    const res = await fetch("/api/session", {
      method: "POST",
      credentials: "same-origin",
      headers: {
        "Content-Type": "application/json",
        "X-Bench-Client": "pwa",
        Authorization: `Bearer ${token}`,
      },
      body: JSON.stringify({}),
    });
    if (!res.ok) {
      return false;
    }
    saveToken(token);
    return true;
  }

  async function loadManifest() {
    const res = await fetch("/api/manifest", {
      credentials: "same-origin",
      headers: authHeaders(),
    });
    if (res.status === 401) {
      setConnState("offline");
      setStatus("Pairing required");
      openPairDialog();
      return false;
    }
    if (!res.ok) {
      setConnState("offline");
      setStatus(`Load failed (${res.status})`);
      return false;
    }
    const manifest = await res.json();
    currentManifest = manifest;
    if (!getSavedTheme() && manifest.theme && THEME_ORDER.includes(manifest.theme)) {
      applyTheme(manifest.theme, false);
    }
    if (!getSavedLayout() && manifest.layout && LAYOUT_ORDER.includes(manifest.layout)) {
      applyLayout(manifest.layout, false);
    }
    agyConnected = Boolean(manifest.agy_connected);
    setConnState(agyConnected ? "online" : "warn");
    renderManifest(manifest);
    setStatus(agyConnected ? "Ready" : "Connected (agy offline)");
    return true;
  }

  function createActionButton(item, className, onClick) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = className;
    btn.dataset.actionId = item.id;
    btn.addEventListener("click", () => onClick(item, btn));
    return btn;
  }

  function buildPadButton(item, slotNumber) {
    const styleClass = VALID_STYLES.has(item.style) ? `pad-${item.style}` : "pad-canvas";
    const btn = createActionButton(item, `pad-btn ${styleClass}`, triggerAction);

    const cap = document.createElement("span");
    cap.className = "cap-face";

    const meta = document.createElement("span");
    meta.className = "cap-meta";
    const idxEl = document.createElement("span");
    idxEl.className = "cap-index";
    idxEl.textContent = String(slotNumber).padStart(2, "0");
    const ledEl = document.createElement("span");
    ledEl.className = "cap-led";
    ledEl.setAttribute("aria-hidden", "true");
    meta.append(idxEl, ledEl);
    cap.appendChild(meta);

    const title = document.createElement("span");
    title.className = "pad-title";
    title.textContent = item.label || item.id;
    cap.appendChild(title);

    if (item.subtitle) {
      const sub = document.createElement("span");
      sub.className = "pad-sub";
      sub.textContent = item.subtitle;
      cap.appendChild(sub);
    }

    const stomp = document.createElement("span");
    stomp.className = "stomp-switch";
    stomp.setAttribute("aria-hidden", "true");
    cap.appendChild(stomp);

    btn.appendChild(cap);
    return btn;
  }

  function chunkActionsIntoBanks(manifest) {
    const groups = [
      { name: "Main", items: manifest.buttons || [] },
      { name: "Session", items: manifest.session_bar || [] },
      { name: "Nav", items: manifest.quick_bar || [] },
    ];
    const banks = [];
    for (const grp of groups) {
      const list = grp.items;
      for (let i = 0; i < list.length; i += COMPACT_SLOTS) {
        const page = list.slice(i, i + COMPACT_SLOTS);
        const suffix = list.length > COMPACT_SLOTS ? ` ${Math.floor(i / COMPACT_SLOTS) + 1}` : "";
        banks.push({ label: `${grp.name}${suffix}`, items: page });
      }
    }
    if (banks.length === 0) {
      banks.push({ label: "Main", items: [] });
    }
    return banks;
  }

  function renderManifest(manifest) {
    const effective = resolveEffectiveLayout(activeLayout);
    document.documentElement.dataset.layout = effective;

    if (effective === "compact") {
      const banks = chunkActionsIntoBanks(manifest);
      if (currentBank >= banks.length) {
        currentBank = 0;
      }
      const activeBank = banks[currentBank];
      const portrait = window.innerHeight > window.innerWidth;
      els.padGrid.style.setProperty("--cols", portrait ? "2" : "3");

      els.bankBar.hidden = banks.length <= 1;
      els.bankBar.replaceChildren();
      banks.forEach((bank, idx) => {
        const tab = document.createElement("button");
        tab.type = "button";
        tab.className = "bank-tab" + (idx === currentBank ? " is-active" : "");
        tab.textContent = `${idx + 1} · ${bank.label}`;
        tab.setAttribute("aria-pressed", String(idx === currentBank));
        tab.addEventListener("click", () => {
          currentBank = idx;
          renderManifest(manifest);
        });
        els.bankBar.appendChild(tab);
      });

      els.padGrid.replaceChildren();
      activeBank.items.forEach((item, index) => {
        els.padGrid.appendChild(buildPadButton(item, currentBank * COMPACT_SLOTS + index + 1));
      });

      els.sessionBar.hidden = true;
      els.quickBar.hidden = true;
    } else {
      els.bankBar.hidden = true;
      const cols = Math.max(1, Number(manifest.columns) || 3);
      els.padGrid.style.setProperty("--cols", String(cols));

      els.padGrid.replaceChildren();
      (manifest.buttons || []).forEach((item, index) => {
        els.padGrid.appendChild(buildPadButton(item, index + 1));
      });

      const sessions = manifest.session_bar || [];
      els.sessionBar.hidden = sessions.length === 0;
      els.sessionBar.replaceChildren();
      for (const item of sessions) {
        const btn = createActionButton(item, "session-btn", triggerAction);
        btn.textContent = item.label || item.id;
        els.sessionBar.appendChild(btn);
      }

      const quicks = manifest.quick_bar || [];
      els.quickBar.hidden = quicks.length === 0;
      els.quickBar.replaceChildren();
      for (const item of quicks) {
        const btn = createActionButton(item, "quick-btn", triggerAction);
        btn.textContent = item.label || item.id;
        els.quickBar.appendChild(btn);
      }
    }

    els.menuList.replaceChildren();
    for (const item of manifest.menu || []) {
      const btn = createActionButton(item, "menu-item-btn", (action, el) => {
        if (els.menuDialog.open) {
          els.menuDialog.close();
        }
        if (action.id === "pair-phone") {
          openQrDialog();
          return;
        }
        triggerAction(action, el);
      });
      btn.textContent = item.label || item.id;
      els.menuList.appendChild(btn);
    }
  }

  async function triggerAction(item, btnEl) {
    if (navigator.vibrate) {
      navigator.vibrate(12);
    }
    if (btnEl) {
      btnEl.classList.add("is-busy");
    }
    const label = item.label || item.id;
    setStatus(`Running: ${label}…`);

    try {
      const res = await fetch(`/api/actions/${encodeURIComponent(item.id)}`, {
        method: "POST",
        credentials: "same-origin",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: "{}",
      });
      if (res.status === 401) {
        setConnState("offline");
        openPairDialog("Session expired — please re-pair.");
        return;
      }
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        const line = (data.output || label).split("\n").pop();
        setStatus(`✓ ${line}`);
      } else {
        const err = (data.error || `exit ${data.returncode ?? res.status}`).split("\n").pop();
        setStatus(`✗ ${err}`);
      }
    } catch (err) {
      setConnState("offline");
      setStatus(`✗ Network error: ${err.message}`);
    } finally {
      if (btnEl) {
        setTimeout(() => btnEl.classList.remove("is-busy"), 120);
      }
    }
  }

  function connectEvents() {
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    eventSource = new EventSource("/api/events", { withCredentials: true });

    eventSource.addEventListener("hello", (ev) => {
      try {
        const data = JSON.parse(ev.data);
        agyConnected = Boolean(data.agy_connected);
        setConnState(agyConnected ? "online" : "warn");
      } catch {
        setConnState("online");
      }
    });

    eventSource.addEventListener("agy", (ev) => {
      try {
        const data = JSON.parse(ev.data);
        agyConnected = Boolean(data.agy_connected);
        setConnState(agyConnected ? "online" : "warn");
        setStatus(agyConnected ? "agy connected" : "agy offline");
      } catch {
        // Ignore malformed event
      }
    });

    eventSource.addEventListener("reload", () => {
      loadManifest().then((ok) => {
        if (ok) {
          setStatus("Reloaded macropad.json");
        }
      });
    });

    eventSource.addEventListener("status", (ev) => {
      try {
        const data = JSON.parse(ev.data);
        if (data.message) {
          setStatus(data.message);
        }
      } catch {
        // Ignore
      }
    });

    eventSource.onerror = () => {
      setConnState("offline");
    };
  }

  async function openQrDialog() {
    if (els.menuDialog.open) {
      els.menuDialog.close();
    }
    els.qrHint.textContent = "Loading pairing QR…";
    els.qrUrlInput.value = "";
    els.qrImg.removeAttribute("src");
    els.qrDialog.showModal();

    try {
      const res = await fetch("/api/pair", {
        credentials: "same-origin",
        headers: authHeaders(),
      });
      if (res.status === 401) {
        els.qrDialog.close();
        openPairDialog("Please pair this browser first.");
        return;
      }
      if (!res.ok) {
        els.qrHint.textContent = `Could not load pairing info (${res.status})`;
        return;
      }
      const info = await res.json();
      els.qrUrlInput.value = info.pairing_url || "";
      els.qrImg.src = `/api/pair/qr.svg?t=${Date.now()}`;
      els.qrHint.textContent = info.lan_ip
        ? `Workbench LAN IP: ${info.lan_ip}. Keep this QR private — rotate anytime with bench-web --rotate-token.`
        : "No LAN IP detected; showing local URL.";
    } catch (err) {
      els.qrHint.textContent = `Network error: ${err.message}`;
    }
  }

  if (els.themeCycleBtn) {
    els.themeCycleBtn.addEventListener("click", () => {
      const idx = THEME_ORDER.indexOf(activeTheme);
      const next = THEME_ORDER[(idx + 1) % THEME_ORDER.length];
      applyTheme(next, true);
      setStatus(`Style: ${THEME_LABELS[next]}`);
    });
  }

  document.querySelectorAll("[data-theme-choice]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const choice = btn.dataset.themeChoice;
      if (choice) {
        applyTheme(choice, true);
        setStatus(`Style: ${THEME_LABELS[choice]}`);
      }
    });
  });

  document.querySelectorAll("[data-layout-choice]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const choice = btn.dataset.layoutChoice;
      if (choice) {
        applyLayout(choice, true);
        setStatus(`Layout: ${LAYOUT_LABELS[choice]}`);
      }
    });
  });

  // Swipe left/right on pad-grid to flip 6-slot banks in compact mode
  let touchStartX = null;
  let touchStartY = null;
  els.padGrid.addEventListener("touchstart", (ev) => {
    if (ev.touches.length === 1) {
      touchStartX = ev.touches[0].clientX;
      touchStartY = ev.touches[0].clientY;
    }
  }, { passive: true });
  els.padGrid.addEventListener("touchend", (ev) => {
    if (touchStartX === null || !currentManifest) {
      return;
    }
    if (resolveEffectiveLayout(activeLayout) !== "compact") {
      touchStartX = null;
      return;
    }
    const dx = ev.changedTouches[0].clientX - touchStartX;
    const dy = ev.changedTouches[0].clientY - touchStartY;
    touchStartX = null;
    if (Math.abs(dx) > 55 && Math.abs(dx) > Math.abs(dy) * 1.4) {
      const banks = chunkActionsIntoBanks(currentManifest);
      if (banks.length > 1) {
        currentBank = (currentBank + (dx < 0 ? 1 : -1) + banks.length) % banks.length;
        renderManifest(currentManifest);
      }
    }
  }, { passive: true });

  window.addEventListener("resize", () => {
    if (currentManifest && (activeLayout === "auto" || activeLayout === "compact")) {
      renderManifest(currentManifest);
    }
  });

  els.qrBtn.addEventListener("click", openQrDialog);

  els.qrDialog.addEventListener("click", (ev) => {
    if (ev.target === els.qrDialog) {
      els.qrDialog.close();
    }
  });

  els.qrCopyBtn.addEventListener("click", async () => {
    const url = els.qrUrlInput.value;
    if (!url) {
      return;
    }
    try {
      await navigator.clipboard.writeText(url);
      els.qrCopyBtn.textContent = "Copied!";
    } catch {
      els.qrUrlInput.select();
      els.qrCopyBtn.textContent = "Selected";
    }
    setTimeout(() => {
      els.qrCopyBtn.textContent = "Copy";
    }, 1500);
  });

  els.menuBtn.addEventListener("click", () => {
    els.menuDialog.showModal();
  });

  document.querySelectorAll("[data-close-dialog]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dialog = btn.closest("dialog");
      if (dialog && dialog.open) {
        dialog.close();
      }
    });
  });

  els.menuDialog.addEventListener("click", (ev) => {
    if (ev.target === els.menuDialog) {
      els.menuDialog.close();
    }
  });

  els.reloadBtn.addEventListener("click", async () => {
    els.menuDialog.close();
    const ok = await loadManifest();
    if (ok) {
      setStatus("Reloaded macropad.json");
    }
  });

  els.unpairBtn.addEventListener("click", async () => {
    els.menuDialog.close();
    if (eventSource) {
      eventSource.close();
      eventSource = null;
    }
    clearToken();
    await fetch("/api/session", {
      method: "DELETE",
      credentials: "same-origin",
      headers: { "X-Bench-Client": "pwa" },
    }).catch(() => {});
    setConnState("offline");
    setStatus("Unpaired");
    openPairDialog();
  });

  els.pairForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const token = els.pairInput.value.trim();
    if (!token) {
      return;
    }
    const ok = await establishSession(token);
    if (!ok) {
      openPairDialog("Invalid pairing token. Check bench-web --show-token.");
      return;
    }
    closePairDialog();
    if (await loadManifest()) {
      connectEvents();
    }
  });

  els.textForm.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const text = els.textInput.value.trim();
    if (!text) {
      return;
    }
    els.textSendBtn.disabled = true;
    try {
      const res = await fetch("/api/text", {
        method: "POST",
        credentials: "same-origin",
        headers: authHeaders({ "Content-Type": "application/json" }),
        body: JSON.stringify({ text }),
      });
      if (res.status === 401) {
        openPairDialog("Session expired — please re-pair.");
        return;
      }
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        els.textInput.value = "";
        setStatus(`✓ Sent: ${text}`);
      } else {
        setStatus(`✗ ${data.error || "Send failed"}`);
      }
    } catch (err) {
      setStatus(`✗ Network error: ${err.message}`);
    } finally {
      els.textSendBtn.disabled = false;
    }
  });

  async function bootstrap() {
    const params = new URLSearchParams(window.location.search);
    const themeParam = (params.get("theme") || "").trim().toLowerCase();
    if (THEME_ORDER.includes(themeParam)) {
      applyTheme(themeParam, true);
    } else {
      applyTheme(getSavedTheme() || "hardware", false);
    }

    const layoutParam = (params.get("layout") || "").trim().toLowerCase();
    if (LAYOUT_ORDER.includes(layoutParam)) {
      applyLayout(layoutParam, true);
    } else {
      applyLayout(getSavedLayout() || "auto", false);
    }

    if ("serviceWorker" in navigator && window.isSecureContext) {
      navigator.serviceWorker.register("/sw.js").catch(() => {});
    }

    const wantQr = window.location.hash === "#qr";
    const pairParam = params.get("pair");
    if (pairParam) {
      window.history.replaceState({}, "", window.location.pathname);
      const ok = await establishSession(pairParam.trim());
      if (!ok) {
        setConnState("offline");
        setStatus("Invalid pairing link");
        openPairDialog("Pairing link was invalid or expired.");
        return;
      }
    } else {
      const saved = getSavedToken();
      if (saved) {
        await establishSession(saved).catch(() => false);
      }
    }

    if (await loadManifest()) {
      connectEvents();
      if (wantQr) {
        window.history.replaceState({}, "", window.location.pathname);
        openQrDialog();
      }
    }
  }

  bootstrap();
})();
