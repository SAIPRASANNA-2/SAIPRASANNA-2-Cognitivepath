/* CognitivePath — Universal AI Travel Assistant (Indoor + Outdoor + Voice + Scan & Go + Safety) */
(function () {
  if (!document.body) return;
  const triggerBtn = document.getElementById("universal-search-btn");
  if (!triggerBtn) return;

  const RECENT_KEY = "cp_recent_destinations_v1";
  const SUPPORTED_LANGS = [
    { code: "en-IN", label: "English" },
    { code: "te-IN", label: "తెలుగు (Telugu)" },
    { code: "hi-IN", label: "हिन्दी (Hindi)" },
    { code: "ta-IN", label: "தமிழ் (Tamil)" },
  ];
  const NEARBY_SHORTCUTS = [
    { label: "Hospitals", category: "Hospitals and Clinics" },
    { label: "Restaurants", category: "Restaurants" },
    { label: "Pharmacies", category: "Pharmacies" },
    { label: "ATMs", category: "Banks and ATMs" },
    { label: "Toilets", query: "public toilet" },
    { label: "Bus Stops", category: "Bus Stations" },
    { label: "Hotels", category: "Hotels" },
    { label: "Libraries", category: "Libraries" },
  ];
  const ROUTE_PREFS = [
    { id: "walking", label: "Walking" },
    { id: "shortest", label: "Shortest" },
    { id: "easiest", label: "Easiest" },
    { id: "step_free", label: "Step-Free" },
    { id: "avoid_stairs", label: "Avoid Stairs" },
  ];

  let modal = null;
  let recognition = null;
  let listening = false;
  let userCoords = null;
  let camStream = null;
  let activePref = "walking";
  let voiceReplies = true;

  function loadRecents() {
    try {
      const raw = JSON.parse(localStorage.getItem(RECENT_KEY) || "[]");
      return Array.isArray(raw) ? raw.slice(0, 6) : [];
    } catch (_) {
      return [];
    }
  }

  function saveRecent(item) {
    if (!item || !item.title || !item.url) return;
    const prev = loadRecents().filter((r) => r.url !== item.url);
    prev.unshift({ title: item.title, subtitle: item.subtitle || "", url: item.url, kind: item.kind || "place" });
    try {
      localStorage.setItem(RECENT_KEY, JSON.stringify(prev.slice(0, 6)));
    } catch (_) {}
  }

  function speakBrief(text) {
    if (!voiceReplies || !text) return;
    const lang = (modal && modal.querySelector("#univ-lang-select") && modal.querySelector("#univ-lang-select").value) || "en-IN";
    if (window.CPVoice) {
      window.CPVoice.speak(text, { language: lang }).catch(() => {});
      return;
    }
    if (!("speechSynthesis" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(text);
      u.lang = lang;
      u.rate = 0.96;
      window.speechSynthesis.speak(u);
    } catch (_) {}
  }

  function applyPrefParams(url) {
    if (!url) return "/navigation";
    try {
      const parsed = new URL(url, window.location.origin);
      parsed.searchParams.set("route_pref", activePref);
      if (activePref === "step_free" || activePref === "avoid_stairs") {
        parsed.searchParams.set("accessible", "1");
      }
      return parsed.pathname + parsed.search;
    } catch (_) {
      return url;
    }
  }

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
      <div class="modal-card" style="max-width:640px;width:95%;max-height:92vh;overflow-y:auto;">
        <div class="flex items-center justify-between gap-2 mb-2">
          <div>
            <h2 id="univ-modal-title" class="card-title" style="margin:0;font-size:1.18rem;">Ask Where To Go</h2>
            <p class="text-xs text-muted" style="margin:2px 0 0;">Universal AI Travel Assistant — indoor rooms, public places, signs &amp; routes.</p>
          </div>
          <div class="flex items-center gap-2">
            <button type="button" id="univ-voice-toggle" class="btn btn-ghost btn-sm" aria-pressed="true" title="Toggle spoken answers">Voice On</button>
            <button type="button" id="univ-close-btn" class="btn btn-outline btn-sm" aria-label="Close assistant">Close</button>
          </div>
        </div>

        <!-- Primary Action Bar: Language + My Location + Scan -->
        <div class="flex flex-wrap items-center gap-2 mb-2">
          <select id="univ-lang-select" class="form-control" style="width:auto;min-width:136px;padding:6px 10px;font-size:0.84rem;" aria-label="Assistant language">
            ${SUPPORTED_LANGS.map((l) => `<option value="${l.code}">${l.label}</option>`).join("")}
          </select>
          <button type="button" id="univ-gps-btn" class="btn btn-outline btn-sm">My Location</button>
          <button type="button" id="univ-scan-toggle" class="btn btn-outline btn-sm" aria-expanded="false">Scan &amp; Go</button>
          <span id="univ-gps-status" class="text-xs text-muted"></span>
        </div>

        <!-- Conversational Search Bar -->
        <form id="univ-search-form" class="flex flex-wrap gap-2 mb-2">
          <input id="univ-query-input" type="search" class="form-control" placeholder="e.g. Find a nearby hospital, I need food, classroom 8302…" autocomplete="off" style="flex:1;min-width:190px;" />
          <button type="button" id="univ-mic-btn" class="btn btn-navy btn-sm" aria-pressed="false" title="Speak destination">Speak</button>
          <button type="submit" class="btn btn-primary btn-sm">Search</button>
        </form>

        <!-- Smart Route Preferences -->
        <div class="flex flex-wrap items-center gap-1 mb-2" role="group" aria-label="Route preferences">
          <span class="text-xs text-muted" style="margin-right:4px;font-weight:600;">Route:</span>
          ${ROUTE_PREFS.map((p) => `<button type="button" class="dest-chip${p.id === activePref ? " active" : ""}" data-univ-pref="${p.id}" style="font-size:0.74rem;padding:4px 9px;">${p.label}</button>`).join("")}
        </div>

        <!-- Explore Nearby Category Shortcuts -->
        <div class="mb-2">
          <div class="text-xs text-muted" style="font-weight:600;margin-bottom:4px;">Explore Nearby</div>
          <div class="flex flex-wrap gap-1" id="univ-nearby-chips">
            ${NEARBY_SHORTCUTS.map((s) => `<button type="button" class="dest-chip" data-nearby-cat="${s.category || ""}" data-nearby-q="${s.query || ""}" style="font-size:0.74rem;padding:4px 9px;">${s.label}</button>`).join("")}
          </div>
        </div>

        <!-- Collapsible Scan & Go Camera Panel -->
        <div id="univ-scan-panel" style="display:none;padding:10px;border-radius:10px;border:1px solid var(--border);background:var(--bg-surface);" class="mb-2">
          <div class="flex items-center justify-between gap-2 mb-2">
            <strong class="text-xs">Scan Sign, Room Number, QR or Landmark</strong>
            <button type="button" id="univ-cam-stop" class="btn btn-ghost btn-sm" style="display:none;">Stop Camera</button>
          </div>
          <video id="univ-cam-video" autoplay playsinline muted style="width:100%;max-height:200px;object-fit:cover;border-radius:8px;background:#0e0914;display:none;"></video>
          <canvas id="univ-cam-canvas" style="display:none;"></canvas>
          <div class="flex flex-wrap gap-2 mt-2">
            <button type="button" id="univ-cam-capture" class="btn btn-primary btn-sm" disabled>Analyze Frame</button>
            <input id="univ-manual-sign" type="text" class="form-control" placeholder="Or type text seen on sign…" style="flex:1;min-width:160px;padding:6px 10px;font-size:0.82rem;" />
            <button type="button" id="univ-manual-sign-btn" class="btn btn-outline btn-sm">Match Text</button>
          </div>
          <div id="univ-scan-result" class="text-xs text-muted mt-2"></div>
        </div>

        <div id="univ-status-note" class="text-xs text-muted mb-2" style="display:none;" role="status" aria-live="polite"></div>
        <div id="univ-results" class="indoor-picker-list mb-2" style="max-height:240px;overflow-y:auto;"></div>

        <!-- Recent Destinations -->
        <div id="univ-recents-wrap" style="display:none;" class="mb-2">
          <div class="flex items-center justify-between mb-1">
            <span class="text-xs text-muted" style="font-weight:600;">Recent Destinations</span>
            <button type="button" id="univ-clear-recents" class="btn btn-ghost btn-sm" style="font-size:0.7rem;padding:2px 6px;">Clear</button>
          </div>
          <div id="univ-recents-list" class="flex flex-wrap gap-1"></div>
        </div>

        <!-- Safety & Family Support Footer (explicit consent only) -->
        <div class="flex flex-wrap items-center justify-between gap-2 pt-2" style="border-top:1px solid var(--border);">
          <span class="text-xs text-muted">Safety: Location is never shared automatically.</span>
          <div class="flex gap-2">
            <button type="button" id="univ-share-trip" class="btn btn-outline btn-sm">Copy Trip Link</button>
            <a class="btn btn-ghost btn-sm" href="/caregiver">Family Support</a>
          </div>
        </div>
      </div>
    `;
    document.body.appendChild(modal);

    modal.addEventListener("click", (e) => { if (e.target === modal) closeModal(); });
    modal.querySelector("#univ-close-btn").addEventListener("click", closeModal);
    modal.querySelector("#univ-voice-toggle").addEventListener("click", () => {
      voiceReplies = !voiceReplies;
      const b = modal.querySelector("#univ-voice-toggle");
      b.textContent = voiceReplies ? "Voice On" : "Voice Off";
      b.setAttribute("aria-pressed", String(voiceReplies));
    });
    modal.querySelector("#univ-gps-btn").addEventListener("click", () => requestGps());
    modal.querySelector("#univ-mic-btn").addEventListener("click", toggleVoice);
    modal.querySelector("#univ-scan-toggle").addEventListener("click", toggleScanPanel);
    modal.querySelector("#univ-cam-stop").addEventListener("click", stopCamera);
    modal.querySelector("#univ-cam-capture").addEventListener("click", captureAndIdentify);
    modal.querySelector("#univ-manual-sign-btn").addEventListener("click", matchManualSign);
    modal.querySelector("#univ-share-trip").addEventListener("click", shareTripConsent);
    modal.querySelector("#univ-clear-recents").addEventListener("click", () => {
      try { localStorage.removeItem(RECENT_KEY); } catch (_) {}
      renderRecents();
    });
    modal.querySelector("#univ-search-form").addEventListener("submit", (e) => {
      e.preventDefault();
      runUniversalSearch();
    });

    modal.querySelectorAll("[data-univ-pref]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activePref = btn.dataset.univPref;
        modal.querySelectorAll("[data-univ-pref]").forEach((b) => b.classList.toggle("active", b.dataset.univPref === activePref));
        // Update confirm button links immediately
        modal.querySelectorAll("[data-univ-go]").forEach((a) => {
          a.setAttribute("href", applyPrefParams(a.dataset.rawUrl || a.getAttribute("href")));
        });
      });
    });

    modal.querySelectorAll("#univ-nearby-chips [data-nearby-cat], #univ-nearby-chips [data-nearby-q]").forEach((btn) => {
      btn.addEventListener("click", () => {
        exploreNearby(btn.dataset.nearbyCat, btn.dataset.nearbyQ, btn.textContent.trim());
      });
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && modal && modal.style.display === "flex") closeModal();
    });
    return modal;
  }

  function renderRecents() {
    if (!modal) return;
    const wrap = modal.querySelector("#univ-recents-wrap");
    const list = modal.querySelector("#univ-recents-list");
    const recents = loadRecents();
    if (!recents.length) {
      wrap.style.display = "none";
      return;
    }
    wrap.style.display = "block";
    list.innerHTML = recents.map((r) => `
      <a class="dest-chip" href="${CP.escapeHtml(applyPrefParams(r.url))}" style="font-size:0.74rem;padding:4px 9px;text-decoration:none;">
        ${CP.escapeHtml(r.title)}
      </a>
    `).join("");
  }

  function openModal() {
    ensureModal();
    modal.style.display = "flex";
    renderRecents();
    const inp = modal.querySelector("#univ-query-input");
    if (inp) setTimeout(() => inp.focus(), 40);
  }

  function closeModal() {
    stopVoice();
    stopCamera();
    if (modal) modal.style.display = "none";
  }

  function requestGps() {
    return new Promise((resolve) => {
      const statusEl = modal.querySelector("#univ-gps-status");
      if (!navigator.geolocation) {
        statusEl.textContent = "Unable to detect location in this browser.";
        resolve(null);
        return;
      }
      statusEl.textContent = "Detecting location…";
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          userCoords = { lat: pos.coords.latitude, lon: pos.coords.longitude, accuracy: Math.round(pos.coords.accuracy) };
          statusEl.textContent = `Current location ready (±${userCoords.accuracy} m)`;
          resolve(userCoords);
        },
        () => {
          statusEl.textContent = "Location permission denied.";
          resolve(null);
        },
        { enableHighAccuracy: true, timeout: 10000, maximumAge: 15000 }
      );
    });
  }

  /* ---------------- Voice Input ---------------- */
  function stopVoice() {
    listening = false;
    if (recognition) { try { recognition.stop(); } catch (_) {} }
    const mic = modal && modal.querySelector("#univ-mic-btn");
    if (mic) { mic.textContent = "Speak"; mic.setAttribute("aria-pressed", "false"); }
  }

  function toggleVoice() {
    if (listening) { stopVoice(); return; }
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    const note = modal.querySelector("#univ-status-note");
    if (!SR) {
      note.style.display = "block";
      note.textContent = "Voice input is unavailable in this browser. Please type your destination.";
      return;
    }
    recognition = new SR();
    recognition.lang = modal.querySelector("#univ-lang-select").value || "en-IN";
    recognition.interimResults = false;
    listening = true;
    const mic = modal.querySelector("#univ-mic-btn");
    mic.textContent = "Listening…";
    mic.setAttribute("aria-pressed", "true");
    recognition.onresult = (e) => {
      const spoken = (e.results && e.results[0] && e.results[0][0] && e.results[0][0].transcript) || "";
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

  /* ---------------- Scan & Go (Real Camera + OpenCV + Manual Correction) ---------------- */
  function stopCamera() {
    if (camStream) {
      camStream.getTracks().forEach((t) => t.stop());
      camStream = null;
    }
    if (!modal) return;
    const v = modal.querySelector("#univ-cam-video");
    if (v) { v.srcObject = null; v.style.display = "none"; }
    const stBtn = modal.querySelector("#univ-cam-stop");
    if (stBtn) stBtn.style.display = "none";
    const cap = modal.querySelector("#univ-cam-capture");
    if (cap) cap.disabled = true;
  }

  async function toggleScanPanel() {
    const panel = modal.querySelector("#univ-scan-panel");
    const btn = modal.querySelector("#univ-scan-toggle");
    const out = modal.querySelector("#univ-scan-result");
    const open = panel.style.display === "none";
    panel.style.display = open ? "block" : "none";
    btn.setAttribute("aria-expanded", String(open));
    if (!open) { stopCamera(); return; }
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      out.textContent = "Camera unavailable in this browser. Type text seen on a sign below.";
      return;
    }
    out.textContent = "Requesting camera permission…";
    try {
      camStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" }, audio: false });
      const v = modal.querySelector("#univ-cam-video");
      v.srcObject = camStream;
      v.style.display = "block";
      modal.querySelector("#univ-cam-stop").style.display = "inline-flex";
      modal.querySelector("#univ-cam-capture").disabled = false;
      out.textContent = "Point at a QR code, room sign, or building nameplate and tap Analyze Frame.";
    } catch (_) {
      out.textContent = "Camera permission denied. Type text seen on a sign below.";
    }
  }

  async function captureAndIdentify() {
    const v = modal.querySelector("#univ-cam-video");
    const c = modal.querySelector("#univ-cam-canvas");
    const out = modal.querySelector("#univ-scan-result");
    if (!v || !camStream || !v.videoWidth) {
      out.textContent = "Camera preview is not ready yet.";
      return;
    }
    c.width = v.videoWidth;
    c.height = v.videoHeight;
    c.getContext("2d").drawImage(v, 0, 0, c.width, c.height);
    const dataUrl = c.toDataURL("image/jpeg", 0.85);
    out.textContent = "Analyzing image…";
    const res = await CP.apiFetch("/api/landmarks/identify", { method: "POST", body: { image_data: dataUrl } });
    if (!res.ok) {
      out.textContent = (res.data && res.data.error) || "Could not analyze image.";
      return;
    }
    const conf = typeof res.data.confidence === "number" ? `${Math.round(res.data.confidence * 100)}%` : "—";
    const lm = res.data.landmark;
    if (res.data.matched && lm) {
      const url = lm.node_id
        ? `/navigation?mode=indoor&building_id=${lm.building_id}&start_node_id=${lm.node_id}`
        : `/navigation?mode=indoor&building_id=${lm.building_id}`;
      out.innerHTML =
        `<strong>${CP.escapeHtml(res.data.message)}</strong> (Confidence: ${conf}) ` +
        (res.data.position_confirmed
          ? `<a class="btn btn-primary btn-sm" style="margin-left:6px;" href="${CP.escapeHtml(applyPrefParams(url))}">Use Position</a>`
          : `<span class="text-xs text-muted">— Verify manually before routing.</span>`);
      speakBrief(res.data.message);
    } else {
      out.textContent = `${res.data.message || "No registered landmark matched."} (Confidence: ${conf}). You can correct or type the sign text above.`;
      if (res.data.detected_text) {
        modal.querySelector("#univ-manual-sign").value = res.data.detected_text;
      }
    }
  }

  async function matchManualSign() {
    const txt = (modal.querySelector("#univ-manual-sign").value || "").trim();
    const out = modal.querySelector("#univ-scan-result");
    if (txt.length < 2) { out.textContent = "Enter at least 2 characters from the sign."; return; }
    out.textContent = "Matching sign text…";
    const res = await CP.apiFetch("/api/landmarks/match-text", { method: "POST", body: { sign_text: txt } });
    if (res.ok && res.data.matched && res.data.landmark) {
      const lm = res.data.landmark;
      const url = lm.node_id
        ? `/navigation?mode=indoor&building_id=${lm.building_id}&start_node_id=${lm.node_id}`
        : `/navigation?mode=indoor&building_id=${lm.building_id}`;
      out.innerHTML = `<strong>${CP.escapeHtml(res.data.message)}</strong> <a class="btn btn-primary btn-sm" style="margin-left:6px;" href="${CP.escapeHtml(applyPrefParams(url))}">Confirm</a>`;
    } else {
      // Fallback: search worldwide places with that sign text!
      modal.querySelector("#univ-query-input").value = txt;
      out.textContent = "No indoor landmark matched — searching public places worldwide…";
      runUniversalSearch();
    }
  }

  /* ---------------- Explore Nearby (Current Location + Map Providers) ---------------- */
  async function exploreNearby(category, query, label) {
    const note = modal.querySelector("#univ-status-note");
    const listEl = modal.querySelector("#univ-results");
    note.style.display = "block";
    if (!userCoords) {
      note.textContent = `Getting your current location to find nearby ${label}…`;
      await requestGps();
    }
    if (!userCoords) {
      note.textContent = "Location permission is required to explore nearby places. You can still search by name or address above.";
      return;
    }
    note.textContent = `Finding nearby ${label} within 5 km…`;
    listEl.innerHTML = "";
    if (category) {
      const res = await CP.apiFetch(`/api/geo/nearby?lat=${userCoords.lat}&lon=${userCoords.lon}&category=${encodeURIComponent(category)}&radius_m=5000`);
      if (!res.ok) { note.textContent = (res.data && res.data.error) || "Nearby search unavailable right now."; return; }
      const places = (res.data.nearby_places || []).map((p) => ({
        kind: "outdoor_place",
        title: p.name || label,
        subtitle: p.address || p.category || "",
        category: p.category || label,
        distance_m: p.distance_m,
        navigate_url: `/navigation?mode=outdoor&dest_lat=${p.lat}&dest_lon=${p.lon}`,
      }));
      renderResults(places, label);
    } else {
      modal.querySelector("#univ-query-input").value = query || label;
      runUniversalSearch();
    }
  }

  function renderResults(items, queryLabel) {
    const note = modal.querySelector("#univ-status-note");
    const listEl = modal.querySelector("#univ-results");
    if (!items.length) {
      listEl.innerHTML = "";
      note.textContent = `No matching places found for "${queryLabel}". Try another term or allow Location Services.`;
      return;
    }
    note.textContent = `Found ${items.length} option(s) for "${queryLabel}". Confirm one to navigate.`;
    listEl.innerHTML = items.map((it, idx) => {
      const badgeLabel = it.kind === "indoor_room" ? "Indoor Room"
        : it.kind === "indoor_building" ? "Registered Building"
        : it.kind === "indoor_landmark" ? "Indoor Landmark"
        : it.kind === "coordinates" ? "Coordinates"
        : (it.category || "Outdoor Place");
      const distTxt = it.distance_m !== null && it.distance_m !== undefined
        ? (it.distance_m >= 1000 ? `${(it.distance_m / 1000).toFixed(2)} km` : `${Math.round(it.distance_m)} m`)
        : "";
      const rawUrl = it.navigate_url || "/navigation";
      return `
        <div class="indoor-picker-item" style="display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap;cursor:default;">
          <div style="flex:1;min-width:190px;">
            <strong style="font-size:0.92rem;">${CP.escapeHtml(it.title)}</strong>
            <span class="badge badge-navy" style="margin-left:6px;font-size:0.65rem;padding:2px 6px;">${CP.escapeHtml(badgeLabel)}</span>
            ${distTxt ? `<span class="badge badge-grey" style="margin-left:4px;font-size:0.65rem;padding:2px 6px;">${CP.escapeHtml(distTxt)}</span>` : ""}
            <div class="text-xs text-muted" style="margin-top:2px;">${CP.escapeHtml(it.subtitle || it.source || "")}</div>
          </div>
          <a class="btn btn-primary btn-sm" data-univ-go="${idx}" data-raw-url="${CP.escapeHtml(rawUrl)}" href="${CP.escapeHtml(applyPrefParams(rawUrl))}">Confirm &amp; Go</a>
        </div>
      `;
    }).join("");
    listEl.querySelectorAll("[data-univ-go]").forEach((a) => {
      a.addEventListener("click", () => {
        const it = items[Number(a.dataset.univGo)];
        if (it) saveRecent({ title: it.title, subtitle: it.subtitle, url: a.dataset.rawUrl, kind: it.kind });
      });
    });
    speakBrief(`Found ${items.length} results. First match is ${items[0].title}.`);
  }

  function handleConversationalCommand(q, note) {
    const low = q.toLowerCase();
    const j = window.CP_ACTIVE_JOURNEY;
    const fmtD = (m) => (m >= 1000 ? `${(m / 1000).toFixed(2)} km` : `${Math.round(m)} m`);

    if (/^(repeat|say that again|repeat.*instruction|replay)/.test(low)) {
      if (window.CPVoice) {
        window.CPVoice.repeatLast().then((r) => {
          note.textContent = r.started ? "Repeating last instruction." : (r.reason || "No previous instruction to repeat.");
        });
      }
      return true;
    }
    if (/^(stop speaking|stop voice|be quiet|silence|mute voice)/.test(low)) {
      if (window.CPVoice) window.CPVoice.stop();
      note.textContent = "Speech stopped.";
      return true;
    }
    if (/how far|distance remaining|remaining distance|how long|eta/.test(low)) {
      if (!j || j.remainingDistM === null || j.remainingDistM === undefined) {
        const msg = window.CPVoice ? window.CPVoice.formatAnnouncement("no_active_journey") : "No active route right now.";
        note.textContent = msg;
        speakBrief(msg);
      } else {
        const msg = `${j.destLabel || "Your destination"} is approximately ${fmtD(j.remainingDistM)} away${j.etaSeconds ? `, about ${CP.formatDuration(j.etaSeconds)}` : ""}.`;
        note.textContent = msg;
        speakBrief(msg);
      }
      return true;
    }
    if (/what comes next|next step|next instruction|next turn/.test(low)) {
      if (!j || !j.nextInstruction) {
        const msg = window.CPVoice ? window.CPVoice.formatAnnouncement("no_active_journey") : "No active route right now.";
        note.textContent = msg;
        speakBrief(msg);
      } else {
        const msg = window.CPVoice
          ? window.CPVoice.formatAnnouncement("next_step", { instruction: j.nextInstruction, distance: j.remainingDistM !== null ? fmtD(j.remainingDistM) : "" })
          : `Next: ${j.nextInstruction}`;
        note.textContent = msg;
        speakBrief(msg);
      }
      return true;
    }
    if (/which way is shorter|alternative route|shorter route/.test(low)) {
      const alts = (j && Array.isArray(j.alternatives)) ? j.alternatives : [];
      if (!alts.length) {
        const msg = "No alternative route is available for the active journey yet.";
        note.textContent = msg;
        speakBrief(msg);
      } else {
        const best = alts.slice().sort((a, b) => Number(a.distance_m) - Number(b.distance_m))[0];
        const msg = `Shortest alternative is ${fmtD(best.distance_m)} (~${CP.formatDuration(best.duration_s)}). Select it on the route panel to switch.`;
        note.textContent = msg;
        speakBrief(msg);
      }
      return true;
    }
    return false;
  }

  async function runUniversalSearch() {
    const q = (modal.querySelector("#univ-query-input").value || "").trim();
    const lang = modal.querySelector("#univ-lang-select").value || "en-IN";
    const note = modal.querySelector("#univ-status-note");
    const listEl = modal.querySelector("#univ-results");
    if (q.length < 2) {
      note.style.display = "block";
      note.textContent = "Enter or speak at least 2 characters to search.";
      return;
    }
    note.style.display = "block";
    if (handleConversationalCommand(q, note)) {
      listEl.innerHTML = "";
      return;
    }
    note.textContent = "Searching indoor maps & worldwide places…";
    listEl.innerHTML = "";

    const body = { query: q, lang };
    if (userCoords) { body.lat = userCoords.lat; body.lon = userCoords.lon; }
    const res = await CP.apiFetch("/api/universal/resolve", { method: "POST", body });
    if (!res.ok) {
      note.textContent = (res.data && res.data.error) || "Search failed. Please retry.";
      return;
    }
    const intent = res.data.intent || {};
    if (intent.clarification_prompt && !(res.data.results || []).length) {
      note.textContent = intent.clarification_prompt;
      speakBrief(intent.clarification_prompt);
      return;
    }
    const notes = res.data.notes || [];
    renderResults(res.data.results || [], intent.search_query || q);
    if (notes.length) note.textContent = `${notes.join(" ")} ${note.textContent}`;
  }

  async function shareTripConsent() {
    if (!userCoords) {
      await requestGps();
    }
    if (!userCoords) {
      CP.toast("Allow Location Services first to copy a trip location link.", "warn");
      return;
    }
    const url = `${window.location.origin}/navigation?mode=outdoor&dest_lat=${userCoords.lat.toFixed(6)}&dest_lon=${userCoords.lon.toFixed(6)}`;
    try {
      await navigator.clipboard.writeText(url);
      CP.toast("Trip link copied! Share it only with someone you trust.");
    } catch (_) {
      CP.toast(url, "info");
    }
  }

  triggerBtn.addEventListener("click", openModal);
})();
