/* CognitivePath — Platform-Wide Universal Voice AI & Destination Search */
(function () {
  if (!document.body) return;
  const triggerBtn = document.getElementById("universal-search-btn");
  if (!triggerBtn) return;

  const SUPPORTED_LANGS = [
    { code: "en-IN", label: "English" },
    { code: "te-IN", label: "తెలుగు (Telugu)" },
    { code: "hi-IN", label: "हिन्दी (Hindi)" },
    { code: "ta-IN", label: "தமிழ் (Tamil)" },
  ];

  let modal = null;
  let recognition = null;
  let listening = false;
  let userCoords = null;

  function ensureModal() {
    if (modal) return modal;
    modal = document.createElement("div");
    modal.id = "universal-nav-modal";
    modal.className = "modal-backdrop";
    modal.style.display = "none";
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    modal.setAttribute("aria-labelledby", "univ-modal-title");
    modal.innerHTML = `
      <div class="modal-card" style="max-width:560px;width:94%;">
        <div class="flex items-center justify-between gap-2 mb-2">
          <div>
            <h2 id="univ-modal-title" class="card-title" style="margin:0;font-size:1.15rem;">Ask Where To Go</h2>
            <p class="text-xs text-muted" style="margin:2px 0 0;">Search any indoor room, public place, address, or GPS coordinates worldwide.</p>
          </div>
          <button type="button" id="univ-close-btn" class="btn btn-ghost btn-sm" aria-label="Close search">Close</button>
        </div>

        <div class="flex flex-wrap gap-2 mb-2">
          <select id="univ-lang-select" class="form-control" style="width:auto;min-width:140px;padding:7px 10px;font-size:0.84rem;" aria-label="Voice language">
            ${SUPPORTED_LANGS.map((l) => `<option value="${l.code}">${l.label}</option>`).join("")}
          </select>
          <button type="button" id="univ-gps-btn" class="btn btn-outline btn-sm">Use My GPS</button>
          <span id="univ-gps-status" class="text-xs text-muted" style="align-self:center;"></span>
        </div>

        <form id="univ-search-form" class="flex gap-2 mb-2">
          <input id="univ-query-input" type="search" class="form-control" placeholder="e.g. nearest hospital, pharmacy, or classroom 8302…" autocomplete="off" style="flex:1;" />
          <button type="button" id="univ-mic-btn" class="btn btn-navy btn-sm" aria-pressed="false" title="Speak destination">Speak</button>
          <button type="submit" class="btn btn-primary btn-sm">Search</button>
        </form>

        <div id="univ-intent-note" class="text-xs text-muted mb-2" style="display:none;"></div>
        <div id="univ-results" class="indoor-picker-list" style="max-height:300px;overflow-y:auto;"></div>
      </div>
    `;
    document.body.appendChild(modal);

    modal.addEventListener("click", (e) => {
      if (e.target === modal) closeModal();
    });
    modal.querySelector("#univ-close-btn").addEventListener("click", closeModal);
    modal.querySelector("#univ-gps-btn").addEventListener("click", requestGps);
    modal.querySelector("#univ-mic-btn").addEventListener("click", toggleVoice);
    modal.querySelector("#univ-search-form").addEventListener("submit", (e) => {
      e.preventDefault();
      runUniversalSearch();
    });
    return modal;
  }

  function openModal() {
    ensureModal();
    modal.style.display = "flex";
    const inp = modal.querySelector("#univ-query-input");
    if (inp) setTimeout(() => inp.focus(), 40);
  }

  function closeModal() {
    stopVoice();
    if (modal) modal.style.display = "none";
  }

  function requestGps() {
    const statusEl = modal.querySelector("#univ-gps-status");
    if (!navigator.geolocation) {
      statusEl.textContent = "GPS unavailable in this browser.";
      return;
    }
    statusEl.textContent = "Checking GPS…";
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        userCoords = { lat: pos.coords.latitude, lon: pos.coords.longitude };
        statusEl.textContent = `GPS ready (±${Math.round(pos.coords.accuracy)} m)`;
      },
      () => {
        statusEl.textContent = "Location permission denied.";
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 15000 }
    );
  }

  function stopVoice() {
    listening = false;
    if (recognition) {
      try { recognition.stop(); } catch (_) {}
    }
    const mic = modal && modal.querySelector("#univ-mic-btn");
    if (mic) {
      mic.textContent = "Speak";
      mic.setAttribute("aria-pressed", "false");
    }
  }

  function toggleVoice() {
    if (listening) { stopVoice(); return; }
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    const note = modal.querySelector("#univ-intent-note");
    if (!SR) {
      note.style.display = "block";
      note.textContent = "Voice input is not supported in this browser. Type your destination instead.";
      return;
    }
    const lang = modal.querySelector("#univ-lang-select").value || "en-IN";
    recognition = new SR();
    recognition.lang = lang;
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;
    listening = true;
    const mic = modal.querySelector("#univ-mic-btn");
    mic.textContent = "Listening…";
    mic.setAttribute("aria-pressed", "true");

    recognition.onresult = (event) => {
      const spoken = (event.results && event.results[0] && event.results[0][0] && event.results[0][0].transcript) || "";
      if (spoken) {
        modal.querySelector("#univ-query-input").value = spoken;
        runUniversalSearch();
      }
    };
    recognition.onerror = () => {
      note.style.display = "block";
      note.textContent = "Could not hear clearly. Please try again or type your destination.";
    };
    recognition.onend = stopVoice;
    try { recognition.start(); } catch (_) { stopVoice(); }
  }

  async function runUniversalSearch() {
    const q = (modal.querySelector("#univ-query-input").value || "").trim();
    const lang = modal.querySelector("#univ-lang-select").value || "en-IN";
    const note = modal.querySelector("#univ-intent-note");
    const listEl = modal.querySelector("#univ-results");
    if (q.length < 2) {
      listEl.innerHTML = `<div class="text-xs text-muted" style="padding:10px;">Enter at least 2 characters to search.</div>`;
      return;
    }
    note.style.display = "block";
    note.textContent = "Searching indoor maps & worldwide places…";
    listEl.innerHTML = "";

    const body = { query: q, lang };
    if (userCoords) {
      body.lat = userCoords.lat;
      body.lon = userCoords.lon;
    }
    const res = await CP.apiFetch("/api/universal/resolve", { method: "POST", body });
    if (!res.ok) {
      note.textContent = (res.data && res.data.error) || "Search failed. Please retry.";
      return;
    }
    const items = res.data.results || [];
    const notes = res.data.notes || [];
    const intent = res.data.intent || {};
    note.textContent =
      (notes.length ? notes.join(" ") + " " : "") +
      (items.length
        ? `Found ${items.length} option(s) for "${intent.search_query || q}". Confirm one to navigate.`
        : `No matching places found for "${intent.search_query || q}".`);

    if (!items.length) return;
    listEl.innerHTML = items.map((it) => {
      const badgeLabel = it.kind === "indoor_room" ? "Indoor Room"
        : it.kind === "indoor_building" ? "Registered Building"
        : it.kind === "indoor_landmark" ? "Indoor Landmark"
        : it.kind === "coordinates" ? "Coordinates"
        : (it.category || "Outdoor Place");
      const distTxt = it.distance_m !== null && it.distance_m !== undefined
        ? (it.distance_m >= 1000 ? `${(it.distance_m / 1000).toFixed(2)} km` : `${Math.round(it.distance_m)} m`)
        : "";
      return `
        <div class="indoor-picker-item" style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;cursor:default;">
          <div style="flex:1;min-width:190px;">
            <strong style="font-size:0.92rem;">${CP.escapeHtml(it.title)}</strong>
            <span class="badge badge-navy" style="margin-left:6px;font-size:0.65rem;padding:2px 6px;">${CP.escapeHtml(badgeLabel)}</span>
            ${distTxt ? `<span class="badge badge-grey" style="margin-left:4px;font-size:0.65rem;padding:2px 6px;">${CP.escapeHtml(distTxt)}</span>` : ""}
            <div class="text-xs text-muted" style="margin-top:2px;">${CP.escapeHtml(it.subtitle || it.source || "")}</div>
          </div>
          <a class="btn btn-primary btn-sm" href="${CP.escapeHtml(it.navigate_url || "/navigation")}">Confirm &amp; Go</a>
        </div>
      `;
    }).join("");
  }

  triggerBtn.addEventListener("click", openModal);
})();
