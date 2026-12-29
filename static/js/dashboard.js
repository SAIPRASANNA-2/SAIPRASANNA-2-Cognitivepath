/* CognitivePath Dashboard — Explicit Outdoor & Indoor Navigation Mode Controller
 * - Keeps clean 2-step layout: 1. Starting Location -> 2. Destination (directly below)
 * - OUTDOOR mode: real India-wide search (/api/geo/destination-search?country=in) + current location
 * - INDOOR mode: strictly registered buildings with usable published indoor maps (is_ready_for_navigation)
 *     Starting Location: Option A Auto-Detect (/api/locations/indoor-detect), Option B QR Scan/Verify
 *                        (/api/landmarks/match-text), Option C Manual (Building -> Block -> Floor -> Room)
 *     Destination:       Registered Indoor-Ready Buildings ONLY (Building -> Block -> Floor -> Room)
 * - NEVER silently mixes indoor node IDs with outdoor coordinates.
 * - ZERO fake locations, ZERO fake positioning, ZERO hardcoded venues.
 */
(function () {
  const MAX_QR_AGE_MS = 4 * 60 * 60 * 1000;

  const state = {
    mode: "outdoor", // "outdoor" | "indoor"
    registeredBuildings: [],
    catalogCache: {}, // buildingId -> { blocks, floors, items }
    favorites: [],
    gpsCoords: null,
    // Strictly separate Outdoor vs Indoor state (never silently mixed!)
    outdoor: {
      start: null, // { name, address, category, lat, lon, source, isRegistered, buildingId, indoorAvailable }
      dest: null,
    },
    indoor: {
      start: null, // { buildingId, blockId, floorId, nodeId, roomId, roomLabel, source, confidenceLabel }
      dest: null,  // { buildingId, blockId, floorId, nodeId, roomId, roomLabel }
    },
    picker: {
      mode: "dest",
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
      "dash-mode-outdoor", "dash-mode-indoor", "dash-mode-desc",
      "start-mode-pill", "dest-mode-pill", "start-subtitle", "dest-subtitle",
      "start-chosen-badge", "dest-chosen-badge",
      // Outdoor panes
      "start-outdoor-pane", "start-use-gps-btn", "start-selected-card", "start-sel-name",
      "start-sel-mode-badge", "start-sel-address", "start-sel-meta", "start-sel-note",
      "start-change-btn", "start-remove-btn", "start-search-panel", "start-universal-search",
      "start-universal-status", "start-universal-results",
      "dest-outdoor-pane", "dest-selected-card", "dest-sel-name", "dest-sel-mode-badge",
      "dest-sel-address", "dest-sel-meta", "dest-sel-note", "dest-change-btn", "dest-remove-btn",
      "dest-search-panel", "dest-universal-search", "dest-universal-status", "dest-universal-results",
      // Indoor panes
      "start-indoor-pane", "indoor-auto-detect-btn", "auto-qr-link", "start-browse-btn",
      "indoor-detect-status", "indoor-qr-text", "indoor-qr-verify-btn", "indoor-qr-feedback",
      "start-indoor-summary", "start-in-sum-bldg", "start-in-sum-floor", "start-in-sum-room",
      "start-indoor-remove-btn", "start-indoor-conf", "indoor-start-empty", "start-indoor-manual-box",
      "start-in-building", "start-block-wrap", "start-block", "start-floor", "start-location",
      "dest-indoor-pane", "dest-browse-btn", "dest-indoor-summary", "dest-in-sum-bldg",
      "dest-in-sum-floor", "dest-in-sum-room", "dest-indoor-remove-btn", "indoor-dest-empty",
      "dest-indoor-manual-box", "dest-in-building", "dest-block-wrap", "dest-block",
      "dest-floor", "dest-location",
      // Shared footer & modal
      "accessible-row", "dash-accessible", "toggle-fav-btn", "plan-route-btn",
      "route-action-hint", "planner-error", "favorites-list", "recent-history",
      "nearby-card", "nearby-list",
      "location-picker-modal", "lp-modal-eyebrow", "lp-modal-title", "lp-close-btn",
      "lp-search", "lp-search-mode", "lp-search-list", "lp-browse-mode",
      "lp-buildings", "lp-blocks-wrap", "lp-blocks", "lp-floor-step-label",
      "lp-item-step-label", "lp-floors", "lp-items",
    ].forEach((id) => { els[id] = document.getElementById(id); });
  }

  function hasCoords(loc) {
    return Boolean(loc && loc.lat !== null && loc.lat !== undefined && Number.isFinite(Number(loc.lat))
      && loc.lon !== null && loc.lon !== undefined && Number.isFinite(Number(loc.lon)));
  }

  function fmtCoords(lat, lon) {
    return `${Number(lat).toFixed(5)}, ${Number(lon).toFixed(5)}`;
  }

  function fmtFloor(floor) {
    if (!floor) return "—";
    const blk = floor.block_name ? `${floor.block_name} · ` : "";
    const lvl = floor.floor_number !== null && floor.floor_number !== undefined ? ` (Level ${floor.floor_number})` : "";
    return `${blk}${floor.label || "Floor"}${lvl}`;
  }

  function getRegBuilding(bid) {
    return state.registeredBuildings.find((b) => Number(b.id) === Number(bid)) || null;
  }

  function setOutdoorBanner(label, detail, cls = "badge-navy") {
    els["outdoor-source-badge"].className = `badge ${cls}`;
    els["outdoor-source-badge"].innerHTML = `<span class="badge-dot"></span>${CP.escapeHtml(label)}`;
    if (detail) {
      els["gps-detail-text"].textContent = detail;
      els["gps-detail-text"].style.display = "block";
    }
  }

  function setTopIndoorBanner(sourceLabel, message) {
    const neutral = !sourceLabel || sourceLabel === "Not Selected";
    if (els["indoor-source-badge"]) {
      if (neutral) {
        els["indoor-source-badge"].style.display = "none";
        els["indoor-source-badge"].innerHTML = "";
      } else {
        const cls = sourceLabel === "Camera Landmark Identified" ? "badge-teal" : "badge-navy";
        els["indoor-source-badge"].style.display = "inline-flex";
        els["indoor-source-badge"].className = `badge ${cls}`;
        els["indoor-source-badge"].innerHTML = `<span class="badge-dot"></span>${CP.escapeHtml(sourceLabel)}`;
      }
    }
    if (els["location-status-text"] && message) {
      els["location-status-text"].textContent = message;
    }
    if (els["clear-position-btn"]) {
      els["clear-position-btn"].style.display = neutral ? "none" : "inline-flex";
    }
  }

  // ---------------- Mode Switching (Outdoor <-> Indoor) ----------------
  function setMode(nextMode) {
    state.mode = nextMode === "indoor" ? "indoor" : "outdoor";
    const isIndoor = state.mode === "indoor";

    els["dash-mode-outdoor"].className = `btn ${!isIndoor ? "btn-primary" : "btn-outline"} btn-sm`;
    els["dash-mode-indoor"].className = `btn ${isIndoor ? "btn-primary" : "btn-outline"} btn-sm`;
    els["dash-mode-outdoor"].setAttribute("aria-selected", String(!isIndoor));
    els["dash-mode-indoor"].setAttribute("aria-selected", String(isIndoor));

    els["start-outdoor-pane"].style.display = isIndoor ? "none" : "block";
    els["dest-outdoor-pane"].style.display = isIndoor ? "none" : "block";
    els["start-indoor-pane"].style.display = isIndoor ? "block" : "none";
    els["dest-indoor-pane"].style.display = isIndoor ? "block" : "none";
    els["accessible-row"].style.display = isIndoor ? "flex" : "none";

    els["start-mode-pill"].textContent = isIndoor ? "Indoor Location" : "Outdoor Location";
    els["dest-mode-pill"].textContent = isIndoor ? "Indoor Location" : "Outdoor Location";
    els["start-mode-pill"].className = `badge ${isIndoor ? "badge-teal" : "badge-navy"}`;
    els["dest-mode-pill"].className = `badge ${isIndoor ? "badge-teal" : "badge-navy"}`;

    els["dash-mode-desc"].textContent = isIndoor
      ? "Uses ONLY registered CognitivePath buildings with published indoor maps."
      : "Search any real-world location across India using real coordinates.";

    if (isIndoor) {
      renderIndoorPane("start");
      renderIndoorPane("dest");
    } else {
      renderOutdoorCard("start");
      renderOutdoorCard("dest");
    }
    updateRouteActionState();
  }

  // ---------------- OUTDOOR Rendering & Search ----------------
  function renderOutdoorCard(side) {
    const isStart = side === "start";
    const loc = isStart ? state.outdoor.start : state.outdoor.dest;
    const card = els[isStart ? "start-selected-card" : "dest-selected-card"];
    const panel = els[isStart ? "start-search-panel" : "dest-search-panel"];
    const badge = els[isStart ? "start-chosen-badge" : "dest-chosen-badge"];
    const subtitle = els[isStart ? "start-subtitle" : "dest-subtitle"];

    if (state.mode !== "outdoor") return;

    if (!loc) {
      card.style.display = "none";
      panel.style.display = "block";
      badge.className = isStart ? "badge badge-grey" : "badge badge-navy";
      badge.textContent = "Not Selected";
      subtitle.textContent = isStart
        ? "Automatically detect or search any starting location in India"
        : "Search any city, village, hospital, college, station, or landmark in India";
      if (!isStart) els["toggle-fav-btn"].style.display = "none";
      return;
    }

    card.style.display = "block";
    panel.style.display = "none";
    els[isStart ? "start-sel-name" : "dest-sel-name"].textContent = loc.name || "Selected Location";
    els[isStart ? "start-sel-address" : "dest-sel-address"].textContent = loc.address || "";
    const meta = [];
    if (loc.category) meta.push(loc.category);
    if (hasCoords(loc)) meta.push(`Coords: ${fmtCoords(loc.lat, loc.lon)}`);
    if (loc.source) meta.push(loc.source);
    els[isStart ? "start-sel-meta" : "dest-sel-meta"].textContent = meta.join(" · ");

    const mBadge = els[isStart ? "start-sel-mode-badge" : "dest-sel-mode-badge"];
    const note = els[isStart ? "start-sel-note" : "dest-sel-note"];
    if (loc.isRegistered && loc.indoorAvailable) {
      mBadge.className = "badge badge-teal";
      mBadge.textContent = "Indoor Map Also Available";
      note.textContent = "Ready for outdoor routing to this building. Switch to Indoor Navigation mode to select a floor or room inside.";
    } else if (loc.isRegistered) {
      mBadge.className = "badge badge-amber";
      mBadge.textContent = "Outdoor Only (Indoor Pending)";
      note.textContent = "Registered building, but its indoor map is not published yet. Outdoor routing is ready.";
    } else {
      mBadge.className = "badge badge-navy";
      mBadge.textContent = "Outdoor Only";
      note.textContent = "Real-world location selected for outdoor routing. Indoor navigation is unavailable here.";
    }

    badge.className = "badge badge-teal";
    badge.textContent = "Selected";
    subtitle.textContent = "Outdoor location ready for routing";
    if (!isStart) els["toggle-fav-btn"].style.display = "none";
  }

  function initOutdoorSearch(side) {
    const isStart = side === "start";
    const input = els[isStart ? "start-universal-search" : "dest-universal-search"];
    const statusEl = els[isStart ? "start-universal-status" : "dest-universal-status"];
    const listEl = els[isStart ? "start-universal-results" : "dest-universal-results"];
    let timer = null;
    let seq = 0;

    function showStatus(msg, isErr = false) {
      if (!msg) { statusEl.style.display = "none"; return; }
      statusEl.style.display = "block";
      statusEl.textContent = msg;
      statusEl.style.color = isErr ? "var(--danger)" : "var(--text-muted)";
    }

    input.addEventListener("input", () => {
      clearTimeout(timer);
      const q = (input.value || "").trim();
      if (q.length < 2) {
        listEl.style.display = "none";
        listEl.innerHTML = "";
        showStatus(q.length === 1 ? "Type at least 2 characters to search India." : "");
        return;
      }
      showStatus("Searching real locations across India…");
      timer = setTimeout(async () => {
        const mySeq = ++seq;
        const params = new URLSearchParams({ q, country: "in", limit: "12" });
        if (state.gpsCoords) {
          params.set("lat", String(state.gpsCoords.latitude));
          params.set("lon", String(state.gpsCoords.longitude));
        }
        const res = await CP.apiFetch(`/api/geo/destination-search?${params.toString()}`);
        if (mySeq !== seq) return;
        if (!res.ok) {
          listEl.style.display = "none";
          showStatus("Unable to reach location search right now. Retry shortly.", true);
          return;
        }
        const rows = (res.data && res.data.results) || [];
        if (!rows.length) {
          listEl.style.display = "none";
          showStatus(`No matching real locations found for "${q}".`);
          return;
        }
        showStatus(`${rows.length} real location(s) found — select one below.`);
        listEl.innerHTML = rows.map((r, i) => {
          const isReg = Boolean(r.is_registered);
          const inOk = Boolean(isReg && r.indoor_navigation_available);
          const bCls = inOk ? "badge-teal" : (isReg ? "badge-amber" : "badge-grey");
          const bTxt = inOk ? "Indoor Available" : (isReg ? "Outdoor (Pending)" : "Outdoor Only");
          const dist = r.distance_km !== null && r.distance_km !== undefined ? ` · ${r.distance_km} km` : "";
          const coordTxt = r.lat !== null && r.lon !== null && r.lat !== undefined && r.lon !== undefined
            ? `${Number(r.lat).toFixed(4)}, ${Number(r.lon).toFixed(4)}` : "No coords";
          return `
            <button type="button" class="uloc-sugg-item" data-oidx="${i}">
              <div style="flex:1;min-width:0;">
                <div class="uloc-sugg-name">${CP.escapeHtml(r.name || "Place")}</div>
                <div class="uloc-sugg-addr">${CP.escapeHtml(r.address || "")}</div>
                <div class="uloc-sugg-meta">${CP.escapeHtml(r.category || "Place")}${CP.escapeHtml(dist)} · ${CP.escapeHtml(coordTxt)}</div>
              </div>
              <span class="badge ${bCls}" style="flex-shrink:0;">${CP.escapeHtml(bTxt)}</span>
            </button>`;
        }).join("");
        listEl.style.display = "block";
        listEl.querySelectorAll("[data-oidx]").forEach((btn) => {
          btn.addEventListener("click", () => {
            const pick = rows[Number(btn.dataset.oidx)];
            if (!pick) return;
            state.outdoor[side] = {
              name: pick.name,
              address: pick.address || "",
              category: pick.category || "Place",
              lat: pick.lat !== null && pick.lat !== undefined ? Number(pick.lat) : null,
              lon: pick.lon !== null && pick.lon !== undefined ? Number(pick.lon) : null,
              source: pick.source || "OpenStreetMap",
              isRegistered: Boolean(pick.is_registered),
              buildingId: pick.building_id || null,
              indoorAvailable: Boolean(pick.indoor_navigation_available),
            };
            input.value = "";
            listEl.style.display = "none";
            showStatus("");
            renderOutdoorCard(side);
            updateRouteActionState();
            CP.toast(`${isStart ? "Outdoor start" : "Outdoor destination"} selected: ${pick.name}`);
          });
        });
      }, 280);
    });

    document.addEventListener("click", (e) => {
      if (!e.target.closest(isStart ? "#start-search-panel" : "#dest-search-panel")) {
        listEl.style.display = "none";
      }
    });
  }

  // ---------------- INDOOR Catalog & Hierarchy (Strictly Registered Ready Buildings) ----------------
  function normalizeNavItems(rooms, landmarks) {
    const items = [];
    const seenNode = new Set();
    (rooms || []).forEach((r) => {
      if (!r || !r.node_id) return;
      seenNode.add(Number(r.node_id));
      items.push({
        kind: "room", roomId: r.id, nodeId: String(r.node_id),
        buildingId: Number(r.building_id), buildingName: r.building_name || "",
        blockId: r.block_id || null, blockName: r.block_name || "",
        floorId: Number(r.floor_id), floorNumber: r.floor_number, floorLabel: r.floor_label || "",
        name: r.name || "Unnamed Room", code: r.code || "", typeLabel: r.room_type || "room",
        isAccessible: Boolean(r.is_accessible),
      });
    });
    (landmarks || []).forEach((lm) => {
      if (!lm || !lm.node_id || seenNode.has(Number(lm.node_id))) return;
      items.push({
        kind: "landmark", roomId: null, nodeId: String(lm.node_id),
        buildingId: Number(lm.building_id), buildingName: lm.building_name || "",
        blockId: lm.block_id || null, blockName: lm.block_name || "",
        floorId: Number(lm.floor_id), floorNumber: lm.floor_number, floorLabel: lm.floor_label || "",
        name: lm.name || "Landmark", code: lm.sign_text || "",
        typeLabel: `landmark · ${lm.landmark_type || "sign"}`, isAccessible: true,
      });
    });
    items.sort((a, b) =>
      (a.blockName || "").localeCompare(b.blockName || "") ||
      ((a.floorNumber || 0) - (b.floorNumber || 0)) ||
      a.name.localeCompare(b.name)
    );
    return items;
  }

  async function ensureCatalog(buildingId) {
    const bid = Number(buildingId);
    if (!bid) return { blocks: [], floors: [], items: [] };
    if (state.catalogCache[bid]) return state.catalogCache[bid];
    const [blkRes, fRes, dRes] = await Promise.all([
      CP.apiFetch(`/api/buildings/${bid}/blocks`),
      CP.apiFetch(`/api/buildings/${bid}/floors`),
      CP.apiFetch(`/api/destinations/search?building_id=${bid}&include_circulation=1`),
    ]);
    state.catalogCache[bid] = {
      blocks: blkRes.ok ? (blkRes.data.blocks || []) : [],
      floors: fRes.ok ? (fRes.data.floors || []) : [],
      items: dRes.ok ? normalizeNavItems(dRes.data.rooms || [], dRes.data.landmarks || []) : [],
    };
    return state.catalogCache[bid];
  }

  function renderIndoorPane(side) {
    const isStart = side === "start";
    const loc = state.indoor[side];
    const other = state.indoor[isStart ? "dest" : "start"];
    const bSel = els[isStart ? "start-in-building" : "dest-in-building"];
    const blkWrap = els[isStart ? "start-block-wrap" : "dest-block-wrap"];
    const blkSel = els[isStart ? "start-block" : "dest-block"];
    const flSel = els[isStart ? "start-floor" : "dest-floor"];
    const rmSel = els[isStart ? "start-location" : "dest-location"];
    const emptyEl = els[isStart ? "indoor-start-empty" : "indoor-dest-empty"];
    const manualBox = els[isStart ? "start-indoor-manual-box" : "dest-indoor-manual-box"];
    const summaryEl = els[isStart ? "start-indoor-summary" : "dest-indoor-summary"];
    const badge = els[isStart ? "start-chosen-badge" : "dest-chosen-badge"];
    const subtitle = els[isStart ? "start-subtitle" : "dest-subtitle"];

    if (state.mode !== "indoor") return;

    if (!state.registeredBuildings.length) {
      emptyEl.style.display = "block";
      manualBox.style.display = "none";
      summaryEl.style.display = "none";
      badge.className = "badge badge-grey";
      badge.textContent = "No Indoor Maps";
      subtitle.textContent = "No eligible published indoor buildings available yet";
      if (!isStart) els["toggle-fav-btn"].style.display = "none";
      return;
    }

    emptyEl.style.display = "none";
    manualBox.style.display = "block";

    bSel.innerHTML = `<option value="">Select registered building</option>` + state.registeredBuildings.map(
      (b) => `<option value="${b.id}">${CP.escapeHtml(b.name + (b.city ? " · " + b.city : ""))}</option>`
    ).join("");
    bSel.value = loc && loc.buildingId ? String(loc.buildingId) : "";

    if (!loc || !loc.buildingId) {
      blkWrap.style.display = "none";
      blkSel.innerHTML = ""; blkSel.value = "";
      flSel.innerHTML = `<option value="">Select building first</option>`; flSel.value = ""; flSel.disabled = true;
      rmSel.innerHTML = `<option value="">Select floor first</option>`; rmSel.value = ""; rmSel.disabled = true;
      summaryEl.style.display = "none";
      badge.className = isStart ? "badge badge-grey" : "badge badge-navy";
      badge.textContent = "Not Selected";
      subtitle.textContent = isStart
        ? "Use Auto-Detect, Scan QR Code, or select Building → Block → Floor → Room"
        : "Select registered indoor building → Block → Floor → Room / Landmark";
      if (!isStart) els["toggle-fav-btn"].style.display = "none";
      return;
    }

    const cat = state.catalogCache[loc.buildingId] || { blocks: [], floors: [], items: [] };
    if (cat.blocks.length) {
      blkWrap.style.display = "block";
      blkSel.innerHTML = `<option value="">All blocks / wings</option>` + cat.blocks.map(
        (blk) => `<option value="${blk.id}">${CP.escapeHtml(blk.name + (blk.code ? " (" + blk.code + ")" : ""))}</option>`
      ).join("");
      blkSel.value = loc.blockId ? String(loc.blockId) : "";
    } else {
      blkWrap.style.display = "none";
      blkSel.innerHTML = ""; blkSel.value = "";
    }

    const visFloors = loc.blockId ? cat.floors.filter((f) => Number(f.block_id) === Number(loc.blockId)) : cat.floors;
    if (!visFloors.length) {
      flSel.innerHTML = `<option value="">No floors available</option>`; flSel.value = ""; flSel.disabled = true;
      rmSel.innerHTML = `<option value="">Select floor first</option>`; rmSel.value = ""; rmSel.disabled = true;
    } else {
      flSel.disabled = false;
      flSel.innerHTML = `<option value="">Select floor</option>` + visFloors.map(
        (f) => `<option value="${f.id}">${CP.escapeHtml(fmtFloor(f))}</option>`
      ).join("");
      flSel.value = loc.floorId && visFloors.some((f) => Number(f.id) === Number(loc.floorId)) ? String(loc.floorId) : "";

      if (!loc.floorId) {
        rmSel.innerHTML = `<option value="">Select floor first</option>`; rmSel.value = ""; rmSel.disabled = true;
      } else {
        const items = cat.items.filter((it) => Number(it.floorId) === Number(loc.floorId));
        if (!items.length) {
          rmSel.innerHTML = `<option value="">No rooms/landmarks on this floor</option>`; rmSel.value = ""; rmSel.disabled = true;
        } else {
          rmSel.disabled = false;
          const opp = isStart ? " — Destination" : " — Starting Point";
          rmSel.innerHTML = `<option value="">Select room / landmark</option>` + items.map((it) => {
            const same = Boolean(other && Number(other.buildingId) === Number(loc.buildingId) && other.nodeId && String(other.nodeId) === String(it.nodeId));
            const roomAttr = it.roomId ? ` data-room-id="${it.roomId}"` : "";
            return `<option value="${CP.escapeHtml(it.nodeId)}" data-label="${CP.escapeHtml(it.name)}"${roomAttr}${same ? " disabled" : ""}>${CP.escapeHtml(it.name + (it.code ? " (" + it.code + ")" : "") + (same ? opp : ""))}</option>`;
          }).join("");
          rmSel.value = loc.nodeId ? String(loc.nodeId) : "";
        }
      }
    }

    const bObj = getRegBuilding(loc.buildingId);
    const fObj = cat.floors.find((f) => Number(f.id) === Number(loc.floorId));
    summaryEl.style.display = "block";
    els[isStart ? "start-in-sum-bldg" : "dest-in-sum-bldg"].textContent = bObj ? bObj.name : "—";
    els[isStart ? "start-in-sum-floor" : "dest-in-sum-floor"].textContent = fObj ? fmtFloor(fObj) : "Select floor";
    els[isStart ? "start-in-sum-room" : "dest-in-sum-room"].textContent = loc.nodeId ? (loc.roomLabel || "Selected") : "Select room";

    if (isStart) {
      els["start-indoor-conf"].textContent = loc.confidenceLabel || (loc.source ? `Source: ${loc.source}` : "");
      if (els["auto-qr-link"]) {
        els["auto-qr-link"].href = `/navigation?mode=indoor&building_id=${encodeURIComponent(loc.buildingId)}#camera-panel`;
      }
    }

    if (loc.nodeId) {
      badge.className = "badge badge-teal";
      badge.textContent = isStart ? (loc.source === "Camera Landmark Identified" ? "QR Verified" : "Selected") : "Ready";
      subtitle.textContent = isStart ? "Indoor starting point confirmed" : "Indoor destination ready";
    } else {
      badge.className = "badge badge-amber";
      badge.textContent = "Select Room";
      subtitle.textContent = "Choose Floor and Room / Landmark";
    }

    if (!isStart) {
      if (loc.roomId) {
        els["toggle-fav-btn"].style.display = "inline-flex";
        const isFav = state.favorites.some((f) => Number(f.id) === Number(loc.roomId));
        els["toggle-fav-btn"].textContent = isFav ? "★ Saved" : "☆ Save Favourite";
      } else {
        els["toggle-fav-btn"].style.display = "none";
      }
    }
  }

  // ---------------- Option A: Honest Indoor Automatic Detection ----------------
  async function runIndoorAutoDetect() {
    const box = els["indoor-detect-status"];
    box.style.display = "block";
    box.className = "alert alert-info text-xs mb-3";
    box.textContent = "Checking registered positioning infrastructure (BLE, Wi-Fi RTT, fingerprints, and visual anchors)…";

    const payload = {};
    if (state.gpsCoords) {
      payload.latitude = state.gpsCoords.latitude;
      payload.longitude = state.gpsCoords.longitude;
      payload.accuracy = state.gpsCoords.accuracy;
    }
    if (state.indoor.start && state.indoor.start.buildingId) {
      payload.building_id = state.indoor.start.buildingId;
    }
    const res = await CP.apiFetch("/api/locations/indoor-detect", { method: "POST", body: payload });
    if (!res.ok) {
      box.className = "alert alert-warn text-xs mb-3";
      box.textContent = "Unable to run indoor detection right now. Use Scan QR Code or manual selection below.";
      return;
    }
    const d = res.data || {};
    if (d.indoor_identified && d.building_id && d.node_id && getRegBuilding(d.building_id)) {
      await ensureCatalog(d.building_id);
      state.indoor.start = {
        buildingId: Number(d.building_id),
        blockId: d.block_id ? Number(d.block_id) : null,
        floorId: d.floor_id ? Number(d.floor_id) : null,
        nodeId: String(d.node_id),
        roomId: null,
        roomLabel: d.label || "Detected Position",
        source: d.source || "Auto Detected",
        confidenceLabel: `Confidence: ${d.position_confidence || "approximate"} (${d.source || "positioning"})`,
      };
      box.className = "alert alert-success text-xs mb-3";
      box.textContent = `Indoor position detected (${d.position_confidence}): ${d.label || "Verified node"}.`;
      renderIndoorPane("start");
      renderIndoorPane("dest");
      updateRouteActionState();
      return;
    }
    // Honest fallback — NEVER pretend ordinary browser GPS knows an indoor room or floor!
    box.className = "alert alert-warn text-xs mb-3";
    box.textContent = (d.reason || d.message || "Automatic indoor positioning is unavailable (no BLE beacons, Wi-Fi RTT, or Wi-Fi fingerprints detected).") +
      " Ordinary browser location cannot identify your exact floor or room. Please use Option B (Scan QR Code) or Option C (Manual Selection).";
  }

  // ---------------- Option B: QR Value / Landmark Sign Text Verification ----------------
  async function verifyQrText() {
    const val = (els["indoor-qr-text"].value || "").trim();
    const fb = els["indoor-qr-feedback"];
    fb.style.display = "block";
    if (val.length < 2) {
      fb.style.color = "var(--warning)";
      fb.textContent = "Enter at least 2 characters from the QR marker or sign.";
      return;
    }
    fb.style.color = "var(--text-muted)";
    fb.textContent = "Verifying against Supabase landmarks…";
    const body = { sign_text: val };
    if (state.indoor.start && state.indoor.start.buildingId) body.building_id = state.indoor.start.buildingId;
    const res = await CP.apiFetch("/api/landmarks/match-text", { method: "POST", body });
    if (!res.ok || !res.data || !res.data.matched || !res.data.landmark) {
      fb.style.color = "var(--warning)";
      fb.textContent = (res.data && res.data.error) || "No registered QR marker or sign matched that value in Supabase.";
      return;
    }
    const lm = res.data.landmark;
    if (!getRegBuilding(lm.building_id) || !lm.node_id) {
      fb.style.color = "var(--warning)";
      fb.textContent = "Landmark found, but its building does not have a published indoor navigation map yet.";
      return;
    }
    await ensureCatalog(lm.building_id);
    const cat = state.catalogCache[lm.building_id];
    const fl = cat.floors.find((f) => Number(f.id) === Number(lm.floor_id));
    state.indoor.start = {
      buildingId: Number(lm.building_id),
      blockId: (fl && fl.block_id) ? Number(fl.block_id) : (lm.block_id ? Number(lm.block_id) : null),
      floorId: Number(lm.floor_id),
      nodeId: String(lm.node_id),
      roomId: null,
      roomLabel: lm.name,
      source: "Camera Landmark Identified",
      confidenceLabel: "Verified via registered QR / landmark marker",
    };
    fb.style.color = "var(--teal-dark)";
    fb.textContent = `Confirmed: ${lm.name} (${lm.floor_label || ""}).`;
    CP.toast(`QR starting point confirmed: ${lm.name}`);
    renderIndoorPane("start");
    renderIndoorPane("dest");
    updateRouteActionState();
  }

  // ---------------- Reusable Registered Indoor Modal ----------------
  function closePicker() { els["location-picker-modal"].classList.remove("open"); }

  async function openIndoorPicker(side) {
    state.picker.mode = side === "start" ? "start" : "dest";
    const cur = state.indoor[state.picker.mode];
    els["lp-modal-eyebrow"].textContent = state.picker.mode === "start" ? "Indoor Starting Location" : "Indoor Destination";
    els["lp-modal-title"].textContent = state.picker.mode === "start"
      ? "Browse Registered Indoor Buildings" : "Browse Registered Indoor Destinations";
    els["lp-search"].value = "";
    els["lp-search-mode"].style.display = "none";
    els["lp-browse-mode"].style.display = "block";
    state.picker.buildingId = (cur && cur.buildingId) || (state.registeredBuildings[0] ? Number(state.registeredBuildings[0].id) : null);
    state.picker.blockId = (cur && cur.blockId) || null;
    state.picker.floorId = (cur && cur.floorId) || null;
    els["location-picker-modal"].classList.add("open");
    await renderPickerBrowse();
  }

  function renderPickerRow(it, isStart) {
    const other = state.indoor[isStart ? "dest" : "start"];
    const same = Boolean(other && Number(other.buildingId) === Number(it.buildingId) && other.nodeId && String(other.nodeId) === String(it.nodeId));
    return `
      <div class="loc-picker-item${same ? " disabled" : ""}">
        <div>
          <div style="font-weight:700;font-size:0.9rem;">${CP.escapeHtml(it.name)}${it.code ? " (" + CP.escapeHtml(it.code) + ")" : ""}</div>
          <div class="text-xs text-muted">${CP.escapeHtml(it.buildingName)}${it.blockName ? " · " + CP.escapeHtml(it.blockName) : ""} · ${CP.escapeHtml(it.floorLabel)} · ${CP.escapeHtml(it.typeLabel)}</div>
        </div>
        <button type="button" class="btn btn-primary btn-sm"
                data-lp-bid="${it.buildingId}" data-lp-fid="${it.floorId}" data-lp-node="${CP.escapeHtml(it.nodeId)}"
                data-lp-rid="${it.roomId || ""}" data-lp-name="${CP.escapeHtml(it.name)}" ${same ? "disabled" : ""}>
          ${same ? (isStart ? "Already Destination" : "Already Start") : "Select"}
        </button>
      </div>`;
  }

  function bindPickerBtns(container) {
    container.querySelectorAll("[data-lp-node]:not([disabled])").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const bid = Number(btn.dataset.lpBid);
        const fid = Number(btn.dataset.lpFid);
        await ensureCatalog(bid);
        const fl = (state.catalogCache[bid].floors || []).find((f) => Number(f.id) === fid);
        state.indoor[state.picker.mode] = {
          buildingId: bid,
          blockId: fl && fl.block_id ? Number(fl.block_id) : null,
          floorId: fid,
          nodeId: btn.dataset.lpNode,
          roomId: btn.dataset.lpRid ? Number(btn.dataset.lpRid) : null,
          roomLabel: btn.dataset.lpName,
          source: "Manually Selected",
          confidenceLabel: "Manually selected from registered indoor map",
        };
        renderIndoorPane("start");
        renderIndoorPane("dest");
        updateRouteActionState();
        closePicker();
      });
    });
  }

  async function renderPickerBrowse() {
    if (!state.registeredBuildings.length) {
      els["lp-buildings"].innerHTML = `<div class="text-sm text-muted">No eligible registered buildings with published indoor maps exist yet.</div>`;
      els["lp-blocks-wrap"].style.display = "none";
      els["lp-floors"].innerHTML = "";
      els["lp-items"].innerHTML = "";
      return;
    }
    els["lp-buildings"].innerHTML = state.registeredBuildings.map((b) =>
      `<button type="button" class="dest-chip${Number(b.id) === Number(state.picker.buildingId) ? " active" : ""}" data-lp-b="${b.id}">${CP.escapeHtml(b.name)}</button>`
    ).join("");
    els["lp-buildings"].querySelectorAll("[data-lp-b]").forEach((c) => c.addEventListener("click", () => {
      state.picker.buildingId = Number(c.dataset.lpB); state.picker.blockId = null; state.picker.floorId = null; renderPickerBrowse();
    }));

    const cat = await ensureCatalog(state.picker.buildingId);
    if (cat.blocks.length) {
      els["lp-blocks-wrap"].style.display = "block";
      els["lp-floor-step-label"].textContent = "3. Select Floor";
      els["lp-item-step-label"].textContent = "4. Select Room / Landmark";
      els["lp-blocks"].innerHTML = `<button type="button" class="dest-chip${!state.picker.blockId ? " active" : ""}" data-lp-blk="">All Blocks</button>` +
        cat.blocks.map((blk) => `<button type="button" class="dest-chip${Number(blk.id) === Number(state.picker.blockId) ? " active" : ""}" data-lp-blk="${blk.id}">${CP.escapeHtml(blk.name)}</button>`).join("");
      els["lp-blocks"].querySelectorAll("[data-lp-blk]").forEach((c) => c.addEventListener("click", () => {
        state.picker.blockId = c.dataset.lpBlk ? Number(c.dataset.lpBlk) : null; state.picker.floorId = null; renderPickerBrowse();
      }));
    } else {
      els["lp-blocks-wrap"].style.display = "none";
      els["lp-floor-step-label"].textContent = "2. Select Floor";
      els["lp-item-step-label"].textContent = "3. Select Room / Landmark";
    }

    const visFloors = state.picker.blockId ? cat.floors.filter((f) => Number(f.block_id) === Number(state.picker.blockId)) : cat.floors;
    if (!visFloors.length) {
      els["lp-floors"].innerHTML = `<div class="text-xs text-muted">No floors available.</div>`;
      els["lp-items"].innerHTML = ""; return;
    }
    if (!state.picker.floorId || !visFloors.some((f) => Number(f.id) === Number(state.picker.floorId))) state.picker.floorId = Number(visFloors[0].id);
    els["lp-floors"].innerHTML = visFloors.map((f) => `<button type="button" class="dest-chip${Number(f.id) === Number(state.picker.floorId) ? " active" : ""}" data-lp-f="${f.id}">${CP.escapeHtml(fmtFloor(f))}</button>`).join("");
    els["lp-floors"].querySelectorAll("[data-lp-f]").forEach((c) => c.addEventListener("click", () => { state.picker.floorId = Number(c.dataset.lpF); renderPickerBrowse(); }));

    const items = cat.items.filter((it) => Number(it.floorId) === Number(state.picker.floorId));
    els["lp-items"].innerHTML = items.length ? items.map((it) => renderPickerRow(it, state.picker.mode === "start")).join("") : `<div class="text-sm text-muted">No navigable rooms or landmarks on this floor yet.</div>`;
    bindPickerBtns(els["lp-items"]);
  }

  let pickerTimer = null;
  function handlePickerSearch() {
    clearTimeout(pickerTimer);
    const q = els["lp-search"].value.trim();
    if (!q) { els["lp-search-mode"].style.display = "none"; els["lp-browse-mode"].style.display = "block"; return; }
    els["lp-search-mode"].style.display = "block"; els["lp-browse-mode"].style.display = "none";
    pickerTimer = setTimeout(async () => {
      const res = await CP.apiFetch(`/api/destinations/search?q=${encodeURIComponent(q)}`);
      if (!res.ok) return;
      const items = normalizeNavItems(res.data.rooms || [], res.data.landmarks || []);
      els["lp-search-list"].innerHTML = items.length ? items.slice(0, 30).map((it) => renderPickerRow(it, state.picker.mode === "start")).join("") : `<div class="text-sm text-muted">No registered indoor rooms matched "${CP.escapeHtml(q)}".</div>`;
      bindPickerBtns(els["lp-search-list"]);
    }, 220);
  }

  // ---------------- Route Action State & Strict Mode Separation ----------------
  function updateRouteActionState() {
    const btn = els["plan-route-btn"];
    const hint = els["route-action-hint"];
    const err = els["planner-error"];
    err.style.display = "none";

    if (state.mode === "outdoor") {
      const s = state.outdoor.start;
      const d = state.outdoor.dest;
      if (!s || !d) {
        btn.disabled = true;
        btn.textContent = "Calculate Outdoor Route →";
        hint.textContent = "Select an outdoor starting location and destination anywhere in India.";
        return;
      }
      if (!hasCoords(s) || !hasCoords(d)) {
        btn.disabled = true;
        btn.textContent = "Calculate Outdoor Route →";
        err.textContent = "Both selected locations need valid coordinates for outdoor routing.";
        err.style.display = "flex";
        return;
      }
      if (Math.abs(s.lat - d.lat) < 0.00005 && Math.abs(s.lon - d.lon) < 0.00005) {
        btn.disabled = true;
        btn.textContent = "Calculate Outdoor Route →";
        err.textContent = "Starting location and destination are at the same point.";
        err.style.display = "flex";
        return;
      }
      btn.disabled = false;
      btn.textContent = "Calculate Outdoor Route →";
      hint.textContent = "Ready — opens Outdoor turn-by-turn routing using real coordinates.";
      return;
    }

    // INDOOR mode
    const s = state.indoor.start;
    const d = state.indoor.dest;
    if (!state.registeredBuildings.length) {
      btn.disabled = true;
      btn.textContent = "Calculate Indoor Route →";
      hint.textContent = "No eligible published indoor buildings available yet — switch to Outdoor Navigation.";
      return;
    }
    if (!s || !s.nodeId || !d || !d.nodeId) {
      btn.disabled = true;
      btn.textContent = "Calculate Indoor Route →";
      hint.textContent = "Select both an indoor starting point and an indoor destination room/landmark.";
      return;
    }
    if (Number(s.buildingId) !== Number(d.buildingId)) {
      btn.disabled = true;
      btn.textContent = "Calculate Indoor Route →";
      err.textContent = "Indoor graph routing works within a single registered building. Choose matching buildings or switch to Outdoor Navigation for trips between buildings.";
      err.style.display = "flex";
      return;
    }
    if (String(s.nodeId) === String(d.nodeId)) {
      btn.disabled = true;
      btn.textContent = "Calculate Indoor Route →";
      err.textContent = "Starting location and destination cannot be the same room or landmark.";
      err.style.display = "flex";
      return;
    }
    btn.disabled = false;
    btn.textContent = "Calculate Indoor Route →";
    hint.textContent = "Ready — opens step-by-step indoor navigation using the Supabase graph.";
  }

  function launchRoute() {
    updateRouteActionState();
    if (els["plan-route-btn"].disabled) return;
    if (state.mode === "outdoor") {
      const s = state.outdoor.start;
      const d = state.outdoor.dest;
      const params = new URLSearchParams({
        mode: "outdoor",
        start_lat: String(s.lat), start_lon: String(s.lon),
        start_name: s.name, start_address: s.address || "", start_category: s.category || "Place",
        dest_lat: String(d.lat), dest_lon: String(d.lon),
        dest_name: d.name, dest_address: d.address || "", dest_category: d.category || "Place",
      });
      window.location.href = `/navigation?${params.toString()}`;
      return;
    }
    const s = state.indoor.start;
    const d = state.indoor.dest;
    const params = new URLSearchParams({
      mode: "indoor",
      building_id: String(s.buildingId),
      start_node_id: String(s.nodeId),
      end_node_id: String(d.nodeId),
      start_source: s.source === "Camera Landmark Identified" ? s.source : "Manually Selected",
      accessible: els["dash-accessible"].checked ? "1" : "0",
    });
    window.location.href = `/navigation?${params.toString()}`;
  }

  // ---------------- Outdoor Current Location (GPS) ----------------
  async function detectGPS(opts = {}) {
    const isAuto = Boolean(opts.auto);
    const setOutdoorStart = Boolean(opts.setOutdoorStart);
    if (!navigator.geolocation) {
      setOutdoorBanner("Unavailable", "Location Services unavailable. Search any location across India manually.", "badge-grey");
      return;
    }
    if (!window.isSecureContext && location.hostname !== "localhost" && location.hostname !== "127.0.0.1") {
      setOutdoorBanner("HTTPS Required", "Automatic location detection requires HTTPS or localhost.", "badge-amber");
      return;
    }
    els["gps-detect-btn"].disabled = true;
    els["gps-detect-btn"].textContent = "Detecting Location…";
    setOutdoorBanner("Detecting…", "Requesting browser location permission…", "badge-amber");

    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        const { latitude, longitude, accuracy } = pos.coords;
        els["gps-detect-btn"].disabled = false;
        els["gps-detect-btn"].textContent = "Refresh My Location";
        const res = await CP.apiFetch("/api/locations/gps", {
          method: "POST", body: { latitude, longitude, accuracy, include_demo: false },
        });
        if (!res.ok) {
          setOutdoorBanner("Unable to Check", "Could not resolve location coordinates.", "badge-amber");
          return;
        }
        const d = res.data;
        const placeLabel = (d.place && d.place.ok && (d.place.display_name || d.place.city || d.place.locality)) || "";
        state.gpsCoords = { latitude, longitude, accuracy, placeLabel };
        setOutdoorBanner("Location Detected", placeLabel ? `Detected near ${placeLabel} (±${Math.round(d.accuracy_m || 0)} m).` : `Location detected (±${Math.round(d.accuracy_m || 0)} m).`, "badge-navy");

        if (els["nearby-card"]) {
          const nb = d.nearby_buildings || [];
          els["nearby-card"].style.display = nb.length ? "block" : "none";
          els["nearby-list"].innerHTML = nb.map((b) => `<div class="search-item" style="border-radius:8px;margin-bottom:4px;"><div><strong>${CP.escapeHtml(b.name)}</strong><small>${CP.escapeHtml(b.category)} · ${Math.round(b.distance_m)} m away</small></div></div>`).join("");
        }

        if (setOutdoorStart || !state.outdoor.start) {
          const matched = d.matched_building && getRegBuilding(d.matched_building.building_id);
          state.outdoor.start = {
            name: placeLabel ? placeLabel.split(",")[0] : "My Current Location",
            address: placeLabel || `Coordinates ${fmtCoords(latitude, longitude)}`,
            category: "Current Location",
            lat: latitude, lon: longitude,
            source: "Device Location Services",
            isRegistered: Boolean(matched),
            buildingId: matched ? matched.id : null,
            indoorAvailable: Boolean(matched && matched.is_ready_for_navigation),
          };
          renderOutdoorCard("start");
          updateRouteActionState();
        }
        if (!isAuto) CP.toast("Current outdoor location detected.");
      },
      (err) => {
        els["gps-detect-btn"].disabled = false;
        els["gps-detect-btn"].textContent = "Retry Location Detection";
        setOutdoorBanner(
          err.code === err.PERMISSION_DENIED ? "Permission Denied" : "Location Unavailable",
          "Search any starting location across India manually below.",
          "badge-amber"
        );
      },
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 15000 }
    );
  }

  function bindIndoorSelects(side) {
    const isStart = side === "start";
    const bSel = els[isStart ? "start-in-building" : "dest-in-building"];
    const blkSel = els[isStart ? "start-block" : "dest-block"];
    const flSel = els[isStart ? "start-floor" : "dest-floor"];
    const rmSel = els[isStart ? "start-location" : "dest-location"];

    bSel.addEventListener("change", async () => {
      const bid = Number(bSel.value) || null;
      if (!bid) { state.indoor[side] = null; renderIndoorPane("start"); renderIndoorPane("dest"); updateRouteActionState(); return; }
      await ensureCatalog(bid);
      state.indoor[side] = { buildingId: bid, blockId: null, floorId: null, nodeId: "", roomId: null, roomLabel: "", source: "Manually Selected" };
      renderIndoorPane("start"); renderIndoorPane("dest"); updateRouteActionState();
    });
    blkSel.addEventListener("change", () => {
      const loc = state.indoor[side]; if (!loc) return;
      loc.blockId = Number(blkSel.value) || null; loc.floorId = null; loc.nodeId = ""; loc.roomId = null; loc.roomLabel = "";
      renderIndoorPane("start"); renderIndoorPane("dest"); updateRouteActionState();
    });
    flSel.addEventListener("change", () => {
      const loc = state.indoor[side]; if (!loc) return;
      loc.floorId = Number(flSel.value) || null; loc.nodeId = ""; loc.roomId = null; loc.roomLabel = "";
      renderIndoorPane("start"); renderIndoorPane("dest"); updateRouteActionState();
    });
    rmSel.addEventListener("change", () => {
      const loc = state.indoor[side]; if (!loc) return;
      const opt = rmSel.selectedOptions[0];
      if (opt && opt.value) {
        loc.nodeId = opt.value; loc.roomId = opt.dataset.roomId ? Number(opt.dataset.roomId) : null; loc.roomLabel = opt.dataset.label || opt.textContent;
      } else {
        loc.nodeId = ""; loc.roomId = null; loc.roomLabel = "";
      }
      renderIndoorPane("start"); renderIndoorPane("dest"); updateRouteActionState();
    });
  }

  async function loadInitialData() {
    const [bRes, fRes, hRes, aRes] = await Promise.all([
      CP.apiFetch("/api/buildings?include_demo=0"),
      CP.apiFetch("/api/favorites"),
      CP.apiFetch("/api/history"),
      CP.apiFetch("/api/analytics"),
    ]);

    if (bRes.ok) {
      state.registeredBuildings = (bRes.data.buildings || []).filter((b) => Boolean(b.is_ready_for_navigation));
      els["stat-buildings"].textContent = String(state.registeredBuildings.length);
    } else {
      els["stat-buildings"].textContent = "0";
    }

    if (fRes.ok) {
      state.favorites = fRes.data.favorites || [];
      els["stat-favs"].textContent = String(state.favorites.length);
      els["favorites-list"].innerHTML = state.favorites.length
        ? state.favorites.map((f) => `<button type="button" class="quick-item" data-bid="${f.building_id}" data-fid="${f.floor_id || ""}" data-node="${f.node_id || ""}" data-name="${CP.escapeHtml(f.name)}"><strong>${CP.escapeHtml(f.name)}</strong><span>${CP.escapeHtml(f.floor_label)} · ${CP.escapeHtml(f.building_name)}</span></button>`).join("")
        : `<p class="text-sm text-muted" style="grid-column:1/-1;">No favourite indoor rooms saved yet.</p>`;
      els["favorites-list"].querySelectorAll("[data-node]").forEach((btn) => btn.addEventListener("click", async () => {
        const bid = Number(btn.dataset.bid);
        if (!getRegBuilding(bid) || !btn.dataset.node) {
          CP.toast("This building does not have a published indoor map yet.", "warn");
          return;
        }
        await ensureCatalog(bid);
        state.indoor.dest = { buildingId: bid, blockId: null, floorId: Number(btn.dataset.fid) || null, nodeId: btn.dataset.node, roomId: null, roomLabel: btn.dataset.name };
        setMode("indoor");
        CP.toast("Indoor destination selected from favourites.");
      }));
    }

    if (aRes.ok) {
      const a = aRes.data.analytics;
      els["stat-sessions"].textContent = a.total_sessions;
      els["stat-completed"].textContent = `${a.completed_sessions} completed (${a.completion_rate}%)`;
    }
    if (hRes.ok) {
      const rows = (hRes.data.sessions || []).slice(0, 5);
      els["recent-history"].innerHTML = rows.length
        ? rows.map((s) => `<div class="search-item" style="border-radius:8px;margin-bottom:4px;" onclick="window.location.href='/navigation?session_id=${s.id}'"><div><strong>${CP.escapeHtml(s.start_label)} → ${CP.escapeHtml(s.end_label)}</strong><small>${CP.escapeHtml(s.building_name)} · ${s.total_distance_m} m</small></div><span class="badge badge-grey">${CP.escapeHtml(s.status)}</span></div>`).join("")
        : `<p class="text-sm text-muted">No navigation trips recorded yet.</p>`;
    }

    // Restore any confirmed Outdoor Start / Destination returned from Explore Map (/buildings?role=...&return_to=dashboard)
    try {
      const readFresh = (key) => {
        const raw = sessionStorage.getItem(key);
        if (!raw) return null;
        const p = JSON.parse(raw);
        if (!p || !p.confirmed || p.lat === null || p.lon === null || !p.name) return null;
        if (p.timestamp && (Date.now() - Number(p.timestamp)) > 30 * 60 * 1000) return null;
        return {
          name: p.name, address: p.address || "", category: p.category || "Place",
          lat: Number(p.lat), lon: Number(p.lon), source: p.source || "Explore Map / Search",
          isRegistered: Boolean(p.is_registered), buildingId: p.building_id || null,
          indoorAvailable: Boolean(p.indoor_navigation_available),
        };
      };
      const sSaved = readFresh("cp_selected_start");
      const dSaved = readFresh("cp_selected_dest");
      if (sSaved) state.outdoor.start = sSaved;
      if (dSaved) state.outdoor.dest = dSaved;
    } catch (_) {}

    const modeParam = new URLSearchParams(window.location.search).get("mode");
    setMode(modeParam === "indoor" ? "indoor" : "outdoor");
    detectGPS({ auto: true, setOutdoorStart: !state.outdoor.start });
  }

  document.addEventListener("DOMContentLoaded", () => {
    cacheEls();
    initOutdoorSearch("start");
    initOutdoorSearch("dest");
    bindIndoorSelects("start");
    bindIndoorSelects("dest");

    els["dash-mode-outdoor"].addEventListener("click", () => setMode("outdoor"));
    els["dash-mode-indoor"].addEventListener("click", () => setMode("indoor"));

    els["gps-detect-btn"].addEventListener("click", () => detectGPS({ auto: false, setOutdoorStart: true }));
    els["start-use-gps-btn"].addEventListener("click", () => detectGPS({ auto: false, setOutdoorStart: true }));

    els["start-change-btn"].addEventListener("click", () => { els["start-search-panel"].style.display = "block"; els["start-universal-search"].focus(); });
    els["dest-change-btn"].addEventListener("click", () => { els["dest-search-panel"].style.display = "block"; els["dest-universal-search"].focus(); });
    els["start-remove-btn"].addEventListener("click", () => {
      state.outdoor.start = null;
      try { sessionStorage.removeItem("cp_selected_start"); } catch (_) {}
      renderOutdoorCard("start");
      updateRouteActionState();
    });
    els["dest-remove-btn"].addEventListener("click", () => {
      state.outdoor.dest = null;
      try { sessionStorage.removeItem("cp_selected_dest"); } catch (_) {}
      renderOutdoorCard("dest");
      updateRouteActionState();
    });

    els["indoor-auto-detect-btn"].addEventListener("click", runIndoorAutoDetect);
    els["indoor-qr-verify-btn"].addEventListener("click", verifyQrText);
    els["start-indoor-remove-btn"].addEventListener("click", () => { state.indoor.start = null; renderIndoorPane("start"); renderIndoorPane("dest"); updateRouteActionState(); });
    els["dest-indoor-remove-btn"].addEventListener("click", () => { state.indoor.dest = null; renderIndoorPane("start"); renderIndoorPane("dest"); updateRouteActionState(); });

    els["clear-position-btn"].addEventListener("click", () => {
      CP.clearLastPosition();
      state.indoor.start = null;
      setTopIndoorBanner("Not Selected", "Use Detect My Current Location, or choose a starting point below.");
      renderIndoorPane("start");
      updateRouteActionState();
    });

    els["start-browse-btn"].addEventListener("click", () => openIndoorPicker("start"));
    els["dest-browse-btn"].addEventListener("click", () => openIndoorPicker("dest"));
    els["lp-close-btn"].addEventListener("click", closePicker);
    els["lp-search"].addEventListener("input", handlePickerSearch);
    els["location-picker-modal"].addEventListener("click", (e) => { if (e.target === els["location-picker-modal"]) closePicker(); });
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && els["location-picker-modal"].classList.contains("open")) closePicker(); });

    els["toggle-fav-btn"].addEventListener("click", async () => {
      if (!state.indoor.dest || !state.indoor.dest.roomId) return;
      const res = await CP.apiFetch("/api/favorites", { method: "POST", body: { room_id: Number(state.indoor.dest.roomId) } });
      if (res.ok) { CP.toast(res.data.favorited ? "Added to favourites." : "Removed from favourites."); loadInitialData(); }
    });

    els["plan-route-btn"].addEventListener("click", launchRoute);
    loadInitialData();
  });
})();
