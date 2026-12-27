/* CognitivePath Dashboard controller */
(function () {
  const state = {
    buildings: [],
    floors: [],
    startRooms: [],
    destRooms: [],
    favorites: [],
    startSource: "Indoor Location Unavailable",
    gpsCoords: null,
    selectedBuildingId: null,
  };

  const els = {};

  function cacheEls() {
    [
      "gps-detect-btn", "outdoor-source-badge", "indoor-source-badge",
      "location-status-text", "gps-detail-text", "clear-position-btn",
      "stat-buildings", "stat-sessions", "stat-completed", "stat-favs",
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
    state.startSource = sourceLabel;
    const cls = CP.sourceBadgeClass(sourceLabel);
    els["indoor-source-badge"].className = `badge ${cls}`;
    els["indoor-source-badge"].innerHTML = `<span class="badge-dot"></span>${CP.escapeHtml(sourceLabel)}`;
    els["location-status-text"].textContent = message;
    els["clear-position-btn"].style.display =
      sourceLabel === "Indoor Location Unavailable" ? "none" : "inline-flex";
  }

  async function detectGPS() {
    if (!navigator.geolocation) {
      setOutdoorStatus("GPS Unavailable", "This browser does not support the Geolocation API. Please select Building → Floor → Starting Location manually.", "badge-danger");
      CP.toast("Geolocation is not supported in this browser.", "error");
      return;
    }
    if (!window.isSecureContext && location.hostname !== "localhost" && location.hostname !== "127.0.0.1") {
      setOutdoorStatus("HTTPS Required", "Browser geolocation requires HTTPS or localhost.", "badge-amber");
      return;
    }

    els["gps-detect-btn"].disabled = true;
    els["gps-detect-btn"].textContent = "Requesting Location…";
    setOutdoorStatus("Requesting Permission…", "Waiting for browser location permission response.", "badge-amber");

    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        const { latitude, longitude, accuracy } = pos.coords;
        state.gpsCoords = { latitude, longitude, accuracy };
        els["gps-detect-btn"].disabled = false;
        els["gps-detect-btn"].textContent = "Detect My Current Location";

        const res = await CP.apiFetch("/api/locations/gps", {
          method: "POST",
          body: { latitude, longitude, accuracy },
        });
        if (!res.ok) {
          setOutdoorStatus("GPS Error", res.data.error || "Could not evaluate GPS coordinates.", "badge-danger");
          return;
        }
        const d = res.data;
        const accStr = d.accuracy_m !== null ? `±${d.accuracy_m} m accuracy` : "accuracy unavailable";
        setOutdoorStatus(
          "GPS Detected",
          `Outdoor coordinates: ${d.latitude}, ${d.longitude} (${accStr}). Permission: Granted. Note: GPS cannot pinpoint indoor rooms or floors.`,
          "badge-navy"
        );
        // Strictly preserve honest indoor state unless a landmark was already confirmed
        if (state.startSource !== "Camera Landmark Identified") {
          setIndoorStatus("Indoor Location Unavailable", d.indoor_message);
        }
        renderNearbyBuildings(d.nearby_buildings || []);
        CP.toast("Outdoor GPS detected. Confirm your indoor room/floor manually or via Camera.", "info");
      },
      (err) => {
        els["gps-detect-btn"].disabled = false;
        els["gps-detect-btn"].textContent = "Detect My Current Location";
        let msg = "Location detection failed.";
        let badge = "Permission Denied";
        if (err.code === err.PERMISSION_DENIED) {
          badge = "Permission Denied";
          msg = "Location permission was denied. Please enable location access in browser settings or select your starting location manually.";
        } else if (err.code === err.POSITION_UNAVAILABLE) {
          badge = "Position Unavailable";
          msg = "GPS position is currently unavailable on this device. Please select your starting location manually.";
        } else if (err.code === err.TIMEOUT) {
          badge = "Timed Out";
          msg = "Location request timed out. Try again or select your starting location manually.";
        }
        setOutdoorStatus(badge, msg, "badge-danger");
        if (state.startSource !== "Camera Landmark Identified") {
          setIndoorStatus("Indoor Location Unavailable", "Indoor location not identified. Please select your starting location manually.");
        }
        CP.toast(badge + " — use manual selection.", "warn");
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 30000 }
    );
  }

  function renderNearbyBuildings(list) {
    els["nearby-card"].style.display = "block";
    if (!list.length) {
      els["nearby-list"].innerHTML = `<p class="text-sm text-muted" style="margin:0;">No nearby buildings available.</p>`;
      return;
    }
    els["nearby-list"].innerHTML = list.map((b) => `
      <div class="search-item" data-bid="${b.building_id}" style="border-radius:8px;margin-bottom:4px;">
        <div>
          <strong>${CP.escapeHtml(b.name)}</strong>
          <small>${CP.escapeHtml(b.category)} · ${b.distance_m >= 1000 ? (b.distance_m / 1000).toFixed(2) + " km" : b.distance_m + " m"} away</small>
        </div>
        ${b.within_campus_radius ? `<span class="badge badge-teal">Nearby</span>` : `<span class="badge badge-grey">${b.distance_m >= 1000 ? (b.distance_m / 1000).toFixed(1) + " km" : Math.round(b.distance_m) + " m"}</span>`}
      </div>
    `).join("");
    els["nearby-list"].querySelectorAll("[data-bid]").forEach((btn) => {
      btn.addEventListener("click", () => {
        els["start-building"].value = btn.dataset.bid;
        onBuildingChange();
      });
    });
  }

  async function loadBuildings() {
    CP.clearLastPosition();
    const res = await CP.apiFetch("/api/buildings?include_demo=0");
    if (!res.ok) return;
    state.buildings = res.data.buildings || [];
    els["stat-buildings"].textContent = state.buildings.length;

    if (!state.buildings.length) {
      els["start-building"].innerHTML = `<option value="">Select a building</option>`;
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
    if (urlBid && state.buildings.some((b) => b.id === urlBid)) {
      els["start-building"].value = String(urlBid);
      await onBuildingChange();
    } else {
      els["start-floor"].innerHTML = `<option value="">Select a floor</option>`;
      els["start-location"].innerHTML = `<option value="">Your location has not been identified yet</option>`;
      els["dest-floor"].innerHTML = `<option value="">Select a floor</option>`;
      els["dest-location"].innerHTML = `<option value="">Select a destination</option>`;
    }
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
      els["start-chosen-badge"].textContent = "Not Selected";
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
      const res = await CP.apiFetch(`/api/destinations/search?building_id=${state.selectedBuildingId}&q=${encodeURIComponent(q)}`);
      if (!res.ok) return;
      const rooms = (res.data.rooms || []).filter((r) => r.node_id);
      if (!rooms.length) {
        els["dest-search-results"].innerHTML = `<div class="search-item" style="cursor:default;"><span>No matching rooms found for "${CP.escapeHtml(q)}"</span></div>`;
      } else {
        els["dest-search-results"].innerHTML = rooms.map((r) => `
          <button type="button" class="search-item" data-node="${r.node_id}" data-floor="${r.floor_id}">
            <div>
              <strong>${CP.escapeHtml(r.name)}</strong>
              <small>${CP.escapeHtml(r.room_type)} · ${CP.escapeHtml(r.floor_label)}${r.code ? " · " + CP.escapeHtml(r.code) : ""}</small>
            </div>
            <span class="badge ${r.is_accessible ? "badge-teal" : "badge-grey"}">${r.is_accessible ? "Accessible" : "Stairs"}</span>
          </button>
        `).join("");
        els["dest-search-results"].querySelectorAll("[data-node]").forEach((btn) => {
          btn.addEventListener("click", () => {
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
      els["planner-error"].textContent = "Please select a starting location (or scan a landmark) first.";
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
    els["gps-detect-btn"].addEventListener("click", detectGPS);
    els["start-building"].addEventListener("change", () => onBuildingChange());
    els["start-floor"].addEventListener("change", () => populateStartLocations());
    els["start-location"].addEventListener("change", () => {
      const opt = els["start-location"].selectedOptions[0];
      if (opt && opt.value) {
        const floorOpt = els["start-floor"].selectedOptions[0];
        setIndoorStatus("Manually Selected", `${opt.textContent} · ${floorOpt ? floorOpt.textContent : ""}`);
        els["start-chosen-badge"].className = "badge badge-amber";
        els["start-chosen-badge"].textContent = "Manually Selected";
      }
    });
    els["clear-position-btn"].addEventListener("click", () => {
      CP.clearLastPosition();
      els["start-location"].value = "";
      els["start-chosen-badge"].className = "badge badge-amber";
      els["start-chosen-badge"].textContent = "Not Selected";
      setIndoorStatus("Indoor Location Unavailable", "Indoor location not identified. Please select your starting location manually.");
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
