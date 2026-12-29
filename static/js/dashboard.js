/* CognitivePath Dashboard controller
 * - Automatic outdoor location + building match + QR-verified indoor start
 * - Symmetric, independent Building -> Floor -> Room / Landmark pickers for BOTH Starting Location & Destination
 * - Zero fake/demo data: strictly loads actual Supabase records via existing APIs
 */
(function () {
  const MAX_QR_AGE_MS = 4 * 60 * 60 * 1000; // 4 hours for cached verified QR/landmark indoor position

  const state = {
    buildings: [],
    catalogCache: {}, // buildingId -> { floors: [], items: [] }
    favorites: [],
    gpsCoords: null,
    matchedBuilding: null,
    manualStartExpanded: false,
    manualDestExpanded: false,
    start: {
      buildingId: null,
      blockId: null,
      floorId: null,
      nodeId: "",
      roomId: null,
      label: "",
      source: "Not Selected",
    },
    dest: {
      buildingId: null,
      blockId: null,
      floorId: null,
      nodeId: "",
      roomId: null,
      label: "",
    },
    picker: {
      mode: "dest", // "start" | "dest"
      buildingId: null,
      blockId: null,
      floorId: null,
    },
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
      "start-browse-btn", "start-building", "start-block-wrap", "start-block", "start-floor", "start-location", "start-chosen-badge",
      "dest-subtitle", "change-dest-btn", "dest-location-summary",
      "dest-summary-building", "dest-summary-floor", "dest-summary-room",
      "manual-dest-controls", "dest-browse-btn", "dest-clear-btn",
      "dest-search", "dest-search-results", "dest-building", "dest-block-wrap", "dest-block", "dest-floor", "dest-location",
      "dest-chosen-badge", "dash-accessible", "toggle-fav-btn", "plan-route-btn",
      "route-action-hint", "planner-error", "planner-cross-building", "match-start-building-btn",
      "favorites-list", "recent-history", "nearby-card", "nearby-list",
      "location-picker-modal", "lp-modal-eyebrow", "lp-modal-title", "lp-close-btn",
      "lp-search", "lp-search-mode", "lp-search-list", "lp-browse-mode",
      "lp-buildings", "lp-blocks-wrap", "lp-blocks", "lp-floor-step-label", "lp-item-step-label", "lp-floors", "lp-items",
    ].forEach((id) => { els[id] = document.getElementById(id); });
  }

  function formatFloorLabel(floor) {
    if (!floor) return "—";
    const blk = floor.block_name ? `${floor.block_name} · ` : "";
    const lvl = floor.floor_number !== null && floor.floor_number !== undefined ? ` (Level ${floor.floor_number})` : "";
    return `${blk}${floor.label || "Floor"}${lvl}`;
  }

  function getBuildingById(bid) {
    return state.buildings.find((b) => Number(b.id) === Number(bid)) || null;
  }

  function formatBuildingOption(b) {
    const cityTag = b.city ? ` · ${b.city}` : "";
    const fc = Number(b.floor_count || 0);
    return `${b.name}${cityTag} (${fc} floor${fc === 1 ? "" : "s"})`;
  }

  function normalizeNavItems(rooms, landmarks) {
    const items = [];
    const roomNodeIds = new Set();

    (rooms || []).forEach((r) => {
      if (!r || !r.node_id) return;
      roomNodeIds.add(Number(r.node_id));
      items.push({
        kind: "room",
        id: r.id,
        roomId: r.id,
        nodeId: String(r.node_id),
        buildingId: Number(r.building_id),
        buildingName: r.building_name || "",
        blockId: r.block_id || null,
        blockName: r.block_name || "",
        floorId: Number(r.floor_id),
        floorNumber: r.floor_number,
        floorLabel: r.floor_label || "",
        name: r.name || "Unnamed Room",
        code: r.code || "",
        typeLabel: r.room_type || "room",
        isAccessible: Boolean(r.is_accessible),
      });
    });

    (landmarks || []).forEach((lm) => {
      if (!lm || !lm.node_id) return;
      if (roomNodeIds.has(Number(lm.node_id))) return;
      items.push({
        kind: "landmark",
        id: lm.id,
        roomId: null,
        nodeId: String(lm.node_id),
        buildingId: Number(lm.building_id),
        buildingName: lm.building_name || "",
        blockId: lm.block_id || null,
        blockName: lm.block_name || "",
        floorId: Number(lm.floor_id),
        floorNumber: lm.floor_number,
        floorLabel: lm.floor_label || "",
        name: lm.name || "Landmark",
        code: lm.sign_text || "",
        typeLabel: `landmark · ${lm.landmark_type || "sign"}`,
        isAccessible: true,
      });
    });

    items.sort((a, b) => {
      const fa = (a.blockName || "").localeCompare(b.blockName || "");
      if (fa !== 0) return fa;
      const fn = (a.floorNumber || 0) - (b.floorNumber || 0);
      if (fn !== 0) return fn;
      return a.name.localeCompare(b.name);
    });
    return items;
  }

  function formatItemOption(it) {
    const code = it.code ? ` (${it.code})` : "";
    const kind = it.kind === "landmark" ? " [Landmark]" : "";
    return `${it.name}${code}${kind}`;
  }

  async function ensureBuildingCatalog(buildingId) {
    const bid = Number(buildingId);
    if (!bid) return { blocks: [], floors: [], items: [] };
    if (state.catalogCache[bid]) return state.catalogCache[bid];

    const [blkRes, fRes, dRes] = await Promise.all([
      CP.apiFetch(`/api/buildings/${bid}/blocks`),
      CP.apiFetch(`/api/buildings/${bid}/floors`),
      CP.apiFetch(`/api/destinations/search?building_id=${bid}&include_circulation=1`),
    ]);
    const blocks = blkRes.ok ? (blkRes.data.blocks || []) : [];
    const floors = fRes.ok ? (fRes.data.floors || []) : [];
    const items = dRes.ok ? normalizeNavItems(dRes.data.rooms || [], dRes.data.landmarks || []) : [];
    state.catalogCache[bid] = { blocks, floors, items };
    return state.catalogCache[bid];
  }

  function populateBlockSelect(wrapEl, selectEl, blocks, selectedBlockId) {
    if (!wrapEl || !selectEl) return;
    if (!blocks || !blocks.length) {
      wrapEl.style.display = "none";
      selectEl.innerHTML = "";
      selectEl.value = "";
      return;
    }
    wrapEl.style.display = "block";
    selectEl.disabled = false;
    selectEl.innerHTML = `<option value="">All blocks / wings</option>` + blocks.map((blk) => {
      const code = blk.code ? ` (${blk.code})` : "";
      return `<option value="${blk.id}">${CP.escapeHtml(blk.name + code)}</option>`;
    }).join("");
    selectEl.value = selectedBlockId && blocks.some((b) => Number(b.id) === Number(selectedBlockId))
      ? String(selectedBlockId)
      : "";
  }

  function getFilteredFloors(floors, blockId) {
    if (!blockId) return floors || [];
    return (floors || []).filter((f) => Number(f.block_id) === Number(blockId));
  }

  function populateBuildingSelect(selectEl, selectedId) {
    if (!state.buildings.length) {
      selectEl.innerHTML = `<option value="">No registered buildings available</option>`;
      selectEl.disabled = true;
      return;
    }
    selectEl.disabled = false;
    selectEl.innerHTML = `<option value="">Select a building</option>` + state.buildings.map(
      (b) => `<option value="${b.id}">${CP.escapeHtml(formatBuildingOption(b))}</option>`
    ).join("");
    selectEl.value = selectedId && getBuildingById(selectedId) ? String(selectedId) : "";
  }

  function populateFloorSelect(selectEl, floors, selectedFloorId, buildingSelected) {
    if (!buildingSelected) {
      selectEl.innerHTML = `<option value="">Select a building first</option>`;
      selectEl.value = "";
      selectEl.disabled = true;
      return;
    }
    if (!floors.length) {
      selectEl.innerHTML = `<option value="">No registered floors for this building</option>`;
      selectEl.value = "";
      selectEl.disabled = true;
      return;
    }
    selectEl.disabled = false;
    selectEl.innerHTML = `<option value="">Select a floor</option>` + floors.map(
      (f) => `<option value="${f.id}">${CP.escapeHtml(formatFloorLabel(f))}</option>`
    ).join("");
    selectEl.value = selectedFloorId && floors.some((f) => Number(f.id) === Number(selectedFloorId))
      ? String(selectedFloorId)
      : "";
  }

  function populateItemSelect(mode) {
    const isStart = mode === "start";
    const selectEl = isStart ? els["start-location"] : els["dest-location"];
    const cur = isStart ? state.start : state.dest;
    const other = isStart ? state.dest : state.start;

    if (!cur.buildingId) {
      selectEl.innerHTML = `<option value="">Select a building first</option>`;
      selectEl.value = "";
      selectEl.disabled = true;
      return;
    }
    if (!cur.floorId) {
      selectEl.innerHTML = `<option value="">Select a floor first</option>`;
      selectEl.value = "";
      selectEl.disabled = true;
      return;
    }
    const cat = state.catalogCache[cur.buildingId] || { items: [] };
    const itemsOnFloor = cat.items.filter((it) => Number(it.floorId) === Number(cur.floorId));
    if (!itemsOnFloor.length) {
      selectEl.innerHTML = `<option value="">No registered rooms or landmarks on this floor</option>`;
      selectEl.value = "";
      selectEl.disabled = true;
      return;
    }
    selectEl.disabled = false;
    const placeholder = isStart ? "— Select starting room or landmark —" : "— Select destination room or landmark —";
    const oppositeTag = isStart ? " — Selected as Destination" : " — Selected as Starting Point";

    selectEl.innerHTML = `<option value="">${placeholder}</option>` + itemsOnFloor.map((it) => {
      const sameAsOther = Boolean(
        other.buildingId && other.nodeId &&
        Number(other.buildingId) === Number(cur.buildingId) &&
        String(other.nodeId) === String(it.nodeId)
      );
      const roomAttr = it.roomId ? ` data-room-id="${it.roomId}"` : "";
      const disabledAttr = sameAsOther ? " disabled" : "";
      const label = formatItemOption(it) + (sameAsOther ? oppositeTag : "");
      return `<option value="${CP.escapeHtml(it.nodeId)}" data-label="${CP.escapeHtml(it.name)}"${roomAttr}${disabledAttr}>${CP.escapeHtml(label)}</option>`;
    }).join("");

    selectEl.value = cur.nodeId && itemsOnFloor.some((it) => String(it.nodeId) === String(cur.nodeId))
      ? String(cur.nodeId)
      : "";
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
    state.start.source = isNeutral ? "Not Selected" : sourceLabel;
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
    if (hideManual && !state.manualStartExpanded) {
      els["manual-start-controls"].style.display = "none";
      els["change-location-btn"].textContent = "Change Location";
    } else {
      els["manual-start-controls"].style.display = "block";
      els["change-location-btn"].textContent = hasAny && state.manualStartExpanded ? "Hide Manual" : "Change Location";
    }
  }

  function updateDestSummary({ hideManual = false } = {}) {
    const b = getBuildingById(state.dest.buildingId);
    const cat = state.dest.buildingId ? state.catalogCache[state.dest.buildingId] : null;
    const f = cat ? cat.floors.find((x) => Number(x.id) === Number(state.dest.floorId)) : null;
    const hasAny = Boolean(state.dest.buildingId || state.dest.nodeId);

    els["dest-location-summary"].style.display = hasAny ? "block" : "none";
    els["dest-summary-building"].textContent = b ? b.name : "—";
    els["dest-summary-floor"].textContent = f ? formatFloorLabel(f) : (state.dest.buildingId ? "Select below" : "—");
    els["dest-summary-room"].textContent = state.dest.nodeId ? (state.dest.label || "Selected") : (state.dest.floorId ? "Select below" : "—");
    els["dest-clear-btn"].style.display = hasAny ? "inline-flex" : "none";
    els["change-dest-btn"].style.display = state.dest.nodeId ? "inline-flex" : "none";

    if (state.dest.nodeId) {
      els["dest-chosen-badge"].className = "badge badge-teal";
      els["dest-chosen-badge"].textContent = "Selected";
      els["dest-subtitle"].textContent = "Destination ready for route calculation";
      const isFav = state.dest.roomId && state.favorites.some((fav) => Number(fav.id) === Number(state.dest.roomId));
      els["toggle-fav-btn"].textContent = isFav ? "★ Saved" : "☆ Save Favourite";
    } else if (state.dest.buildingId) {
      els["dest-chosen-badge"].className = "badge badge-amber";
      els["dest-chosen-badge"].textContent = "Select Floor / Room";
      els["dest-subtitle"].textContent = "Choose a floor and destination room or landmark";
      els["toggle-fav-btn"].textContent = "☆ Save Favourite";
    } else {
      els["dest-chosen-badge"].className = "badge badge-navy";
      els["dest-chosen-badge"].textContent = "Not Selected";
      els["dest-subtitle"].textContent = "Browse registered buildings, floors, rooms, or landmarks";
      els["toggle-fav-btn"].textContent = "☆ Save Favourite";
    }

    if (hideManual && state.dest.nodeId && !state.manualDestExpanded) {
      els["manual-dest-controls"].style.display = "none";
      els["change-dest-btn"].textContent = "Change Destination";
    } else {
      els["manual-dest-controls"].style.display = "block";
      els["change-dest-btn"].textContent = state.dest.nodeId && state.manualDestExpanded ? "Hide Controls" : "Change Destination";
    }
  }

  function updateRouteActionState() {
    const errBox = els["planner-error"];
    const crossBox = els["planner-cross-building"];
    const hint = els["route-action-hint"];
    const btn = els["plan-route-btn"];

    errBox.style.display = "none";
    crossBox.style.display = "none";

    const hasStart = Boolean(state.start.buildingId && state.start.nodeId);
    const hasDest = Boolean(state.dest.buildingId && state.dest.nodeId);

    if (!state.buildings.length) {
      btn.disabled = true;
      hint.textContent = "No registered buildings are available yet for indoor routing.";
      return;
    }

    if (!hasStart && !hasDest) {
      btn.disabled = true;
      hint.textContent = "Select a starting location and a different destination to calculate your route.";
      return;
    }
    if (!hasStart) {
      btn.disabled = true;
      hint.textContent = "Select your starting location (Building → Floor → Room / Landmark) or scan a QR code.";
      return;
    }
    if (!hasDest) {
      btn.disabled = true;
      hint.textContent = "Select your destination (Building → Floor → Room / Landmark).";
      return;
    }

    if (Number(state.start.buildingId) !== Number(state.dest.buildingId)) {
      const sb = getBuildingById(state.start.buildingId);
      const db = getBuildingById(state.dest.buildingId);
      btn.disabled = true;
      hint.textContent = "Indoor routing connects floors and blocks within one building.";
      errBox.textContent = `Starting location is in ${sb ? sb.name : "another building"} and destination is in ${db ? db.name : "a different building"}. Match the starting building to calculate an indoor route, or use Outdoor Navigation.`;
      errBox.style.display = "flex";
      els["match-start-building-btn"].textContent = `Switch Start Building to ${db ? db.name : "Destination"}`;
      crossBox.style.display = "flex";
      return;
    }

    if (String(state.start.nodeId) === String(state.dest.nodeId)) {
      btn.disabled = true;
      hint.textContent = "Choose two different locations to calculate a route.";
      errBox.textContent = "Starting location and destination cannot be the same room or landmark.";
      errBox.style.display = "flex";
      return;
    }

    btn.disabled = false;
    hint.textContent = "Ready — click Calculate Route to open step-by-step indoor guidance.";
  }

  function refreshMutualOptionLocks() {
    if (state.start.buildingId && state.start.floorId) populateItemSelect("start");
    if (state.dest.buildingId && state.dest.floorId) populateItemSelect("dest");
  }

  async function selectStartBuilding(buildingId, savedPos = null) {
    const bid = Number(buildingId) || null;
    state.start.buildingId = bid;
    state.start.blockId = null;
    state.start.floorId = null;
    state.start.nodeId = "";
    state.start.roomId = null;
    state.start.label = "";

    els["start-building"].value = bid ? String(bid) : "";
    if (!bid) {
      populateBlockSelect(els["start-block-wrap"], els["start-block"], [], null);
      populateFloorSelect(els["start-floor"], [], null, false);
      populateItemSelect("start");
      updateRouteActionState();
      return;
    }

    const cat = await ensureBuildingCatalog(bid);
    if (savedPos && savedPos.floor_id) {
      const fMatch = cat.floors.find((f) => Number(f.id) === Number(savedPos.floor_id));
      if (fMatch && fMatch.block_id) state.start.blockId = Number(fMatch.block_id);
    }
    populateBlockSelect(els["start-block-wrap"], els["start-block"], cat.blocks, state.start.blockId);
    const visFloors = getFilteredFloors(cat.floors, state.start.blockId);
    populateFloorSelect(els["start-floor"], visFloors, savedPos ? savedPos.floor_id : null, true);

    if (savedPos && savedPos.floor_id && visFloors.some((f) => Number(f.id) === Number(savedPos.floor_id))) {
      state.start.floorId = Number(savedPos.floor_id);
      const item = cat.items.find(
        (it) => Number(it.floorId) === state.start.floorId && String(it.nodeId) === String(savedPos.node_id)
      );
      if (item) {
        state.start.nodeId = String(item.nodeId);
        state.start.roomId = item.roomId;
        state.start.label = item.name;
        state.start.source = savedPos.source || "Camera Landmark Identified";
      }
    }
    populateItemSelect("start");
    refreshMutualOptionLocks();
    updateRouteActionState();
  }

  async function selectDestBuilding(buildingId, targetFloorId = null, targetNodeId = null) {
    const bid = Number(buildingId) || null;
    state.dest.buildingId = bid;
    state.dest.blockId = null;
    state.dest.floorId = null;
    state.dest.nodeId = "";
    state.dest.roomId = null;
    state.dest.label = "";

    els["dest-building"].value = bid ? String(bid) : "";
    if (!bid) {
      populateBlockSelect(els["dest-block-wrap"], els["dest-block"], [], null);
      populateFloorSelect(els["dest-floor"], [], null, false);
      populateItemSelect("dest");
      updateDestSummary();
      refreshMutualOptionLocks();
      updateRouteActionState();
      return;
    }

    const cat = await ensureBuildingCatalog(bid);
    let resolvedFloorId = targetFloorId ? Number(targetFloorId) : null;
    if (!resolvedFloorId && targetNodeId) {
      const itMatch = cat.items.find((it) => String(it.nodeId) === String(targetNodeId));
      if (itMatch) resolvedFloorId = Number(itMatch.floorId);
    }
    if (resolvedFloorId) {
      const fMatch = cat.floors.find((f) => Number(f.id) === resolvedFloorId);
      if (fMatch && fMatch.block_id) state.dest.blockId = Number(fMatch.block_id);
    }

    populateBlockSelect(els["dest-block-wrap"], els["dest-block"], cat.blocks, state.dest.blockId);
    const visFloors = getFilteredFloors(cat.floors, state.dest.blockId);
    populateFloorSelect(els["dest-floor"], visFloors, resolvedFloorId, true);

    if (resolvedFloorId && visFloors.some((f) => Number(f.id) === resolvedFloorId)) {
      state.dest.floorId = resolvedFloorId;
      if (targetNodeId) {
        const item = cat.items.find(
          (it) => Number(it.floorId) === state.dest.floorId && String(it.nodeId) === String(targetNodeId)
        );
        if (item) {
          state.dest.nodeId = String(item.nodeId);
          state.dest.roomId = item.roomId;
          state.dest.label = item.name;
        }
      }
    }

    populateItemSelect("dest");
    updateDestSummary({ hideManual: Boolean(state.dest.nodeId) });
    refreshMutualOptionLocks();
    updateRouteActionState();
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
      if (!isAuto) CP.toast("Location Services are not supported in this browser.", "error");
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

        if (matched && getBuildingById(matched.building_id)) {
          const matchVerified = verified && Number(verified.building_id) === Number(matched.building_id) ? verified : null;
          await selectStartBuilding(matched.building_id, matchVerified);

          if (matchVerified && state.start.nodeId) {
            const cat = state.catalogCache[state.start.buildingId];
            const fObj = cat ? cat.floors.find((f) => Number(f.id) === Number(state.start.floorId)) : null;
            els["start-chosen-badge"].className = "badge badge-teal";
            els["start-chosen-badge"].textContent = "Auto + QR Verified";
            setIndoorStatus(
              "Camera Landmark Identified",
              `${matched.name} · ${formatFloorLabel(fObj)} · ${state.start.label}`
            );
            updateAutoSummary({
              buildingName: matched.name,
              floorName: fObj ? formatFloorLabel(fObj) : (matchVerified.floor_label || "Verified"),
              roomName: state.start.label || matchVerified.label || "Verified",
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
          // Convenience: pre-select Destination Building ONLY if user hasn't picked one yet
          if (!state.dest.buildingId) {
            await selectDestBuilding(matched.building_id);
          }
          if (!isAuto) CP.toast(`Detected ${matched.name} automatically.`, "info");
        } else if (verified && getBuildingById(verified.building_id)) {
          await selectStartBuilding(verified.building_id, verified);
          const b = getBuildingById(verified.building_id);
          const cat = state.catalogCache[verified.building_id];
          const fObj = cat ? cat.floors.find((f) => Number(f.id) === Number(state.start.floorId)) : null;
          updateAutoSummary({
            buildingName: b ? b.name : "Verified Building",
            floorName: fObj ? formatFloorLabel(fObj) : (verified.floor_label || "Verified Floor"),
            roomName: state.start.label || verified.label || "Verified Room",
            showQrPrompt: false,
            buildingId: verified.building_id,
            hideManual: true,
            subtitle: "Verified from your recent QR / landmark scan",
          });
          if (!state.dest.buildingId) {
            await selectDestBuilding(verified.building_id);
          }
        } else {
          if (state.start.source !== "Camera Landmark Identified") {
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
        state.manualStartExpanded = true;
        await selectStartBuilding(Number(btn.dataset.bid));
        const b = getBuildingById(btn.dataset.bid);
        updateAutoSummary({
          buildingName: b ? b.name : "Selected Building",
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
    const res = await CP.apiFetch("/api/buildings?include_demo=0");
    if (!res.ok) {
      els["stat-buildings"].textContent = "0";
      populateBuildingSelect(els["start-building"], null);
      populateBuildingSelect(els["dest-building"], null);
      updateRouteActionState();
      return;
    }
    state.buildings = res.data.buildings || [];
    els["stat-buildings"].textContent = String(state.buildings.length);

    populateBuildingSelect(els["start-building"], null);
    populateBuildingSelect(els["dest-building"], null);
    populateFloorSelect(els["start-floor"], [], null, false);
    populateFloorSelect(els["dest-floor"], [], null, false);
    populateItemSelect("start");
    populateItemSelect("dest");

    if (!state.buildings.length) {
      els["start-chosen-badge"].className = "badge badge-grey";
      els["start-chosen-badge"].textContent = "No Buildings";
      els["start-subtitle"].textContent = "No registered buildings are available yet.";
      els["dest-chosen-badge"].className = "badge badge-grey";
      els["dest-chosen-badge"].textContent = "No Destinations";
      els["dest-subtitle"].textContent = "No registered destinations exist yet.";
      updateRouteActionState();
      return;
    }

    const urlBid = Number(new URLSearchParams(window.location.search).get("building_id") || 0);
    const verified = getVerifiedIndoorPosition();
    if (urlBid && getBuildingById(urlBid)) {
      await selectStartBuilding(urlBid, verified && Number(verified.building_id) === urlBid ? verified : null);
      await selectDestBuilding(urlBid);
    } else if (verified && getBuildingById(verified.building_id)) {
      await selectStartBuilding(verified.building_id, verified);
      await selectDestBuilding(verified.building_id);
      const b = getBuildingById(verified.building_id);
      const cat = state.catalogCache[verified.building_id];
      const fObj = cat ? cat.floors.find((f) => Number(f.id) === Number(state.start.floorId)) : null;
      updateAutoSummary({
        buildingName: b ? b.name : "Verified Building",
        floorName: fObj ? formatFloorLabel(fObj) : (verified.floor_label || "Verified Floor"),
        roomName: state.start.label || verified.label || "Verified Room",
        showQrPrompt: false,
        buildingId: verified.building_id,
        hideManual: true,
        subtitle: "Verified from your recent QR / landmark scan",
      });
    }

    updateDestSummary();
    updateRouteActionState();
    detectGPS({ auto: true });
  }

  // ---------------- Inline Destination Quick Search ----------------
  let searchTimer = null;
  function handleDestSearch() {
    clearTimeout(searchTimer);
    const q = els["dest-search"].value.trim();
    if (!q) {
      els["dest-search-results"].style.display = "none";
      return;
    }
    searchTimer = setTimeout(async () => {
      const res = await CP.apiFetch(`/api/destinations/search?q=${encodeURIComponent(q)}`);
      if (!res.ok) return;
      const items = normalizeNavItems(res.data.rooms || [], res.data.landmarks || []);
      if (!items.length) {
        els["dest-search-results"].innerHTML = `<div class="search-item" style="cursor:default;"><span>No matching registered destinations found for "${CP.escapeHtml(q)}".</span></div>`;
      } else {
        els["dest-search-results"].innerHTML = items.slice(0, 30).map((it) => {
          const sameAsStart = Boolean(
            state.start.buildingId && state.start.nodeId &&
            Number(state.start.buildingId) === Number(it.buildingId) &&
            String(state.start.nodeId) === String(it.nodeId)
          );
          const blk = it.blockName ? ` · ${CP.escapeHtml(it.blockName)}` : "";
          const code = it.code ? ` · ${CP.escapeHtml(it.code)}` : "";
          return `
            <button type="button" class="search-item" data-bid="${it.buildingId}" data-fid="${it.floorId}" data-node="${CP.escapeHtml(it.nodeId)}"${sameAsStart ? " disabled style='opacity:0.55;cursor:not-allowed;'" : ""}>
              <div>
                <strong>${CP.escapeHtml(it.name)}</strong>
                <small>${CP.escapeHtml(it.buildingName)}${blk} · ${CP.escapeHtml(it.floorLabel)} · ${CP.escapeHtml(it.typeLabel)}${code}</small>
              </div>
              <span class="badge ${sameAsStart ? "badge-amber" : (it.isAccessible ? "badge-teal" : "badge-grey")}">${sameAsStart ? "Starting Point" : (it.isAccessible ? "Accessible" : "Stairs")}</span>
            </button>`;
        }).join("");
        els["dest-search-results"].querySelectorAll("[data-node]:not([disabled])").forEach((btn) => {
          btn.addEventListener("click", async () => {
            state.manualDestExpanded = false;
            await selectDestBuilding(Number(btn.dataset.bid), Number(btn.dataset.fid), btn.dataset.node);
            els["dest-search-results"].style.display = "none";
            els["dest-search"].value = "";
            CP.toast(`Destination set: ${state.dest.label || "Selected"}.`);
          });
        });
      }
      els["dest-search-results"].style.display = "block";
    }, 220);
  }

  // ---------------- Reusable Browse / Search Modal (Start & Destination) ----------------
  function closeLocationPicker() {
    els["location-picker-modal"].classList.remove("open");
  }

  async function openLocationPicker(mode) {
    state.picker.mode = mode === "start" ? "start" : "dest";
    const isStart = state.picker.mode === "start";
    const cur = isStart ? state.start : state.dest;

    els["lp-modal-eyebrow"].textContent = isStart ? "Starting Location" : "Destination";
    els["lp-modal-title"].textContent = isStart ? "Browse / Search Starting Location" : "Browse / Search Destination";
    els["lp-search"].value = "";
    els["lp-search-mode"].style.display = "none";
    els["lp-browse-mode"].style.display = "block";

    state.picker.buildingId = cur.buildingId || (state.buildings[0] ? Number(state.buildings[0].id) : null);
    state.picker.blockId = cur.blockId || null;
    state.picker.floorId = cur.floorId || null;

    els["location-picker-modal"].classList.add("open");
    await renderPickerBrowse();
    els["lp-search"].focus();
  }

  function renderPickerItemRow(it, isStart) {
    const other = isStart ? state.dest : state.start;
    const cur = isStart ? state.start : state.dest;
    const isSameAsOther = Boolean(
      other.buildingId && other.nodeId &&
      Number(other.buildingId) === Number(it.buildingId) &&
      String(other.nodeId) === String(it.nodeId)
    );
    const isCurrent = Boolean(
      cur.buildingId && cur.nodeId &&
      Number(cur.buildingId) === Number(it.buildingId) &&
      String(cur.nodeId) === String(it.nodeId)
    );
    const blk = it.blockName ? ` · ${CP.escapeHtml(it.blockName)}` : "";
    const code = it.code ? ` (${CP.escapeHtml(it.code)})` : "";
    const btnText = isSameAsOther
      ? (isStart ? "Already Destination" : "Already Start")
      : (isCurrent ? "Selected" : "Select");

    return `
      <div class="loc-picker-item${isCurrent ? " selected" : ""}${isSameAsOther ? " disabled" : ""}">
        <div>
          <div style="font-weight:700;font-size:0.9rem;">${CP.escapeHtml(it.name)}${code}</div>
          <div class="text-xs text-muted">
            ${CP.escapeHtml(it.buildingName)}${blk} · ${CP.escapeHtml(it.floorLabel)} · ${CP.escapeHtml(it.typeLabel)}
          </div>
          <div class="mt-1">
            <span class="badge ${it.isAccessible ? "badge-teal" : "badge-grey"}" style="font-size:0.64rem;">${it.isAccessible ? "Accessible" : "Stairs"}</span>
            ${it.kind === "landmark" ? `<span class="badge badge-navy" style="font-size:0.64rem;margin-left:4px;">Landmark</span>` : ""}
          </div>
        </div>
        <button type="button" class="btn ${isCurrent ? "btn-navy" : "btn-primary"} btn-sm"
                data-lp-bid="${it.buildingId}" data-lp-fid="${it.floorId}" data-lp-node="${CP.escapeHtml(it.nodeId)}"
                ${isSameAsOther ? "disabled" : ""}>
          ${CP.escapeHtml(btnText)}
        </button>
      </div>`;
  }

  function bindPickerSelectButtons(container) {
    container.querySelectorAll("[data-lp-node]:not([disabled])").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const bid = Number(btn.dataset.lpBid);
        const fid = Number(btn.dataset.lpFid);
        const nid = btn.dataset.lpNode;
        const isStart = state.picker.mode === "start";

        if (isStart) {
          state.manualStartExpanded = false;
          await selectStartBuilding(bid, { floor_id: fid, node_id: nid, source: "Manually Selected" });
          const b = getBuildingById(bid);
          const cat = state.catalogCache[bid];
          const fObj = cat ? cat.floors.find((f) => Number(f.id) === fid) : null;
          setIndoorStatus("Manually Selected", `${state.start.label} · ${formatFloorLabel(fObj)}`);
          els["start-chosen-badge"].className = "badge badge-navy";
          els["start-chosen-badge"].textContent = "Manually Selected";
          updateAutoSummary({
            buildingName: b ? b.name : "Selected Building",
            floorName: fObj ? formatFloorLabel(fObj) : "—",
            roomName: state.start.label || "Selected",
            showQrPrompt: false,
            buildingId: bid,
            hideManual: true,
            subtitle: "Manually selected starting location",
          });
          CP.toast(`Starting location set: ${state.start.label}.`);
        } else {
          state.manualDestExpanded = false;
          await selectDestBuilding(bid, fid, nid);
          CP.toast(`Destination set: ${state.dest.label}.`);
        }
        closeLocationPicker();
      });
    });
  }

  async function renderPickerBrowse() {
    if (!state.buildings.length) {
      els["lp-buildings"].innerHTML = `<div class="text-sm text-muted">No registered buildings are available yet.</div>`;
      els["lp-floors"].innerHTML = `<div class="text-xs text-muted">—</div>`;
      els["lp-items"].innerHTML = `<div class="text-sm text-muted">No registered locations exist yet.</div>`;
      return;
    }

    els["lp-buildings"].innerHTML = state.buildings.map((b) => `
      <button type="button" class="dest-chip${Number(b.id) === Number(state.picker.buildingId) ? " active" : ""}" data-lp-b="${b.id}">
        ${CP.escapeHtml(b.name)}
      </button>
    `).join("");
    els["lp-buildings"].querySelectorAll("[data-lp-b]").forEach((chip) => {
      chip.addEventListener("click", async () => {
        state.picker.buildingId = Number(chip.dataset.lpB);
        state.picker.blockId = null;
        state.picker.floorId = null;
        await renderPickerBrowse();
      });
    });

    const cat = await ensureBuildingCatalog(state.picker.buildingId);
    const hasBlocks = Boolean(cat.blocks && cat.blocks.length);
    if (hasBlocks) {
      els["lp-blocks-wrap"].style.display = "block";
      els["lp-floor-step-label"].textContent = "3. Select Floor";
      els["lp-item-step-label"].textContent = "4. Select Room / Landmark / Facility";
      els["lp-blocks"].innerHTML =
        `<button type="button" class="dest-chip${!state.picker.blockId ? " active" : ""}" data-lp-blk="">All Blocks</button>` +
        cat.blocks.map((blk) => {
          const code = blk.code ? ` (${blk.code})` : "";
          return `<button type="button" class="dest-chip${Number(blk.id) === Number(state.picker.blockId) ? " active" : ""}" data-lp-blk="${blk.id}">${CP.escapeHtml(blk.name + code)}</button>`;
        }).join("");
      els["lp-blocks"].querySelectorAll("[data-lp-blk]").forEach((chip) => {
        chip.addEventListener("click", () => {
          state.picker.blockId = chip.dataset.lpBlk ? Number(chip.dataset.lpBlk) : null;
          state.picker.floorId = null;
          renderPickerBrowse();
        });
      });
    } else {
      els["lp-blocks-wrap"].style.display = "none";
      els["lp-floor-step-label"].textContent = "2. Select Floor";
      els["lp-item-step-label"].textContent = "3. Select Room / Landmark / Facility";
    }

    const visFloors = getFilteredFloors(cat.floors, state.picker.blockId);
    if (!visFloors.length) {
      els["lp-floors"].innerHTML = `<div class="text-xs text-muted">No registered floors for this selection yet.</div>`;
      els["lp-items"].innerHTML = `<div class="text-sm text-muted">No registered rooms or landmarks exist for this selection yet.</div>`;
      return;
    }
    if (!state.picker.floorId || !visFloors.some((f) => Number(f.id) === Number(state.picker.floorId))) {
      state.picker.floorId = Number(visFloors[0].id);
    }

    els["lp-floors"].innerHTML = visFloors.map((f) => `
      <button type="button" class="dest-chip${Number(f.id) === Number(state.picker.floorId) ? " active" : ""}" data-lp-f="${f.id}">
        ${CP.escapeHtml(formatFloorLabel(f))}
      </button>
    `).join("");
    els["lp-floors"].querySelectorAll("[data-lp-f]").forEach((chip) => {
      chip.addEventListener("click", () => {
        state.picker.floorId = Number(chip.dataset.lpF);
        renderPickerBrowse();
      });
    });

    const floorItems = cat.items.filter((it) => Number(it.floorId) === Number(state.picker.floorId));
    if (!floorItems.length) {
      els["lp-items"].innerHTML = `<div class="text-sm text-muted">No registered rooms or landmarks on this floor yet.</div>`;
      return;
    }
    els["lp-items"].innerHTML = floorItems.map((it) => renderPickerItemRow(it, state.picker.mode === "start")).join("");
    bindPickerSelectButtons(els["lp-items"]);
  }

  let pickerSearchTimer = null;
  function handlePickerSearch() {
    clearTimeout(pickerSearchTimer);
    const q = els["lp-search"].value.trim();
    if (!q) {
      els["lp-search-mode"].style.display = "none";
      els["lp-browse-mode"].style.display = "block";
      return;
    }
    els["lp-search-mode"].style.display = "block";
    els["lp-browse-mode"].style.display = "none";
    els["lp-search-list"].innerHTML = `<div class="text-sm text-muted">Searching registered locations…</div>`;

    pickerSearchTimer = setTimeout(async () => {
      const res = await CP.apiFetch(`/api/destinations/search?q=${encodeURIComponent(q)}`);
      if (!res.ok) {
        els["lp-search-list"].innerHTML = `<div class="text-sm text-muted">Unable to search locations right now.</div>`;
        return;
      }
      const items = normalizeNavItems(res.data.rooms || [], res.data.landmarks || []);
      if (!items.length) {
        els["lp-search-list"].innerHTML = `<div class="text-sm text-muted">No registered buildings, floors, rooms, or landmarks matched "${CP.escapeHtml(q)}".</div>`;
        return;
      }
      els["lp-search-list"].innerHTML = items.slice(0, 40).map((it) => renderPickerItemRow(it, state.picker.mode === "start")).join("");
      bindPickerSelectButtons(els["lp-search-list"]);
    }, 200);
  }

  // ---------------- Favourites & History ----------------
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
      <button type="button" class="quick-item" data-bid="${f.building_id}" data-fid="${f.floor_id || ""}" data-node="${f.node_id || ""}">
        <strong>${CP.escapeHtml(f.name)}</strong>
        <span>${CP.escapeHtml(f.floor_label)} · ${CP.escapeHtml(f.building_name)}</span>
      </button>
    `).join("");
    els["favorites-list"].querySelectorAll("[data-node]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!btn.dataset.node) return;
        state.manualDestExpanded = false;
        await selectDestBuilding(Number(btn.dataset.bid), Number(btn.dataset.fid) || null, btn.dataset.node);
        CP.toast("Destination selected from favourites.");
      });
    });
    updateDestSummary({ hideManual: Boolean(state.dest.nodeId) });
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
    updateRouteActionState();
    if (els["plan-route-btn"].disabled) return;

    const src = state.start.source === "Camera Landmark Identified" ? state.start.source : "Manually Selected";
    const params = new URLSearchParams({
      building_id: String(state.start.buildingId),
      start_node_id: String(state.start.nodeId),
      end_node_id: String(state.dest.nodeId),
      start_source: src,
      accessible: els["dash-accessible"].checked ? "1" : "0",
    });
    window.location.href = `/navigation?${params.toString()}`;
  }

  document.addEventListener("DOMContentLoaded", () => {
    cacheEls();
    els["gps-detect-btn"].addEventListener("click", () => detectGPS({ auto: false }));
    els["start-browse-btn"].addEventListener("click", () => openLocationPicker("start"));
    els["dest-browse-btn"].addEventListener("click", () => openLocationPicker("dest"));
    els["lp-close-btn"].addEventListener("click", closeLocationPicker);
    els["lp-search"].addEventListener("input", handlePickerSearch);
    els["location-picker-modal"].addEventListener("click", (e) => {
      if (e.target === els["location-picker-modal"]) closeLocationPicker();
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && els["location-picker-modal"].classList.contains("open")) {
        closeLocationPicker();
      }
    });

    els["change-location-btn"].addEventListener("click", () => {
      state.manualStartExpanded = !state.manualStartExpanded;
      els["manual-start-controls"].style.display = state.manualStartExpanded ? "block" : "none";
      els["change-location-btn"].textContent = state.manualStartExpanded ? "Hide Manual" : "Change Location";
    });
    els["change-dest-btn"].addEventListener("click", () => {
      state.manualDestExpanded = !state.manualDestExpanded;
      els["manual-dest-controls"].style.display = state.manualDestExpanded ? "block" : "none";
      els["change-dest-btn"].textContent = state.manualDestExpanded ? "Hide Controls" : "Change Destination";
    });
    els["dest-clear-btn"].addEventListener("click", async () => {
      state.manualDestExpanded = true;
      await selectDestBuilding(null);
      els["dest-search"].value = "";
      els["dest-search-results"].style.display = "none";
    });

    // Starting Location hierarchical selects
    els["start-building"].addEventListener("change", () => selectStartBuilding(els["start-building"].value));
    els["start-block"].addEventListener("change", () => {
      state.start.blockId = Number(els["start-block"].value) || null;
      state.start.floorId = null;
      state.start.nodeId = "";
      state.start.roomId = null;
      state.start.label = "";
      const cat = state.catalogCache[state.start.buildingId] || { floors: [] };
      populateFloorSelect(els["start-floor"], getFilteredFloors(cat.floors, state.start.blockId), null, Boolean(state.start.buildingId));
      populateItemSelect("start");
      refreshMutualOptionLocks();
      updateRouteActionState();
    });
    els["start-floor"].addEventListener("change", () => {
      state.start.floorId = Number(els["start-floor"].value) || null;
      state.start.nodeId = "";
      state.start.roomId = null;
      state.start.label = "";
      populateItemSelect("start");
      refreshMutualOptionLocks();
      updateRouteActionState();
    });
    els["start-location"].addEventListener("change", () => {
      const opt = els["start-location"].selectedOptions[0];
      if (opt && opt.value) {
        state.start.nodeId = opt.value;
        state.start.roomId = opt.dataset.roomId ? Number(opt.dataset.roomId) : null;
        state.start.label = opt.dataset.label || opt.textContent;
        const b = getBuildingById(state.start.buildingId);
        const cat = state.catalogCache[state.start.buildingId];
        const fObj = cat ? cat.floors.find((f) => Number(f.id) === Number(state.start.floorId)) : null;
        setIndoorStatus("Manually Selected", `${state.start.label} · ${formatFloorLabel(fObj)}`);
        els["start-chosen-badge"].className = "badge badge-navy";
        els["start-chosen-badge"].textContent = "Manually Selected";
        updateAutoSummary({
          buildingName: b ? b.name : "Selected Building",
          floorName: fObj ? formatFloorLabel(fObj) : "—",
          roomName: state.start.label,
          showQrPrompt: false,
          buildingId: state.start.buildingId,
          hideManual: false,
          subtitle: "Manually selected starting location",
        });
      } else {
        state.start.nodeId = "";
        state.start.roomId = null;
        state.start.label = "";
      }
      refreshMutualOptionLocks();
      updateRouteActionState();
    });

    // Destination hierarchical selects (independent from Start)
    els["dest-building"].addEventListener("change", () => selectDestBuilding(els["dest-building"].value));
    els["dest-block"].addEventListener("change", () => {
      state.dest.blockId = Number(els["dest-block"].value) || null;
      state.dest.floorId = null;
      state.dest.nodeId = "";
      state.dest.roomId = null;
      state.dest.label = "";
      const cat = state.catalogCache[state.dest.buildingId] || { floors: [] };
      populateFloorSelect(els["dest-floor"], getFilteredFloors(cat.floors, state.dest.blockId), null, Boolean(state.dest.buildingId));
      populateItemSelect("dest");
      updateDestSummary();
      refreshMutualOptionLocks();
      updateRouteActionState();
    });
    els["dest-floor"].addEventListener("change", () => {
      state.dest.floorId = Number(els["dest-floor"].value) || null;
      state.dest.nodeId = "";
      state.dest.roomId = null;
      state.dest.label = "";
      populateItemSelect("dest");
      updateDestSummary();
      refreshMutualOptionLocks();
      updateRouteActionState();
    });
    els["dest-location"].addEventListener("change", () => {
      const opt = els["dest-location"].selectedOptions[0];
      if (opt && opt.value) {
        state.dest.nodeId = opt.value;
        state.dest.roomId = opt.dataset.roomId ? Number(opt.dataset.roomId) : null;
        state.dest.label = opt.dataset.label || opt.textContent;
      } else {
        state.dest.nodeId = "";
        state.dest.roomId = null;
        state.dest.label = "";
      }
      updateDestSummary();
      refreshMutualOptionLocks();
      updateRouteActionState();
    });

    els["match-start-building-btn"].addEventListener("click", async () => {
      if (!state.dest.buildingId) return;
      state.manualStartExpanded = true;
      await selectStartBuilding(state.dest.buildingId);
      const b = getBuildingById(state.dest.buildingId);
      updateAutoSummary({
        buildingName: b ? b.name : "Selected Building",
        floorName: "Select below",
        roomName: "Select below",
        showQrPrompt: true,
        buildingId: state.dest.buildingId,
        hideManual: false,
        subtitle: "Building updated to match destination — select your starting floor & room",
      });
    });

    els["clear-position-btn"].addEventListener("click", () => {
      CP.clearLastPosition();
      state.manualStartExpanded = true;
      state.start.nodeId = "";
      state.start.roomId = null;
      state.start.label = "";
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
      refreshMutualOptionLocks();
      updateRouteActionState();
    });

    els["dest-search"].addEventListener("input", handleDestSearch);
    document.addEventListener("click", (e) => {
      if (!els["dest-search"].contains(e.target) && !els["dest-search-results"].contains(e.target)) {
        els["dest-search-results"].style.display = "none";
      }
    });

    els["toggle-fav-btn"].addEventListener("click", async () => {
      if (!state.dest.roomId) {
        CP.toast("Select a registered room destination first to save it as a favourite.", "warn");
        return;
      }
      const res = await CP.apiFetch("/api/favorites", {
        method: "POST",
        body: { room_id: Number(state.dest.roomId) },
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
