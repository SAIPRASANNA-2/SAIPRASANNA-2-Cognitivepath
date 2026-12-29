/* CognitivePath Dashboard controller — Automatic GPS + Building + QR-Verified Indoor Start */
(function () {
  const MAX_QR_AGE_MS = 4 * 60 * 60 * 1000; // 4 hours for cached verified QR/landmark indoor position

  const state = {
    buildings: [],
    floors: [],
    startRooms: [],
    destRooms: [],
    favorites: [],
    startSource: "Not Selected",
    gpsCoords: null,
    selectedBuildingId: null,
    matchedBuilding: null,
    manualExpanded: false,
  };

  const els = {};

  function cacheEls() {
    [
      "gps-detect-btn", "outdoor-source-badge", "indoor-source-badge",
      "location-status-text", "gps-detail-text", "clear-position-btn",
      "stat-buildings", "stat-sessions", "stat-completed", "stat-favs",
      "start-subtitle", "change-location-btn", "auto-location-summary",
      "auto-building-name", "auto-floor-name", "auto-room-name",
      "auto-qr-prompt", "auto-qr-link", "manual-start-controls",
      "start-building", "start-floor", "start-location", "start-chosen-badge",
      "dest-search", "dest-search-results", "dest-floor", "dest-location",
      "dest-chosen-badge", "dash-accessible", "toggle-fav-btn", "plan-route-btn",
      "planner-error", "favorites-list", "recent-history", "nearby-card", "nearby-list",
    ].forEach((id) => { els[id] = document.getElementById(id); });
  }

  function setOutdoorStatus(sourceLabel, detailText, cls = "badge-navy") {
    els["outdoor-source-badge"].className = `badge ${cls}`;
    els["outdoor-source-badge"].innerHTML = `<span class="badge-dot"></span>${CP.escapeHtml(sourceLabel)}`;
    if (detailText) {
      els["gps-detail-text"].textContent = detailText;
      els["gps-detail-text"].style.display = "block";
    }
  }

  function setIndoorStatus(sourceLabel, message) {
    const isNeutral = !sourceLabel || sourceLabel === "Not Selected";
    state.startSource = isNeutral ? "Not Selected" : sourceLabel;
    if (els["indoor-source-badge"]) {
      if (isNeutral) {
        els["indoor-source-badge"].style.display = "none";
        els["indoor-source-badge"].innerHTML = "";
      } else {
        const cls = sourceLabel === "Camera Landmark Identified"
          ? "badge-teal"
          : sourceLabel === "Manually Selected"
            ? "badge-navy"
            : "badge-grey";
        els["indoor-source-badge"].style.display = "inline-flex";
        els["indoor-source-badge"].className = `badge ${cls}`;
        els["indoor-source-badge"].innerHTML = `<span class="badge-dot"></span>${CP.escapeHtml(sourceLabel)}`;
      }
    }
    if (els["location-status-text"] && message) {
      els["location-status-text"].textContent = message;
    }
    if (els["clear-position-btn"]) {
      els["clear-position-btn"].style.display = isNeutral ? "none" : "inline-flex";
    }
  }

  function updateAutoSummary({ buildingName = "—", floorName = "—", roomName = "—", showQrPrompt = false, buildingId = null, hideManual = false, subtitle = "" }) {
    const hasAny = buildingName !== "—" || floorName !== "—" || roomName !== "—";
    els["auto-location-summary"].style.display = hasAny ? "block" : "none";
    els["auto-building-name"].textContent = buildingName;
    els["auto-floor-name"].textContent = floorName;
    els["auto-room-name"].textContent = roomName;
    els["auto-qr-prompt"].style.display = showQrPrompt ? "flex" : "none";
    if (buildingId) {
      els["auto-qr-link"].href = `/navigation?building_id=${encodeURIComponent(buildingId)}#camera-panel`;
    }
    if (subtitle) {
      els["start-subtitle"].textContent = subtitle;
    }
    els["change-location-btn"].style.display = hasAny ? "inline-flex" : "none";
    if (hideManual && !state.manualExpanded) {
      els["manual-start-controls"].style.display = "none";
      els["change-location-btn"].textContent = "Change Location";
    } else {
      els["manual-start-controls"].style.display = "block";
      els["change-location-btn"].textContent = hasAny && state.manualExpanded ? "Hide Manual" : "Change Location";
    }
  }

  function getVerifiedIndoorPosition() {
    const saved = CP.loadLastPosition ? CP.loadLastPosition() : null;
    if (!saved || saved.source !== "Camera Landmark Identified") return null;
    if (!saved.building_id || !saved.node_id) return null;
    if (saved.timestamp) {
      const age = Date.now() - Number(saved.timestamp);
      if (Number.isFinite(age) && age > MAX_QR_AGE_MS) {
        CP.clearLastPosition();
        return null;
      }
    }
    return saved;
  }

  async function detectGPS(opts = {}) {
    const isAuto = Boolean(opts.auto);
    if (!navigator.geolocation) {
      setOutdoorStatus("Unavailable", "This browser does not support automatic location detection. You can select your starting location manually below.", "badge-grey");
      updateAutoSummary({ buildingName: "—", floorName: "—", roomName: "—", hideManual: false, subtitle: "Manual fallback — unable to detect location" });
      if (!isAuto) CP.toast("Geolocation is not supported in this browser.", "error");
      return;
    }
    if (!window.isSecureContext && location.hostname !== "localhost" && location.hostname !== "127.0.0.1") {
      setOutdoorStatus("HTTPS Required", "Automatic location detection requires HTTPS or localhost.", "badge-amber");
      updateAutoSummary({ buildingName: "—", floorName: "—", roomName: "—", hideManual: false, subtitle: "Manual fallback — HTTPS required for Location Services" });
      return;
    }

    els["gps-detect-btn"].disabled = true;
    els["gps-detect-btn"].textContent = "Detecting Location…";
    setOutdoorStatus("Detecting…", "Requesting browser location permission…", "badge-amber");
    if (els["start-subtitle"]) els["start-subtitle"].textContent = "Checking your current location…";

    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        const { latitude, longitude, accuracy } = pos.coords;
        state.gpsCoords = { latitude, longitude, accuracy };
        els["gps-detect-btn"].disabled = false;
        els["gps-detect-btn"].textContent = "Refresh My Location";

        const res = await CP.apiFetch("/api/locations/gps", {
          method: "POST",
          body: { latitude, longitude, accuracy, include_demo: false },
        });
        if (!res.ok) {
          setOutdoorStatus("Unable to Check", res.data.error || "Could not evaluate location coordinates.", "badge-amber");
          updateAutoSummary({ hideManual: false, subtitle: "Manual fallback — unable to check nearby buildings" });
          return;
        }
        const d = res.data;
        const accStr = d.accuracy_m !== null ? `±${Math.round(d.accuracy_m)} m accuracy` : "";
        const placeLabel = (d.place && d.place.ok && (d.place.display_name || d.place.city || d.place.locality)) || "";
        const detail = placeLabel
          ? `Detected near ${placeLabel}${accStr ? " (" + accStr + ")" : ""}. Location Services identify your building outdoors; indoor floor/room requires QR/landmark confirmation.`
          : `Current location detected${accStr ? " (" + accStr + ")" : ""}. Location Services identify your building outdoors; indoor floor/room requires QR/landmark confirmation.`;
        setOutdoorStatus("Location Detected", detail, "badge-navy");

        renderNearbyBuildings(d.nearby_buildings || []);

        const matched = d.matched_building;
        state.matchedBuilding = matched || null;
        const verified = getVerifiedIndoorPosition();

        if (matched && state.buildings.some((b) => b.id === matched.building_id)) {
          els["start-building"].value = String(matched.building_id);
          const matchVerified = verified && Number(verified.building_id) === Number(matched.building_id) ? verified : null;
          await onBuildingChange(matchVerified);

          if (matchVerified && els["start-location"].value) {
            const floorOpt = els["start-floor"].selectedOptions[0];
            const roomOpt = els["start-location"].selectedOptions[0];
            els["start-chosen-badge"].className = "badge badge-teal";
            els["start-chosen-badge"].textContent = "Auto + QR Verified";
            setIndoorStatus(
              "Camera Landmark Identified",
              `${matched.name} · ${floorOpt ? floorOpt.textContent : matchVerified.floor_label} · ${roomOpt ? roomOpt.textContent : matchVerified.label}`
            );
            updateAutoSummary({
              buildingName: matched.name,
              floorName: floorOpt ? floorOpt.textContent : (matchVerified.floor_label || "Verified"),
              roomName: roomOpt ? roomOpt.textContent : (matchVerified.label || "Verified"),
              showQrPrompt: false,
              buildingId: matched.building_id,
              hideManual: true,
              subtitle: "Automatically detected via My Location + verified landmark",
            });
          } else {
            els["start-chosen-badge"].className = "badge badge-navy";
            els["start-chosen-badge"].textContent = "Building Detected";
            setIndoorStatus(
              "Not Selected",
              `Detected ${matched.name} (${Math.round(matched.distance_m)} m away). When you start indoor navigation, scan a QR code or select your floor and room.`
            );
            updateAutoSummary({
              buildingName: matched.name,
              floorName: "Scan QR or select",
              roomName: "Scan QR or select",
              showQrPrompt: true,
              buildingId: matched.building_id,
              hideManual: false,
              subtitle: "Building auto-selected from Current Location — confirm your floor & room",
            });
          }
          if (!isAuto) CP.toast(`Detected ${matched.name} automatically.`, "info");
        } else if (verified && state.buildings.some((b) => b.id === Number(verified.building_id))) {
          // Verified QR marker overrides outdoor distance
          els["start-building"].value = String(verified.building_id);
          await onBuildingChange(verified);
          const bName = els["start-building"].selectedOptions[0]?.textContent || "Verified Building";
          const fName = els["start-floor"].selectedOptions[0]?.textContent || verified.floor_label || "Verified Floor";
          const rName = els["start-location"].selectedOptions[0]?.textContent || verified.label || "Verified Room";
          updateAutoSummary({
            buildingName: bName,
            floorName: fName,
            roomName: rName,
            showQrPrompt: false,
            buildingId: verified.building_id,
            hideManual: true,
            subtitle: "Verified from your recent QR / landmark scan",
          });
        } else {
          if (state.startSource !== "Camera Landmark Identified") {
            setIndoorStatus(
              "Not Selected",
              "Current location ready for outdoor navigation. Choose a building manually or scan a QR marker when entering a building."
            );
          }
          els["start-chosen-badge"].className = "badge badge-amber";
          els["start-chosen-badge"].textContent = "Outside Building Radius";
          updateAutoSummary({
            buildingName: placeLabel || "Outside registered buildings",
            floorName: "Select below",
            roomName: "Select below",
            showQrPrompt: true,
            hideManual: false,
            subtitle: "No registered building matched your current location",
          });
          if (!isAuto) CP.toast("Current location detected. Select a registered building below.", "info");
        }
      },
      (err) => {
        els["gps-detect-btn"].disabled = false;
        els["gps-detect-btn"].textContent = "Retry Location Detection";
        let msg = "Location detection failed. Please select your starting location manually.";
        let badge = "Permission Denied";
        if (err.code === err.PERMISSION_DENIED) {
          badge = "Permission Denied";
          msg = "Location permission was denied. Enable location access in your browser settings for automatic detection, or select your building, floor, and starting room manually below.";
        } else if (err.code === err.POSITION_UNAVAILABLE) {
          badge = "Position Unavailable";
          msg = "Unable to detect location on this device. Use QR scanning or manual selection below.";
        } else if (err.code === err.TIMEOUT) {
          badge = "Timed Out";
          msg = "Location detection timed out. Tap Retry or choose your starting location manually below.";
        }
        setOutdoorStatus(badge, msg, "badge-amber");

        const verified = getVerifiedIndoorPosition();
        if (!verified) {
          setIndoorStatus("Not Selected", "Choose a starting location manually below when you are ready to navigate.");
          els["start-chosen-badge"].className = "badge badge-grey";
          els["start-chosen-badge"].textContent = "Manual Selection";
          updateAutoSummary({ hideManual: false, subtitle: "Manual fallback — enable Location Services for automatic building detection" });
        }
        if (!isAuto) CP.toast(badge + " — using manual selection.", "warn");
      },
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 15000 }
    );
  }

  function renderNearbyBuildings(list) {
    els["nearby-card"].style.display = "block";
    if (!list.length) {
      els["nearby-list"].innerHTML = `<p class="text-sm text-muted" style="margin:0;">No nearby registered buildings found.</p>`;
      return;
    }
    els["nearby-list"].innerHTML = list.map((b) => `
      <div class="search-item" data-bid="${b.building_id}" style="border-radius:8px;margin-bottom:4px;">
        <div>
          <strong>${CP.escapeHtml(b.name)}</strong>
          <small>${CP.escapeHtml(b.category)} · ${b.distance_m >= 1000 ? (b.distance_m / 1000).toFixed(2) + " km" : b.distance_m + " m"} away</small>
        </div>
        ${b.within_campus_radius ? `<span class="badge badge-teal">In Range</span>` : `<span class="badge badge-grey">${b.distance_m >= 1000 ? (b.distance_m / 1000).toFixed(1) + " km" : Math.round(b.distance_m) + " m"}</span>`}
      </div>
    `).join("");
    els["nearby-list"].querySelectorAll("[data-bid]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        state.manualExpanded = true;
        els["start-building"].value = btn.dataset.bid;
        await onBuildingChange();
        updateAutoSummary({
          buildingName: els["start-building"].selectedOptions[0]?.textContent || "Selected Building",
          floorName: "Select below",
          roomName: "Select below",
          showQrPrompt: true,
          buildingId: Number(btn.dataset.bid),
          hideManual: false,
          subtitle: "Building selected — confirm your floor and room or scan QR",
        });
      });
    });
  }

  async function loadBuildings() {
    // Load actual active registered buildings from Supabase (including migrated buildings)
    const res = await CP.apiFetch("/api/buildings?include_demo=0");
    if (!res.ok) {
      els["stat-buildings"].textContent = "0";
      return;
    }
    state.buildings = res.data.buildings || [];
    els["stat-buildings"].textContent = String(state.buildings.length);

    if (!state.buildings.length) {
      els["start-building"].innerHTML = `<option value="">No buildings registered yet</option>`;
      els["start-floor"].innerHTML = `<option value="">Select a floor</option>`;
      els["start-location"].innerHTML = `<option value="">Your location has not been identified yet</option>`;
      els["dest-floor"].innerHTML = `<option value="">Select a floor</option>`;
      els["dest-location"].innerHTML = `<option value="">Select a destination</option>`;
      return;
    }

    els["start-building"].innerHTML = `<option value="">Select a building</option>` + state.buildings.map((b) => {
      const cityTag = b.city ? ` · ${CP.escapeHtml(b.city)}` : "";
      return `<option value="${b.id}">${CP.escapeHtml(b.name)}${cityTag} (${b.floor_count} floor${b.floor_count === 1 ? "" : "s"})</option>`;
    }).join("");

    const urlBid = Number(new URLSearchParams(window.location.search).get("building_id") || 0);
    const verified = getVerifiedIndoorPosition();
    if (urlBid && state.buildings.some((b) => b.id === urlBid)) {
      els["start-building"].value = String(urlBid);
      await onBuildingChange(verified && Number(verified.building_id) === urlBid ? verified : null);
    } else if (verified && state.buildings.some((b) => b.id === Number(verified.building_id))) {
      els["start-building"].value = String(verified.building_id);
      await onBuildingChange(verified);
      updateAutoSummary({
        buildingName: els["start-building"].selectedOptions[0]?.textContent || "Verified Building",
        floorName: els["start-floor"].selectedOptions[0]?.textContent || verified.floor_label || "Verified Floor",
        roomName: els["start-location"].selectedOptions[0]?.textContent || verified.label || "Verified Room",
        showQrPrompt: false,
        buildingId: verified.building_id,
        hideManual: true,
        subtitle: "Verified from your recent QR / landmark scan",
      });
    } else {
      els["start-floor"].innerHTML = `<option value="">Select a floor</option>`;
      els["start-location"].innerHTML = `<option value="">Your location has not been identified yet</option>`;
      els["dest-floor"].innerHTML = `<option value="">Select a floor</option>`;
      els["dest-location"].innerHTML = `<option value="">Select a destination</option>`;
    }

    // Trigger automatic GPS + building detection on Dashboard load
    detectGPS({ auto: true });
  }

  async function onBuildingChange(savedPos = null) {
    const buildingId = Number(els["start-building"].value);
    if (!buildingId) return;
    state.selectedBuildingId = buildingId;

    const [fRes, rRes] = await Promise.all([
      CP.apiFetch(`/api/buildings/${buildingId}/floors`),
      CP.apiFetch(`/api/rooms?building_id=${buildingId}`),
    ]);
    state.floors = fRes.ok ? (fRes.data.floors || []) : [];
    const allRooms = rRes.ok ? (rRes.data.rooms || []) : [];
    state.destRooms = allRooms.filter((r) => r.node_id);

    els["start-floor"].innerHTML = state.floors.map(
      (f) => `<option value="${f.id}">${CP.escapeHtml(f.label)} (Level ${f.floor_number})</option>`
    ).join("");
    els["dest-floor"].innerHTML = `<option value="">All Floors</option>` + state.floors.map(
      (f) => `<option value="${f.id}">${CP.escapeHtml(f.label)} (Level ${f.floor_number})</option>`
    ).join("");

    if (savedPos && savedPos.floor_id && state.floors.some((f) => f.id === Number(savedPos.floor_id))) {
      els["start-floor"].value = String(savedPos.floor_id);
    }
    populateStartLocations(savedPos);
    populateDestLocations();
  }

  function populateStartLocations(savedPos = null) {
    const floorId = Number(els["start-floor"].value);
    const roomsOnFloor = state.destRooms.filter((r) => r.floor_id === floorId);
    state.startRooms = roomsOnFloor;
    els["start-location"].innerHTML =
      `<option value="">— Select starting location —</option>` +
      roomsOnFloor.map(
        (r) => `<option value="${r.node_id}" data-room-id="${r.id}">${CP.escapeHtml(r.name)}${r.code ? " (" + CP.escapeHtml(r.code) + ")" : ""}</option>`
      ).join("");

    if (savedPos && savedPos.node_id && roomsOnFloor.some((r) => r.node_id === Number(savedPos.node_id))) {
      els["start-location"].value = String(savedPos.node_id);
      els["start-chosen-badge"].className = `badge ${CP.sourceBadgeClass(savedPos.source)}`;
      els["start-chosen-badge"].textContent = savedPos.source;
      setIndoorStatus(
        savedPos.source,
        `${savedPos.label} · ${savedPos.floor_label || ""} (${savedPos.source})`
      );
    } else if (!savedPos) {
      els["start-chosen-badge"].className = "badge badge-amber";
      els["start-chosen-badge"].textContent = "Select Floor / Room";
    }
  }

  function populateDestLocations(selectedNodeId = null) {
    const floorVal = els["dest-floor"].value;
    const filtered = floorVal
      ? state.destRooms.filter((r) => r.floor_id === Number(floorVal))
      : state.destRooms;

    els["dest-location"].innerHTML =
      `<option value="">— Select destination —</option>` +
      filtered.map(
        (r) => `<option value="${r.node_id}" data-room-id="${r.id}">${CP.escapeHtml(r.name)} — ${CP.escapeHtml(r.floor_label)}</option>`
      ).join("");

    if (selectedNodeId) {
      els["dest-location"].value = String(selectedNodeId);
    }
    updateDestBadge();
  }

  function updateDestBadge() {
    const opt = els["dest-location"].selectedOptions[0];
    if (opt && opt.value) {
      els["dest-chosen-badge"].className = "badge badge-teal";
      els["dest-chosen-badge"].textContent = "Ready";
      const roomId = Number(opt.dataset.roomId);
      const isFav = state.favorites.some((f) => f.id === roomId);
      els["toggle-fav-btn"].textContent = isFav ? "★ Saved" : "☆ Save Favourite";
    } else {
      els["dest-chosen-badge"].className = "badge badge-navy";
      els["dest-chosen-badge"].textContent = "Not Selected";
      els["toggle-fav-btn"].textContent = "☆ Save Favourite";
    }
  }

  let searchTimer = null;
  function handleSearch() {
    clearTimeout(searchTimer);
    const q = els["dest-search"].value.trim();
    if (!q) {
      els["dest-search-results"].style.display = "none";
      return;
    }
    searchTimer = setTimeout(async () => {
      const bParam = state.selectedBuildingId ? `building_id=${state.selectedBuildingId}&` : "";
      const res = await CP.apiFetch(`/api/destinations/search?${bParam}q=${encodeURIComponent(q)}`);
      if (!res.ok) return;
      const rooms = (res.data.rooms || []).filter((r) => r.node_id);
      if (!rooms.length) {
        els["dest-search-results"].innerHTML = `<div class="search-item" style="cursor:default;"><span>No matching rooms found for "${CP.escapeHtml(q)}"</span></div>`;
      } else {
        els["dest-search-results"].innerHTML = rooms.map((r) => `
          <button type="button" class="search-item" data-node="${r.node_id}" data-floor="${r.floor_id}" data-bid="${r.building_id}">
            <div>
              <strong>${CP.escapeHtml(r.name)}</strong>
              <small>${CP.escapeHtml(r.room_type)} · ${CP.escapeHtml(r.floor_label)}${r.code ? " · " + CP.escapeHtml(r.code) : ""}</small>
            </div>
            <span class="badge ${r.is_accessible ? "badge-teal" : "badge-grey"}">${r.is_accessible ? "Accessible" : "Stairs"}</span>
          </button>
        `).join("");
        els["dest-search-results"].querySelectorAll("[data-node]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const bid = Number(btn.dataset.bid);
            if (bid && bid !== state.selectedBuildingId) {
              els["start-building"].value = String(bid);
              await onBuildingChange();
            }
            els["dest-floor"].value = "";
            populateDestLocations(btn.dataset.node);
            els["dest-search-results"].style.display = "none";
            els["dest-search"].value = btn.querySelector("strong").textContent;
          });
        });
      }
      els["dest-search-results"].style.display = "block";
    }, 220);
  }

  async function loadFavorites() {
    const res = await CP.apiFetch("/api/favorites");
    if (!res.ok) return;
    state.favorites = res.data.favorites || [];
    els["stat-favs"].textContent = state.favorites.length;
    if (!state.favorites.length) {
      els["favorites-list"].innerHTML = `<p class="text-sm text-muted" style="grid-column:1/-1;">No favourite destinations saved yet. Select a destination and click "Save Favourite".</p>`;
      return;
    }
    els["favorites-list"].innerHTML = state.favorites.map((f) => `
      <button type="button" class="quick-item" data-bid="${f.building_id}" data-node="${f.node_id || ""}">
        <strong>${CP.escapeHtml(f.name)}</strong>
        <span>${CP.escapeHtml(f.floor_label)} · ${CP.escapeHtml(f.building_name)}</span>
      </button>
    `).join("");
    els["favorites-list"].querySelectorAll("[data-node]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!btn.dataset.node) return;
        const bid = Number(btn.dataset.bid);
        if (bid !== state.selectedBuildingId) {
          els["start-building"].value = String(bid);
          await onBuildingChange();
        }
        els["dest-floor"].value = "";
        populateDestLocations(btn.dataset.node);
        CP.toast("Destination selected from favourites.");
      });
    });
    updateDestBadge();
  }

  async function loadHistoryAndStats() {
    const [hRes, aRes] = await Promise.all([
      CP.apiFetch("/api/history"),
      CP.apiFetch("/api/analytics"),
    ]);
    if (aRes.ok) {
      const a = aRes.data.analytics;
      els["stat-sessions"].textContent = a.total_sessions;
      els["stat-completed"].textContent = `${a.completed_sessions} completed (${a.completion_rate}%)`;
    }
    if (!hRes.ok) return;
    const rows = (hRes.data.sessions || []).slice(0, 5);
    if (!rows.length) {
      els["recent-history"].innerHTML = `<p class="text-sm text-muted">No navigation trips recorded yet. Calculate a route to start your first guided session.</p>`;
      return;
    }
    els["recent-history"].innerHTML = rows.map((s) => `
      <div class="search-item" style="border-radius:8px;margin-bottom:4px;" onclick="window.location.href='/navigation?session_id=${s.id}'">
        <div>
          <strong>${CP.escapeHtml(s.start_label)} → ${CP.escapeHtml(s.end_label)}</strong>
          <small>${CP.escapeHtml(s.building_name)} · ${s.total_distance_m} m · ${CP.escapeHtml(s.started_at)}</small>
        </div>
        <span class="badge ${s.status === "completed" ? "badge-teal" : s.status === "cancelled" ? "badge-danger" : "badge-amber"}">
          ${CP.escapeHtml(s.status)}
        </span>
      </div>
    `).join("");
  }

  function launchRoute() {
    els["planner-error"].style.display = "none";
    const buildingId = els["start-building"].value;
    const startNode = els["start-location"].value;
    const endNode = els["dest-location"].value;
    const accessible = els["dash-accessible"].checked ? "1" : "0";

    if (!buildingId || !startNode) {
      els["planner-error"].textContent = "Please scan a QR landmark or choose your starting location first.";
      els["planner-error"].style.display = "flex";
      return;
    }
    if (!endNode) {
      els["planner-error"].textContent = "Please select or search for a destination.";
      els["planner-error"].style.display = "flex";
      return;
    }
    if (startNode === endNode) {
      els["planner-error"].textContent = "Starting location and destination are the same. Please choose a different destination.";
      els["planner-error"].style.display = "flex";
      return;
    }

    const src = state.startSource === "Camera Landmark Identified" ? state.startSource : "Manually Selected";
    const params = new URLSearchParams({
      building_id: buildingId,
      start_node_id: startNode,
      end_node_id: endNode,
      start_source: src,
      accessible,
    });
    window.location.href = `/navigation?${params.toString()}`;
  }

  document.addEventListener("DOMContentLoaded", () => {
    cacheEls();
    els["gps-detect-btn"].addEventListener("click", () => detectGPS({ auto: false }));
    els["change-location-btn"].addEventListener("click", () => {
      state.manualExpanded = !state.manualExpanded;
      const showingManual = state.manualExpanded;
      els["manual-start-controls"].style.display = showingManual ? "block" : "none";
      els["change-location-btn"].textContent = showingManual ? "Hide Manual" : "Change Location";
    });
    els["start-building"].addEventListener("change", () => onBuildingChange());
    els["start-floor"].addEventListener("change", () => populateStartLocations());
    els["start-location"].addEventListener("change", () => {
      const opt = els["start-location"].selectedOptions[0];
      if (opt && opt.value) {
        const bName = els["start-building"].selectedOptions[0]?.textContent || "Selected Building";
        const floorOpt = els["start-floor"].selectedOptions[0];
        const fName = floorOpt ? floorOpt.textContent : "";
        setIndoorStatus("Manually Selected", `${opt.textContent} · ${fName}`);
        els["start-chosen-badge"].className = "badge badge-amber";
        els["start-chosen-badge"].textContent = "Manually Selected";
        updateAutoSummary({
          buildingName: bName,
          floorName: fName,
          roomName: opt.textContent,
          showQrPrompt: false,
          buildingId: Number(els["start-building"].value),
          hideManual: false,
          subtitle: "Manually selected starting location",
        });
      }
    });
    els["clear-position-btn"].addEventListener("click", () => {
      CP.clearLastPosition();
      state.manualExpanded = true;
      els["start-location"].value = "";
      els["start-chosen-badge"].className = "badge badge-grey";
      els["start-chosen-badge"].textContent = "Not Selected";
      setIndoorStatus("Not Selected", "Use Detect My Current Location, or choose a starting point below when starting navigation.");
      updateAutoSummary({
        buildingName: state.matchedBuilding ? state.matchedBuilding.name : "—",
        floorName: "Select below",
        roomName: "Select below",
        showQrPrompt: Boolean(state.matchedBuilding),
        buildingId: state.matchedBuilding ? state.matchedBuilding.building_id : null,
        hideManual: false,
        subtitle: "Location cleared — use My Location, scan QR, or select manually",
      });
    });
    els["dest-floor"].addEventListener("change", () => populateDestLocations());
    els["dest-location"].addEventListener("change", updateDestBadge);
    els["dest-search"].addEventListener("input", handleSearch);
    els["toggle-fav-btn"].addEventListener("click", async () => {
      const opt = els["dest-location"].selectedOptions[0];
      if (!opt || !opt.dataset.roomId) {
        CP.toast("Select a destination first to save it as a favourite.", "warn");
        return;
      }
      const res = await CP.apiFetch("/api/favorites", {
        method: "POST",
        body: { room_id: Number(opt.dataset.roomId) },
      });
      if (res.ok) {
        CP.toast(res.data.favorited ? "Added to favourites." : "Removed from favourites.");
        loadFavorites();
      }
    });
    els["plan-route-btn"].addEventListener("click", launchRoute);

    loadBuildings();
    loadFavorites();
    loadHistoryAndStats();
  });
})();
