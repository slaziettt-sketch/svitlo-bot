(() => {
  const tg = window.Telegram?.WebApp;
  if (tg) {
    try { tg.ready(); } catch (_) {}
    try { tg.expand(); } catch (_) {}
    try { tg.setHeaderColor("secondary_bg_color"); } catch (_) {}
    try { tg.setBackgroundColor("bg_color"); } catch (_) {}
  }

  const qs = new URLSearchParams(window.location.search);
  const linkAuth = {
    uid: qs.get("uid") || "",
    exp: qs.get("exp") || "",
    sig: qs.get("sig") || "",
  };
  if (linkAuth.uid && linkAuth.exp && linkAuth.sig) {
    try {
      sessionStorage.setItem("svitlo_link", JSON.stringify(linkAuth));
    } catch (_) {}
  } else {
    try {
      const saved = JSON.parse(sessionStorage.getItem("svitlo_link") || "{}");
      if (saved.uid && saved.exp && saved.sig) {
        linkAuth.uid = saved.uid;
        linkAuth.exp = saved.exp;
        linkAuth.sig = saved.sig;
      }
    } catch (_) {}
  }

  const state = {
    data: null,
    dayIndex: 0,
    street: null,
    debounce: null,
  };

  const $ = (id) => document.getElementById(id);
  const hero = $("hero");
  const schedulePanel = $("schedulePanel");
  const setupPanel = $("setupPanel");
  const errorPanel = $("errorPanel");

  function sleep(ms) {
    return new Promise((r) => setTimeout(r, ms));
  }

  function readInitData() {
    const live = window.Telegram?.WebApp?.initData || "";
    if (live) {
      try { sessionStorage.setItem("tg_initData", live); } catch (_) {}
      return live;
    }
    try {
      return sessionStorage.getItem("tg_initData") || "";
    } catch (_) {
      return "";
    }
  }

  async function waitInitData(timeoutMs = 1200) {
    const started = Date.now();
    while (Date.now() - started < timeoutMs) {
      const data = readInitData();
      if (data) return data;
      await sleep(80);
    }
    return readInitData();
  }

  function withAuth(path) {
    const url = new URL(path, window.location.origin);
    if (linkAuth.uid && linkAuth.exp && linkAuth.sig) {
      url.searchParams.set("uid", linkAuth.uid);
      url.searchParams.set("exp", linkAuth.exp);
      url.searchParams.set("sig", linkAuth.sig);
    }
    return url.pathname + url.search;
  }

  async function api(path, options = {}) {
    const headers = Object.assign(
      { Accept: "application/json" },
      options.headers || {},
    );
    const initData = readInitData();
    if (initData) {
      headers["Authorization"] = `tma ${initData}`;
      headers["X-Telegram-Init-Data"] = initData;
    }
    if (linkAuth.uid) {
      headers["X-Svitlo-Uid"] = linkAuth.uid;
      headers["X-Svitlo-Exp"] = linkAuth.exp;
      headers["X-Svitlo-Sig"] = linkAuth.sig;
    }
    const res = await fetch(withAuth(path), { ...options, headers });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
    return body;
  }

  function showError(msg) {
    errorPanel.hidden = false;
    schedulePanel.hidden = true;
    setupPanel.hidden = true;
    $("errorText").textContent = msg;
  }

  function hideError() {
    errorPanel.hidden = true;
  }

  function setHero(status, meta) {
    hero.classList.remove("is-light", "is-outage", "is-emergency");
    if (status?.state === "light") hero.classList.add("is-light");
    if (status?.state === "outage") hero.classList.add("is-outage");
    if (status?.state === "emergency") hero.classList.add("is-emergency");
    $("statusTitle").textContent = status?.title || "—";
    $("statusDetail").textContent = status?.detail || "";
    $("meta").textContent = meta || "";
  }

  function pct(minutes) {
    return Math.max(0, Math.min(100, (minutes / 1440) * 100));
  }

  function durLabel(start, end) {
    const m = Math.max(0, end - start);
    const h = Math.floor(m / 60);
    const mm = m % 60;
    if (h && mm) return `${h} ч ${mm} мин`;
    if (h) return `${h} ч`;
    return `${mm} мин`;
  }

  function renderDay(day, nowMinutes, isToday) {
    const root = $("dayView");
    if (!day) {
      root.innerHTML = `<p class="empty">Нет данных</p>`;
      return;
    }
    if (day.status === "EmergencyShutdowns") {
      root.innerHTML = `
        <p class="day__label">${escapeHtml(day.label)}</p>
        <p class="day__status">Аварийные отключения — график не действует</p>`;
      return;
    }
    if (!day.published) {
      root.innerHTML = `
        <p class="day__label">${escapeHtml(day.label)}</p>
        <p class="day__status">График ещё не опубликован</p>`;
      return;
    }

    const outages = (day.slots || []).filter((s) => s.outage);
    const bars = outages
      .map((s) => {
        const left = pct(s.start);
        const width = Math.max(0.8, pct(s.end) - left);
        const cls = s.type === "Definite" ? "is-outage" : "is-possible";
        return `<div class="slot ${cls}" style="left:${left}%;width:${width}%" title="${s.start_hm}–${s.end_hm}"></div>`;
      })
      .join("");

    const nowLine =
      isToday
        ? `<div class="now-line" style="left:${pct(nowMinutes)}%"></div>`
        : "";

    const rows = outages
      .map((s, i) => {
        const past = isToday && s.end <= nowMinutes;
        const now = isToday && s.start <= nowMinutes && nowMinutes < s.end;
        const cls = ["slot-row", past ? "is-past" : "", now ? "is-now" : ""]
          .filter(Boolean)
          .join(" ");
        const dot = s.type === "Definite" ? "is-out" : "is-maybe";
        return `
          <li class="${cls}" style="animation-delay:${0.04 * i}s">
            <span class="dot ${dot}"></span>
            <span class="slot-row__time">${s.start_hm} – ${s.end_hm}</span>
            <span class="slot-row__dur">${durLabel(s.start, s.end)}</span>
          </li>`;
      })
      .join("");

    root.innerHTML = `
      <p class="day__label">${escapeHtml(day.label)}</p>
      <p class="day__status">${escapeHtml(day.status_text || "")}</p>
      <div class="timeline">${bars}${nowLine}</div>
      <div class="hours"><span>0</span><span>6</span><span>12</span><span>18</span><span>24</span></div>
      ${
        outages.length
          ? `<ul class="slots-list">${rows}</ul>`
          : `<p class="empty">Отключений нет</p>`
      }`;
  }

  function escapeHtml(s) {
    return String(s || "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;");
  }

  function rememberAddressLocally(payload) {
    if (!payload?.address && !payload?.group) return;
    try {
      localStorage.setItem(
        "svitlo_address",
        JSON.stringify({
          address: payload.address || null,
          group: payload.group || null,
          savedAt: Date.now(),
        }),
      );
    } catch (_) {}
  }

  function render(data) {
    state.data = data;
    hideError();
    if (data.needs_address) {
      schedulePanel.hidden = true;
      setupPanel.hidden = false;
      const hint = data.hint || data.default_address || "Старосільська 1";
      setHero(
        { state: "light", title: "Укажите адрес", detail: "Тогда покажем график очереди" },
        `пример: ${hint}`,
      );
      return;
    }
    setupPanel.hidden = true;
    schedulePanel.hidden = false;
    rememberAddressLocally(data);
    const addr = data.address || (data.preview_group ? `очередь ${data.group}` : "адрес не сохранён");
    setHero(data.status, `${addr} · очередь ${data.group}`);
    $("clock").textContent = data.now_hm || "";
    const day = data.days?.[state.dayIndex] || data.days?.[0];
    renderDay(day, data.now_minutes || 0, state.dayIndex === 0);
    document.querySelectorAll(".tab").forEach((btn) => {
      btn.classList.toggle("is-active", Number(btn.dataset.day) === state.dayIndex);
    });
  }

  async function loadSchedule() {
    try {
      setHero({ title: "Загрузка…", detail: "забираю график YASNO" }, "");
      await waitInitData();
      if (!readInitData() && !(linkAuth.uid && linkAuth.sig)) {
        throw new Error(
          "Нет доступа к чату. Закройте окно, в боте нажмите /start, затем кнопку «График».",
        );
      }
      const data = await api("/api/schedule");
      render(data);
      if (tg?.MainButton) tg.MainButton.hide();
    } catch (err) {
      showError(err.message || "Не удалось загрузить график");
    }
  }

  function debounce(fn, ms) {
    return (...args) => {
      clearTimeout(state.debounce);
      state.debounce = setTimeout(() => fn(...args), ms);
    };
  }

  const searchStreets = debounce(async (q) => {
    const box = $("streetSuggest");
    box.innerHTML = "";
    if (q.trim().length < 2) return;
    try {
      const data = await api(`/api/streets?q=${encodeURIComponent(q.trim())}`);
      box.innerHTML = (data.streets || [])
        .map(
          (s) =>
            `<li><button type="button" data-id="${s.id}" data-name="${escapeHtml(s.name)}">${escapeHtml(s.name)}</button></li>`,
        )
        .join("");
    } catch (err) {
      $("setupError").hidden = false;
      $("setupError").textContent = err.message;
    }
  }, 280);

  const searchHouses = debounce(async (q) => {
    const box = $("houseSuggest");
    box.innerHTML = "";
    if (!state.street) return;
    try {
      const data = await api(
        `/api/houses?street_id=${state.street.id}&q=${encodeURIComponent(q.trim() || "1")}`,
      );
      box.innerHTML = (data.houses || [])
        .map(
          (h) =>
            `<li><button type="button" data-id="${h.id}" data-name="${escapeHtml(h.name)}">${escapeHtml(h.name)}</button></li>`,
        )
        .join("");
    } catch (err) {
      $("setupError").hidden = false;
      $("setupError").textContent = err.message;
    }
  }, 280);

  $("streetInput").addEventListener("input", (e) => {
    state.street = null;
    $("houseInput").disabled = true;
    $("houseInput").value = "";
    $("houseSuggest").innerHTML = "";
    searchStreets(e.target.value);
  });

  $("streetSuggest").addEventListener("click", (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    state.street = { id: Number(btn.dataset.id), name: btn.dataset.name };
    $("streetInput").value = state.street.name;
    $("streetSuggest").innerHTML = "";
    $("houseInput").disabled = false;
    $("houseInput").focus();
    searchHouses($("houseInput").value || "1");
  });

  $("houseInput").addEventListener("input", (e) => searchHouses(e.target.value));

  $("houseSuggest").addEventListener("click", async (e) => {
    const btn = e.target.closest("button");
    if (!btn || !state.street) return;
    $("setupError").hidden = true;
    try {
      setHero({ title: "Сохраняю…", detail: "определяю очередь" }, "");
      const data = await api("/api/address", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          street_id: state.street.id,
          street_name: state.street.name,
          house_id: Number(btn.dataset.id),
          house_name: btn.dataset.name,
        }),
      });
      if (tg?.HapticFeedback) tg.HapticFeedback.notificationOccurred("success");
      rememberAddressLocally(data);
      render(data);
    } catch (err) {
      $("setupError").hidden = false;
      $("setupError").textContent = err.message;
    }
  });

  document.querySelectorAll(".tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.dayIndex = Number(btn.dataset.day);
      if (state.data?.days) render(state.data);
    });
  });

  $("retryBtn").addEventListener("click", loadSchedule);

  loadSchedule();
  setInterval(() => {
    if (state.data?.now_hm) loadSchedule();
  }, 60_000);
})();
