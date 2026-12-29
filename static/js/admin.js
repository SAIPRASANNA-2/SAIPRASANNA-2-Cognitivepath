/* CognitivePath Admin Dashboard Controller */
(function () {
  const state = {
    buildingId: null,
    buildings: [],
    blocks: [],
    floors: [],
    nodes: [],
    edges: [],
    previewFloorId: null,
    detailsSeq: 0,
    initFloorsUserEdited: false,
    initFloorsPrefilledFor: null,
  };
  const FLOOR_LABEL_WORDS = {
    0: "Ground Floor", 1: "First Floor", 2: "Second Floor", 3: "Third Floor",
    4: "Fourth Floor", 5: "Fifth Floor", 6: "Sixth Floor", 7: "Seventh Floor",
    8: "Eighth Floor", 9: "Ninth Floor", 10: "Tenth Floor",
  };
  let adminMap = null;

  function initTabs() {
    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll(".tab-btn").forEach((b) => b.classList.remove("active"));
        document.querySelectorAll(".tab-pane").forEach((p) => p.classList.remove("active"));
        btn.classList.add("active");
        document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
        if (btn.dataset.tab === "graph" && state.previewFloorId) {
          loadPreviewFloor(state.previewFloorId);
        }
      });
    });
  }

  async function loadReferenceData() {
    const res = await CP.apiFetch("/api/admin/reference");
    if (!res.ok) return;
    const { countries, states, cities, categories } = res.data;

    document.getElementById("adm-countries-dl").innerHTML = (countries || []).map(
      (c) => `<option value="${CP.escapeHtml(c.name)}">`
    ).join("");
    document.getElementById("adm-states-dl").innerHTML = (states || []).map(
      (s) => `<option value="${CP.escapeHtml(s.name)}">${CP.escapeHtml(s.country_name)}</option>`
    ).join("");
    document.getElementById("adm-cities-dl").innerHTML = (cities || []).map(
      (ct) => `<option value="${CP.escapeHtml(ct.name)}">${CP.escapeHtml([ct.state_name, ct.country_name].filter(Boolean).join(", "))}</option>`
    ).join("");
    const catDl = document.getElementById("adm-categories-dl");
    if (catDl) {
      catDl.innerHTML = (categories || []).map((bc) => `<option value="${CP.escapeHtml(bc.name)}">`).join("");
    }
    const catSel = document.getElementById("bldg-category-select");
    if (catSel) {
      catSel.innerHTML = (categories || []).map(
        (bc) => `<option value="${CP.escapeHtml(bc.name)}">${CP.escapeHtml(bc.name)}</option>`
      ).join("");
    }

    // Categories management list
    const catCount = document.getElementById("adm-cat-count");
    const catList = document.getElementById("adm-categories-list");
    if (catCount && catList) {
      catCount.textContent = String((categories || []).length);
      catList.innerHTML = (categories || []).map((bc) => `
        <div class="search-item" style="cursor:default;">
          <div>
            <strong>${CP.escapeHtml(bc.name)}</strong>
            <small>${bc.is_custom ? "Custom category" : "Standard"} · ${bc.building_count} building(s)</small>
          </div>
          ${bc.is_custom ? `<button type="button" class="btn btn-ghost btn-sm" style="color:var(--danger);" data-del-cat="${bc.id}">Delete</button>` : `<span class="badge badge-grey">Built-in</span>`}
        </div>
      `).join("");
      catList.querySelectorAll("[data-del-cat]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const dr = await CP.apiFetch(`/api/admin/categories/${btn.dataset.delCat}`, { method: "DELETE" });
          if (dr.ok) { CP.toast("Category deleted."); loadReferenceData(); }
        });
      });
    }

    // Cities management table
    const cityCount = document.getElementById("adm-city-count");
    const cityBody = document.getElementById("adm-cities-tbody");
    if (cityCount && cityBody) {
      cityCount.textContent = String((cities || []).length);
      cityBody.innerHTML = (cities || []).map((ct) => `
        <tr>
          <td><strong>${CP.escapeHtml(ct.name)}</strong></td>
          <td>${CP.escapeHtml(ct.state_name || "—")}</td>
          <td>${CP.escapeHtml(ct.country_name)}</td>
          <td>${ct.building_count}</td>
          <td><button type="button" class="btn btn-ghost btn-sm" style="color:var(--danger);" data-del-city="${ct.id}">Delete</button></td>
        </tr>
      `).join("");
      cityBody.querySelectorAll("[data-del-city]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const dr = await CP.apiFetch(`/api/admin/cities/${btn.dataset.delCity}`, { method: "DELETE" });
          if (dr.ok) { CP.toast("City removed."); loadReferenceData(); }
        });
      });
    }
  }

  function formatBlockLabel(bk) {
    if (!bk) return "Whole Building";
    const name = String(bk.name || "").trim();
    const code = String(bk.code || "").trim();
    if (!code) return name || "Block";
    if (!name || code.toLowerCase().startsWith(name.toLowerCase()) || name.toLowerCase() === code.toLowerCase()) {
      return code;
    }
    return `${name} (${code})`;
  }

  function renderInitFloorsPreview() {
    const previewEl = document.getElementById("init-floors-preview");
    const statusBadge = document.getElementById("init-floors-status-badge");
    const submitBtn = document.getElementById("btn-init-floors-submit");
    const blkSel = document.getElementById("init-block-select");
    const cntEl = document.getElementById("init-floor-count");
    const startEl = document.getElementById("init-start-level");
    if (!previewEl || !cntEl || !startEl) return;

    const count = parseInt(cntEl.value, 10);
    const start = parseInt(startEl.value, 10);
    if (!Number.isFinite(count) || count < 1 || count > 50 || !Number.isFinite(start)) {
      previewEl.style.display = "none";
      previewEl.innerHTML = "";
      if (statusBadge) statusBadge.style.display = "none";
      if (submitBtn) { submitBtn.disabled = false; submitBtn.textContent = "Create Floors"; }
      return;
    }
    const selBlkId = blkSel && blkSel.value ? Number(blkSel.value) : null;
    const selBlk = selBlkId ? (state.blocks || []).find((bk) => Number(bk.id) === selBlkId) : null;
    const existingNums = new Set(
      (state.floors || [])
        .filter((f) => (f.block_id ? Number(f.block_id) : null) === selBlkId)
        .map((f) => Number(f.floor_number))
    );
    const items = [];
    let configuredCount = 0;
    for (let lvl = start; lvl < start + count; lvl++) {
      const lbl = FLOOR_LABEL_WORDS[lvl] || (lvl > 0 ? `Floor ${lvl}` : `Basement ${Math.abs(lvl)}`);
      const exists = existingNums.has(lvl);
      if (exists) configuredCount++;
      items.push(
        `<span class="badge ${exists ? "badge-teal" : "badge-navy"}" style="margin:0 6px 6px 0;font-weight:500;">${lvl} ${CP.escapeHtml(lbl)}${exists ? " ✓" : ""}</span>`
      );
    }
    const allExist = configuredCount === count;
    const targetName = selBlk ? formatBlockLabel(selBlk) : "Whole Building";
    if (statusBadge) {
      statusBadge.style.display = "inline-flex";
      statusBadge.className = `badge ${allExist ? "badge-teal" : "badge-amber"}`;
      statusBadge.textContent = `${configuredCount} of ${count} floors configured`;
    }
    if (submitBtn) {
      submitBtn.disabled = allExist;
      submitBtn.textContent = allExist ? "All Floors Configured" : "Create Floors";
      submitBtn.title = allExist ? "All requested floor levels already exist for this block." : "Create missing floor levels";
    }
    previewEl.style.display = "block";
    previewEl.innerHTML =
      `<div style="margin-bottom:6px;font-weight:600;color:var(--text-primary);">${CP.escapeHtml(targetName)} — ${configuredCount} of ${count} floors configured${allExist ? "" : " (click Create Floors to add missing levels)"}:</div>` +
      `<div>${items.join("")}</div>`;
  }

  function maybePrefillCseBlock(blocks) {
    if (Number(state.buildingId) !== 3 || state.initFloorsUserEdited) return;
    const cse = (blocks || []).find(
      (bk) => String(bk.code || "").toUpperCase() === "CSE" && (bk.building_id === undefined || Number(bk.building_id) === 3)
    );
    if (!cse) return;
    const initBlkSel = document.getElementById("init-block-select");
    const floorBlkSel = document.getElementById("floor-block-select");
    const cntEl = document.getElementById("init-floor-count");
    const startEl = document.getElementById("init-start-level");
    if (initBlkSel) initBlkSel.value = String(cse.id);
    if (floorBlkSel && !floorBlkSel.value) floorBlkSel.value = String(cse.id);
    if (state.initFloorsPrefilledFor !== `b3-blk${cse.id}`) {
      if (cntEl) cntEl.value = "7";
      if (startEl) startEl.value = "0";
      state.initFloorsPrefilledFor = `b3-blk${cse.id}`;
    }
  }

  function formatBuildingStatus(b, val) {
    const raw = (b && b.status ? b.status : "draft").toLowerCase();
    if (raw === "active") return { label: "Published", cls: "badge-teal" };
    if (raw === "archived") return { label: "Archived", cls: "badge-grey" };
    const floors = Number((b && b.floor_count) || 0);
    const maps = Number((b && b.maps_uploaded_count) || 0);
    const rooms = Number((b && b.room_count) || 0);
    const healthy = Boolean(val && val.healthy);
    if (floors === 0 || maps < floors) return { label: "Map Configuration Pending", cls: "badge-amber" };
    if (rooms > 0 && healthy) return { label: "Ready for Validation", cls: "badge-navy" };
    return { label: "Setup In Progress", cls: "badge-amber" };
  }

  function formatBlockStatus(raw) {
    const s = String(raw || "draft").toLowerCase();
    if (s === "active") return "Published";
    if (s === "archived") return "Archived";
    return "Setup In Progress";
  }

  function formatActionableWarnings(warnings) {
    return (warnings || []).map((w) => {
      const txt = String(w || "");
      if (/no navigation nodes/i.test(txt)) return "Connect navigation points.";
      if (/no accessible.*lift|step-free/i.test(txt)) return "Accessible floor-to-floor connection required (currently staircase-only).";
      if (/disconnected node|split into/i.test(txt)) return "Connect navigation points to complete all paths.";
      if (/no floors/i.test(txt)) return "Add floor records to continue.";
      if (/upload.*floor plan/i.test(txt)) return "Upload floor plans to continue.";
      if (/no rooms|add at least one room/i.test(txt)) return "Add rooms and destinations.";
      return txt;
    });
  }

  function renderBlocksUI(blocks, errorMsg = "") {
    const blkCountEl = document.getElementById("adm-blocks-count");
    const blkListEl = document.getElementById("adm-blocks-list");
    const list = Array.isArray(blocks) ? blocks : [];
    if (errorMsg) {
      if (blkCountEl) {
        blkCountEl.className = "badge badge-amber";
        blkCountEl.textContent = "Load error";
      }
      if (blkListEl) blkListEl.textContent = errorMsg;
      renderInitFloorsPreview();
      return;
    }
    if (blkCountEl) {
      blkCountEl.className = `badge ${list.length ? "badge-teal" : "badge-grey"}`;
      blkCountEl.textContent = `${list.length} block${list.length === 1 ? "" : "s"}`;
    }
    if (blkListEl) {
      blkListEl.innerHTML = list.length
        ? list.map((bk) => {
            const label = formatBlockLabel(bk);
            const rawStatus = String(bk.status || "draft").toLowerCase();
            const statusTag = rawStatus === "active"
              ? ` <span style="opacity:0.75;font-size:0.68rem;">· Published</span>`
              : (rawStatus === "archived" ? ` <span style="opacity:0.7;font-size:0.68rem;">· Archived</span>` : "");
            return `<span class="badge badge-navy" style="padding:5px 10px;">${CP.escapeHtml(label)}${statusTag}</span>`;
          }).join("")
        : `No internal blocks defined yet.`;
    }
    const blkOpts = `<option value="">Whole Building</option>` + list.map(
      (bk) => `<option value="${bk.id}">${CP.escapeHtml(formatBlockLabel(bk))}</option>`
    ).join("");
    ["init-block-select", "floor-block-select"].forEach((id) => {
      const el = document.getElementById(id);
      if (!el) return;
      const prevVal = el.value;
      el.innerHTML = blkOpts;
      if (prevVal && list.some((bk) => String(bk.id) === prevVal)) {
        el.value = prevVal;
      }
    });
    maybePrefillCseBlock(list);
    renderInitFloorsPreview();
  }

  async function loadOverview() {
    const sel = document.getElementById("admin-building-filter");
    const banner = document.getElementById("graph-health-banner");
    if (sel && !sel.options.length) {
      sel.innerHTML = `<option value="">Loading buildings…</option>`;
    }
    let res;
    try {
      res = await CP.apiFetch("/api/admin/overview");
    } catch (err) {
      res = { ok: false, status: 0, data: { error: err && err.message ? err.message : "Unexpected error loading overview." } };
    }
    if (!res.ok) {
      const errMsg = (res.data && res.data.error) || `Unable to load Admin Studio data (HTTP ${res.status || "error"}).`;
      if (sel) sel.innerHTML = `<option value="">Failed to load buildings</option>`;
      ["adm-buildings", "adm-rooms", "adm-graph", "adm-sessions"].forEach((id) => {
        const el = document.getElementById(id);
        if (el) el.textContent = "Error";
      });
      if (banner) {
        banner.className = "alert alert-danger mb-3";
        banner.style.display = "flex";
        banner.innerHTML =
          `<div><strong>Could not load Admin Studio data:</strong> ${CP.escapeHtml(errMsg)}</div>` +
          `<button type="button" class="btn btn-outline btn-sm" id="btn-retry-overview">Retry</button>`;
        const retryBtn = document.getElementById("btn-retry-overview");
        if (retryBtn) retryBtn.addEventListener("click", () => loadOverview());
      }
      renderBlocksUI([], errMsg);
      CP.toast(errMsg, "error");
      return;
    }
    const { counts, buildings, graph_validations, settings } = res.data;
    state.buildings = buildings || [];

    const preferred = state.buildingId ? String(state.buildingId) : sel.value;
    const liveList = state.buildings.filter((b) => (b.status || "").toLowerCase() !== "archived");
    const archivedList = state.buildings.filter((b) => (b.status || "").toLowerCase() === "archived");
    const orderedForSelect = liveList.concat(archivedList);
    sel.innerHTML = orderedForSelect.map((b) => {
      const suffix = (b.status || "").toLowerCase() === "archived" ? " (Archived)" : "";
      return `<option value="${b.id}">${CP.escapeHtml(b.name + suffix)}</option>`;
    }).join("");
    if (preferred && state.buildings.some((b) => String(b.id) === preferred)) sel.value = preferred;
    else if (liveList.length) sel.value = String(liveList[0].id);
    state.buildingId = Number(sel.value) || null;

    // Immediately render blocks bundled in overview payload (prevents flash/race)
    const activeBldg = state.buildings.find((b) => b.id === state.buildingId);
    const activeVal = state.buildingId ? graph_validations[state.buildingId] : null;
    if (activeBldg && Array.isArray(activeBldg.blocks)) {
      state.blocks = activeBldg.blocks;
      renderBlocksUI(state.blocks);
    }

    // Selected building summary strip (shows KARE -> CSE Block -> 7 floors clearly)
    const sumEl = document.getElementById("adm-selected-summary");
    if (sumEl && activeBldg) {
      const st = formatBuildingStatus(activeBldg, activeVal);
      const cseBlk = (activeBldg.blocks || []).find((bk) => String(bk.code || "").toUpperCase() === "CSE");
      const otherBlks = (activeBldg.blocks || []).filter((bk) => !cseBlk || bk.id !== cseBlk.id);
      const blockFloors = cseBlk
        ? (activeBldg.floors || []).filter((f) => Number(f.block_id) === Number(cseBlk.id))
        : (activeBldg.floors || []);
      const lvlRange = blockFloors.length
        ? `${blockFloors[0].label.replace(" Floor", "")} to ${blockFloors[blockFloors.length - 1].label.replace(" Floor", "")}`
        : "Not configured yet";
      sumEl.style.display = "block";
      sumEl.innerHTML =
        `<div class="flex flex-wrap items-center justify-between gap-2">` +
        `<div class="text-sm"><strong>Building:</strong> ${CP.escapeHtml(activeBldg.name)}` +
        (cseBlk ? ` &nbsp;·&nbsp; <strong>Primary Block:</strong> ${CP.escapeHtml(cseBlk.name)} &nbsp;·&nbsp; <strong>Floors:</strong> ${blockFloors.length} (${CP.escapeHtml(lvlRange)})` : "") +
        (otherBlks.length ? ` &nbsp;·&nbsp; <span class="text-xs text-muted">Other Block(s): ${otherBlks.map((bk) => CP.escapeHtml(bk.code)).join(", ")}</span>` : "") +
        `</div>` +
        `<span class="badge ${st.cls}">${CP.escapeHtml(st.label)}</span>` +
        `</div>`;
    } else if (sumEl) {
      sumEl.style.display = "none";
    }

    // Building-scoped KPI statistics (never mixes archived demo records into active totals)
    const bldgSub = archivedList.length ? `${archivedList.length} archived separately` : "Active & in setup";
    document.getElementById("adm-buildings").textContent = counts.non_archived_buildings ?? liveList.length;
    const bSubEl = document.getElementById("adm-buildings-sub");
    if (bSubEl) bSubEl.textContent = bldgSub;
    const bkKpi = document.getElementById("adm-blocks-kpi");
    if (bkKpi) bkKpi.textContent = activeBldg ? (activeBldg.block_count ?? 0) : 0;
    document.getElementById("adm-floors").textContent = activeBldg ? (activeBldg.floor_count ?? 0) : 0;
    const flSubEl = document.getElementById("adm-floors-sub");
    if (flSubEl) {
      const mCnt = activeBldg ? (activeBldg.maps_uploaded_count ?? 0) : 0;
      flSubEl.textContent = activeBldg ? `${mCnt} / ${activeBldg.floor_count ?? 0} maps uploaded` : "Selected building";
    }
    document.getElementById("adm-rooms").textContent = activeBldg ? (activeBldg.room_count ?? 0) : 0;
    const nKpi = document.getElementById("adm-graph-nodes");
    if (nKpi) nKpi.textContent = activeBldg ? (activeBldg.node_count ?? 0) : 0;
    document.getElementById("adm-graph").textContent = activeBldg ? (activeBldg.edge_count ?? 0) : 0;
    document.getElementById("adm-blocked").textContent = activeBldg
      ? `${activeBldg.blocked_edge_count ?? 0} blocked · ${activeVal ? activeVal.cross_floor_edges : 0} stair / ${activeVal ? activeVal.accessible_cross_floor_edges : 0} step-free`
      : "Selected building";
    const lmKpi = document.getElementById("adm-landmarks");
    if (lmKpi) lmKpi.textContent = activeBldg ? (activeBldg.landmark_count ?? 0) : 0;
    document.getElementById("adm-sessions").textContent = activeBldg ? (activeBldg.active_session_count ?? 0) : 0;
    document.getElementById("adm-users").textContent = `${counts.users} total account(s)`;

    // Render Registered Buildings table (live buildings only — archived separated below)
    document.getElementById("adm-buildings-tbody").innerHTML = liveList.map((b) => {
      const loc = [b.city, b.state, b.country].filter(Boolean).join(", ");
      const st = formatBuildingStatus(b, graph_validations[b.id]);
      const blkTags = Array.isArray(b.blocks) && b.blocks.length
        ? b.blocks.map((bk) => `<span class="badge badge-navy" style="font-size:0.65rem;padding:2px 6px;margin:0 4px 2px 0;">${CP.escapeHtml(bk.name)} (${CP.escapeHtml(bk.code)})</span>`).join("")
        : `<span class="text-xs text-muted">—</span>`;
      return `
        <tr>
          <td><strong>${CP.escapeHtml(b.name)}</strong><br/><span class="text-xs text-muted">${CP.escapeHtml(loc || b.address || "Location not set")}</span></td>
          <td class="mono">${CP.escapeHtml(b.code)}</td>
          <td>${CP.escapeHtml(b.category)}</td>
          <td><span class="badge ${st.cls}">${CP.escapeHtml(st.label)}</span></td>
          <td>${blkTags}</td>
          <td>${b.floor_count}</td>
          <td>${b.room_count}</td>
          <td>${b.landmark_count}</td>
          <td>
            <div class="flex gap-2">
              <button type="button" class="btn btn-outline btn-sm" data-edit-bldg="${b.id}">Edit</button>
              <button type="button" class="btn btn-ghost btn-sm" style="color:var(--danger);" data-del-bldg="${b.id}">Delete</button>
            </div>
          </td>
        </tr>
      `;
    }).join("") || `<tr><td colspan="9" class="text-muted">No active or in-setup buildings registered yet. Import a real building above to begin.</td></tr>`;

    // Archived buildings kept strictly separate and untouched
    const archWrap = document.getElementById("adm-archived-wrap");
    const archSum = document.getElementById("adm-archived-summary");
    const archBody = document.getElementById("adm-archived-tbody");
    if (archWrap && archBody) {
      if (archivedList.length) {
        archWrap.style.display = "block";
        if (archSum) archSum.textContent = `Archived Buildings (${archivedList.length}) — hidden from users`;
        archBody.innerHTML = archivedList.map((b) => `
          <tr>
            <td>${CP.escapeHtml(b.name)}</td>
            <td class="mono">${CP.escapeHtml(b.code)}</td>
            <td><span class="badge badge-grey">Archived</span></td>
            <td>${b.floor_count}</td>
            <td>${b.room_count}</td>
            <td><button type="button" class="btn btn-outline btn-sm" data-edit-bldg="${b.id}">View</button></td>
          </tr>
        `).join("");
      } else {
        archWrap.style.display = "none";
      }
    }
    document.querySelectorAll("[data-edit-bldg]").forEach((btn) => {
      btn.addEventListener("click", () => openEditBuilding(Number(btn.dataset.editBldg)));
    });
    document.querySelectorAll("[data-del-bldg]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Delete this building and all its floors, rooms, and graph data?")) return;
        const dr = await CP.apiFetch(`/api/admin/buildings/${btn.dataset.delBldg}`, { method: "DELETE" });
        if (dr.ok) { CP.toast("Building deleted."); loadOverview(); }
      });
    });

    // Clear, actionable validation banner distinguishing staircases vs step-free lifts/ramps
    if (activeVal && activeVal.warnings && activeVal.warnings.length) {
      const cleanWarnings = formatActionableWarnings(activeVal.warnings);
      const connNote = activeVal.cross_floor_edges > 0
        ? `Staircase connections: ${activeVal.cross_floor_edges} · Step-free lift/ramp connections: ${activeVal.accessible_cross_floor_edges}. `
        : "";
      banner.className = "alert alert-warn mb-3";
      banner.style.display = "flex";
      banner.innerHTML = `<div><strong>Setup Status:</strong> ${CP.escapeHtml(connNote)}${cleanWarnings.map(CP.escapeHtml).join(" · ")}</div>`;
    } else if (activeVal && activeVal.healthy) {
      banner.className = "alert alert-info mb-3";
      banner.style.display = "flex";
      banner.innerHTML = `<div><strong>Navigation Graph Ready:</strong> ${activeVal.node_count} nodes, ${activeVal.edge_count} edges, ${activeVal.floor_count} floor(s) · Staircase links: ${activeVal.cross_floor_edges} · Step-free lift/ramp links: ${activeVal.accessible_cross_floor_edges}.</div>`;
    } else {
      banner.style.display = "none";
    }

    // Settings form
    document.getElementById("form-settings").innerHTML = settings.map((s) => `
      <div class="form-group">
        <label class="form-label mono text-xs">${CP.escapeHtml(s.key)}</label>
        <input class="form-control" name="${CP.escapeHtml(s.key)}" value="${CP.escapeHtml(s.value)}" />
        <span class="form-hint">${CP.escapeHtml(s.description)}</span>
      </div>
    `).join("") + `<button class="btn btn-primary" type="submit">Save Settings</button>`;

    if (state.buildingId) await loadBuildingDetails();
  }

  async function loadBuildingDetails() {
    if (!state.buildingId) return;
    const bid = state.buildingId;
    const reqSeq = ++state.detailsSeq;
    const [fRes, rRes, lRes, gRes, sRes, reqRes, blkRes] = await Promise.all([
      CP.apiFetch(`/api/admin/floors?building_id=${bid}`),
      CP.apiFetch(`/api/admin/rooms?building_id=${bid}`),
      CP.apiFetch(`/api/admin/landmarks?building_id=${bid}`),
      CP.apiFetch(`/api/admin/graph/${bid}`),
      CP.apiFetch(`/api/admin/sessions`),
      CP.apiFetch(`/api/admin/building-requests`),
      CP.apiFetch(`/api/admin/blocks?building_id=${bid}`),
    ]);
    // Guard against out-of-order responses when switching buildings quickly
    if (reqSeq !== state.detailsSeq || bid !== state.buildingId) return;

    if (blkRes.ok) {
      state.blocks = blkRes.data.blocks || [];
      renderBlocksUI(state.blocks);
    } else {
      const errMsg = (blkRes.data && blkRes.data.error) || "Could not load internal blocks for this building.";
      renderBlocksUI([], errMsg);
    }
    state.floors = fRes.ok ? fRes.data.floors : [];
    state.nodes = gRes.ok ? gRes.data.nodes : [];
    state.edges = gRes.ok ? gRes.data.edges : [];
    renderInitFloorsPreview();

    const floorOpts = state.floors.map((f) => {
      const prefix = f.block_name ? `${f.block_name} · ` : "";
      return `<option value="${f.id}">${CP.escapeHtml(prefix + f.label)} (L${f.floor_number})</option>`;
    }).join("");
    ["upload-floor-select", "room-floor-select", "lm-floor-select", "node-floor-select", "pos-floor-select", "mb-floor-select", "mb-tpl-source"].forEach((id) => {
      const el = document.getElementById(id);
      if (!el) return;
      const prev = el.value;
      el.innerHTML = floorOpts;
      if (prev && state.floors.some((f) => String(f.id) === prev)) {
        el.value = prev;
      } else if (id === "mb-tpl-source") {
        // Prefer First Floor (L1) as the default repeated-floor template (CSE Block first)
        const l1 = state.floors.find((f) => Number(f.floor_number) === 1 && String(f.block_code || "").toUpperCase() === "CSE")
          || state.floors.find((f) => Number(f.floor_number) === 1);
        if (l1) el.value = String(l1.id);
      }
    });
    renderMbTemplateTargets();
    loadQualityAudit();

    const nodeOpts = `<option value="">— None —</option>` + state.nodes.map(
      (n) => `<option value="${n.id}">#${n.id} ${CP.escapeHtml(n.label)} (${CP.escapeHtml(n.floor_label)})</option>`
    ).join("");
    ["room-node-select", "lm-node-select", "ble-node-select", "wifi-node-select"].forEach((id) => {
      const el = document.getElementById(id);
      if (el) el.innerHTML = nodeOpts;
    });
    if (state.floors.length) {
      const pf = document.getElementById("pos-floor-select");
      if (pf && pf.value) loadFloorPositioning(Number(pf.value));
    }
    const reqNodeOpts = state.nodes.map(
      (n) => `<option value="${n.id}">#${n.id} ${CP.escapeHtml(n.label)} (${CP.escapeHtml(n.floor_label)})</option>`
    ).join("");
    document.getElementById("edge-from-select").innerHTML = reqNodeOpts;
    document.getElementById("edge-to-select").innerHTML = reqNodeOpts;

    // Rooms table
    const rooms = rRes.ok ? rRes.data.rooms : [];
    document.getElementById("adm-rooms-tbody").innerHTML = rooms.map((r) => `
      <tr>
        <td><strong>${CP.escapeHtml(r.name)}</strong></td>
        <td class="mono">${CP.escapeHtml(r.code)}</td>
        <td>${CP.escapeHtml(r.room_type)}</td>
        <td>${CP.escapeHtml(r.block_name ? `${r.block_name} · ${r.floor_label}` : r.floor_label)}</td>
        <td class="mono text-xs">(${r.svg_x}, ${r.svg_y}) ${r.width}×${r.height}</td>
        <td><span class="badge ${r.is_accessible ? "badge-teal" : "badge-grey"}">${r.is_accessible ? "Yes" : "No"}</span></td>
        <td><div class="flex gap-2"><button type="button" class="btn btn-outline btn-sm" data-edit-room="${r.id}">Edit</button><button type="button" class="btn btn-ghost btn-sm" style="color:var(--danger);" data-del-room="${r.id}">Delete</button></div></td>
      </tr>
    `).join("") || `<tr><td colspan="7" class="text-muted">No rooms yet.</td></tr>`;
    document.querySelectorAll("[data-edit-room]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const rm = rooms.find((x) => x.id === Number(btn.dataset.editRoom));
        if (!rm) return;
        const name = prompt("Room name:", rm.name);
        if (name === null || !name.trim()) return;
        const coords = prompt("Position svg_x, svg_y (0–1000, 0–620):", `${rm.svg_x}, ${rm.svg_y}`);
        if (coords === null) return;
        const parts = coords.split(",").map((s) => Number(s.trim()));
        if (parts.length !== 2 || !Number.isFinite(parts[0]) || !Number.isFinite(parts[1])) {
          CP.toast("Enter two numbers like: 240, 390", "error");
          return;
        }
        const ur = await CP.apiFetch(`/api/admin/rooms/${rm.id}`, {
          method: "PUT",
          body: { name: name.trim(), svg_x: parts[0], svg_y: parts[1] },
        });
        if (ur.ok) { CP.toast("Room updated."); loadOverview(); }
        else CP.toast(ur.data.error || "Could not update room.", "error");
      });
    });
    document.querySelectorAll("[data-del-room]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const dr = await CP.apiFetch(`/api/admin/rooms/${btn.dataset.delRoom}`, { method: "DELETE" });
        if (dr.ok) { CP.toast("Room deleted."); loadOverview(); }
      });
    });

    // Landmarks table
    const lms = lRes.ok ? lRes.data.landmarks : [];
    document.getElementById("adm-landmarks-tbody").innerHTML = lms.map((lm) => `
      <tr>
        <td><strong>${CP.escapeHtml(lm.name)}</strong></td>
        <td>${CP.escapeHtml(lm.floor_label)}</td>
        <td class="mono text-xs">${CP.escapeHtml(lm.sign_text)}</td>
        <td class="mono text-xs">${CP.escapeHtml(lm.qr_code_value || "—")}</td>
        <td>${lm.reference_image_path ? `<a href="${CP.escapeHtml(lm.reference_image_path)}" target="_blank">View</a>` : "—"}</td>
        <td>${Math.round(lm.confidence_threshold * 100)}%</td>
        <td><button type="button" class="btn btn-ghost btn-sm" style="color:var(--danger);" data-del-lm="${lm.id}">Delete</button></td>
      </tr>
    `).join("") || `<tr><td colspan="7" class="text-muted">No landmarks yet.</td></tr>`;
    document.querySelectorAll("[data-del-lm]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const dr = await CP.apiFetch(`/api/admin/landmarks/${btn.dataset.delLm}`, { method: "DELETE" });
        if (dr.ok) { CP.toast("Landmark deleted."); loadOverview(); }
      });
    });

    // Edges table
    document.getElementById("adm-edges-tbody").innerHTML = state.edges.map((e) => `
      <tr>
        <td class="mono">#${e.id}</td>
        <td><strong>${CP.escapeHtml(e.from_label)}</strong> (F${e.from_floor_number}) ↔ <strong>${CP.escapeHtml(e.to_label)}</strong> (F${e.to_floor_number})</td>
        <td><span class="badge badge-navy">${CP.escapeHtml(e.edge_type)}</span></td>
        <td class="mono">${e.distance_m} m</td>
        <td>${e.is_accessible ? "Yes" : "No"}</td>
        <td><span class="badge ${e.is_blocked ? "badge-danger" : "badge-teal"}">${e.is_blocked ? "Blocked" : "Open"}</span>${e.block_reason ? `<br/><span class="text-xs text-muted">${CP.escapeHtml(e.block_reason)}</span>` : ""}</td>
        <td>
          <div class="flex gap-2">
            <button type="button" class="btn ${e.is_blocked ? "btn-primary" : "btn-amber"} btn-sm" data-toggle-block="${e.id}" data-cur-blocked="${e.is_blocked ? 1 : 0}">
              ${e.is_blocked ? "Unblock" : "Block"}
            </button>
            <button type="button" class="btn btn-ghost btn-sm" style="color:var(--danger);" data-del-edge="${e.id}">Delete</button>
          </div>
        </td>
      </tr>
    `).join("") || `<tr><td colspan="7" class="text-muted">No graph edges configured yet.</td></tr>`;

    document.querySelectorAll("[data-toggle-block]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const curBlocked = btn.dataset.curBlocked === "1";
        let reason = "";
        if (!curBlocked) {
          reason = prompt("Optional reason for blocking this path:", "Maintenance work") || "Blocked by admin";
        }
        const ur = await CP.apiFetch(`/api/admin/edges/${btn.dataset.toggleBlock}`, {
          method: "PATCH",
          body: { is_blocked: !curBlocked, block_reason: reason },
        });
        if (ur.ok) {
          CP.toast(!curBlocked ? "Path marked as blocked." : "Path reopened.");
          loadOverview();
        }
      });
    });
    document.querySelectorAll("[data-del-edge]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const dr = await CP.apiFetch(`/api/admin/edges/${btn.dataset.delEdge}`, { method: "DELETE" });
        if (dr.ok) { CP.toast("Edge deleted."); loadOverview(); }
      });
    });

    // Sessions table
    const sessions = sRes.ok ? sRes.data.sessions : [];
    document.getElementById("adm-sessions-tbody").innerHTML = sessions.map((s) => `
      <tr>
        <td><strong>${CP.escapeHtml(s.user_name)}</strong><br/><span class="text-xs text-muted">${CP.escapeHtml(s.user_email)}</span></td>
        <td>${CP.escapeHtml(s.building_name)}</td>
        <td class="text-xs">${CP.escapeHtml(s.start_label)} → ${CP.escapeHtml(s.end_label)}</td>
        <td><span class="badge ${CP.sourceBadgeClass(s.start_source)}">${CP.escapeHtml(s.start_source)}</span></td>
        <td class="mono">${s.total_distance_m} m</td>
        <td>${s.reroute_count}</td>
        <td><span class="badge ${s.status === "completed" ? "badge-teal" : s.status === "cancelled" ? "badge-danger" : "badge-amber"}">${CP.escapeHtml(s.status)}</span></td>
        <td class="text-xs text-muted">${CP.escapeHtml(s.started_at)}</td>
      </tr>
    `).join("") || `<tr><td colspan="8" class="text-muted">No navigation sessions recorded yet.</td></tr>`;

    // Building onboarding requests table
    const requests = reqRes && reqRes.ok ? (reqRes.data.requests || []) : [];
    const reqBody = document.getElementById("adm-requests-tbody");
    if (reqBody) {
      reqBody.innerHTML = requests.map((rq) => {
        const loc = [rq.city, rq.state, rq.country].filter(Boolean).join(", ");
        const cls = rq.status === "approved" ? "badge-teal" : rq.status === "declined" ? "badge-danger" : rq.status === "reviewed" ? "badge-navy" : "badge-amber";
        const statusLabel = rq.status === "declined" ? "rejected" : rq.status;
        const rawNotes = String(rq.notes || "");
        const mCoords = rawNotes.match(/\[coords:([^\]]+)\]/);
        const mRef = rawNotes.match(/\[ext_ref:([^\]]+)\]/);
        const mSrc = rawNotes.match(/\[source:([^\]]+)\]/);
        const cleanNotes = rawNotes.replace(/\[(coords|ext_ref|source):[^\]]+\]/g, "").trim();
        const badges = [
          mCoords ? `<span class="badge badge-navy" style="font-size:0.62rem;">Location ${CP.escapeHtml(mCoords[1])}</span>` : "",
          mSrc ? `<span class="badge badge-grey" style="font-size:0.62rem;">${CP.escapeHtml(mSrc[1])}</span>` : "",
          mRef ? `<span class="mono text-xs text-muted">${CP.escapeHtml(mRef[1])}</span>` : "",
        ].filter(Boolean).join(" ");
        return `
          <tr>
            <td><strong>${CP.escapeHtml(rq.building_name)}</strong><br/><span class="text-xs text-muted">${CP.escapeHtml(rq.organization || "—")}</span></td>
            <td class="text-xs">${CP.escapeHtml(loc || rq.address || "—")}${rq.address && loc ? `<br/><span class="text-muted">${CP.escapeHtml(rq.address)}</span>` : ""}</td>
            <td>${CP.escapeHtml(rq.category)}</td>
            <td class="mono">${rq.floors_estimate}</td>
            <td class="text-xs"><strong>${CP.escapeHtml(rq.contact_name)}</strong><br/>${CP.escapeHtml(rq.contact_email)}</td>
            <td class="text-xs">${badges}${cleanNotes ? `<div>${CP.escapeHtml(cleanNotes)}</div>` : ""}</td>
            <td><span class="badge ${cls}">${CP.escapeHtml(statusLabel)}</span></td>
            <td>
              <div class="flex flex-wrap gap-2">
                <button type="button" class="btn btn-primary btn-sm" data-req-setup="${rq.id}" data-req-floors="${rq.floors_estimate || ""}">${rq.status === "approved" ? "Open Setup" : "Approve &amp; Setup"}</button>
                ${rq.status !== "declined" ? `<button type="button" class="btn btn-outline btn-sm" data-req-status="declined" data-req-id="${rq.id}">Reject</button>` : ""}
              </div>
            </td>
          </tr>
        `;
      }).join("") || `<tr><td colspan="8" class="text-muted">No onboarding requests submitted yet.</td></tr>`;
      reqBody.querySelectorAll("[data-req-setup]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          btn.disabled = true;
          btn.textContent = "Importing…";
          const sr = await CP.apiFetch(`/api/admin/building-requests/${btn.dataset.reqSetup}/import-and-setup`, {
            method: "POST",
            body: {},
          });
          if (sr.ok) {
            CP.toast(sr.data.message || "Building imported — opening setup wizard!");
            state.buildingId = sr.data.building_id;
            await loadReferenceData();
            await loadOverview();
            document.getElementById("admin-building-filter").value = String(sr.data.building_id);
            const initEl = document.getElementById("init-floor-count");
            if (initEl && (sr.data.floors_estimate || btn.dataset.reqFloors)) {
              initEl.value = String(sr.data.floors_estimate || btn.dataset.reqFloors);
            }
            const bTab = document.querySelector('.tab-btn[data-tab="buildings"]');
            if (bTab) bTab.click();
          } else {
            CP.toast(sr.data.error || "Could not import request.", "error");
            btn.disabled = false;
            btn.textContent = "Approve & Setup";
          }
        });
      });
      reqBody.querySelectorAll("[data-req-id]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          const ur = await CP.apiFetch(`/api/admin/building-requests/${btn.dataset.reqId}`, {
            method: "PATCH",
            body: { status: btn.dataset.reqStatus },
          });
          if (ur.ok) { CP.toast(`Request marked ${btn.dataset.reqStatus}.`); loadBuildingDetails(); }
        });
      });
    }

    // Admin map preview floor tabs
    const tabsEl = document.getElementById("adm-map-floor-tabs");
    tabsEl.innerHTML = state.floors.map((f) => `
      <button type="button" class="floor-tab ${f.id === state.previewFloorId ? "active" : ""}" data-pfloor="${f.id}">${CP.escapeHtml(f.label)}</button>
    `).join("");
    tabsEl.querySelectorAll("[data-pfloor]").forEach((b) => {
      b.addEventListener("click", () => loadPreviewFloor(Number(b.dataset.pfloor)));
    });
    if (state.floors.length) {
      if (!state.previewFloorId || !state.floors.some((f) => f.id === state.previewFloorId)) {
        state.previewFloorId = state.floors[0].id;
      }
      await loadPreviewFloor(state.previewFloorId);
    }
    if (window.CPFloorEditor && state.buildingId) {
      window.CPFloorEditor.loadBuilding(state.buildingId, state.previewFloorId);
    }
  }

  async function loadPreviewFloor(floorId) {
    state.previewFloorId = floorId;
    document.querySelectorAll("[data-pfloor]").forEach((b) => {
      b.classList.toggle("active", Number(b.dataset.pfloor) === floorId);
    });
    const res = await CP.apiFetch(`/api/floors/${floorId}/map`);
    if (res.ok && adminMap) adminMap.setFloorData(res.data);
  }

  function formToJson(form) {
    const fd = new FormData(form);
    const obj = {};
    for (const [k, v] of fd.entries()) obj[k] = v;
    form.querySelectorAll('input[type="checkbox"]').forEach((cb) => { obj[cb.name] = cb.checked; });
    return obj;
  }

  const EB_ACC_FIELDS = [
    { id: "edit-bldg-acc-entrances", label: "Accessible entrances" },
    { id: "edit-bldg-acc-elevators", label: "Elevators & ramps" },
    { id: "edit-bldg-acc-stairs", label: "Staircases" },
    { id: "edit-bldg-acc-wheelchair", label: "Wheelchair accessibility" },
    { id: "edit-bldg-acc-exits", label: "Emergency exits" },
  ];
  let editBldgInitialSnapshot = null;

  function parseAccessibilityNotes(raw) {
    const out = {
      "edit-bldg-acc-entrances": "",
      "edit-bldg-acc-elevators": "",
      "edit-bldg-acc-stairs": "",
      "edit-bldg-acc-wheelchair": "",
      "edit-bldg-acc-exits": "",
      "edit-bldg-acc": "",
    };
    const extra = [];
    String(raw || "").split(/\r?\n/).forEach((line) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      const lower = trimmed.toLowerCase();
      let matched = false;
      for (const f of EB_ACC_FIELDS) {
        const prefix = f.label.toLowerCase() + ":";
        if (lower.startsWith(prefix)) {
          out[f.id] = trimmed.slice(prefix.length).trim();
          matched = true;
          break;
        }
      }
      if (!matched && lower.startsWith("additional notes:")) {
        extra.push(trimmed.slice("additional notes:".length).trim());
      } else if (!matched) {
        extra.push(trimmed);
      }
    });
    out["edit-bldg-acc"] = extra.filter(Boolean).join("\n");
    return out;
  }

  function serializeAccessibilityNotes() {
    const lines = [];
    for (const f of EB_ACC_FIELDS) {
      const val = (document.getElementById(f.id)?.value || "").trim();
      if (val) lines.push(`${f.label}: ${val}`);
    }
    const extra = (document.getElementById("edit-bldg-acc")?.value || "").trim();
    if (extra) lines.push(`Additional notes: ${extra}`);
    return lines.join("\n");
  }

  function getEditBuildingSnapshot() {
    return {
      name: (document.getElementById("edit-bldg-name")?.value || "").trim(),
      code: (document.getElementById("edit-bldg-code")?.value || "").trim().toUpperCase(),
      organization: (document.getElementById("edit-bldg-org")?.value || "").trim(),
      category: (document.getElementById("edit-bldg-cat")?.value || "").trim(),
      city: (document.getElementById("edit-bldg-city")?.value || "").trim(),
      state: (document.getElementById("edit-bldg-state")?.value || "").trim(),
      country: (document.getElementById("edit-bldg-country")?.value || "").trim(),
      address: (document.getElementById("edit-bldg-addr")?.value || "").trim(),
      latitude: (document.getElementById("edit-bldg-lat")?.value || "").trim(),
      longitude: (document.getElementById("edit-bldg-lon")?.value || "").trim(),
      status: document.getElementById("edit-bldg-status")?.value || "draft",
      is_demo: Boolean(document.getElementById("edit-bldg-demo")?.checked),
      accessibility_notes: serializeAccessibilityNotes(),
    };
  }

  function getEditBuildingChangedFields() {
    if (!editBldgInitialSnapshot) return [];
    const cur = getEditBuildingSnapshot();
    const labels = {
      name: "Building Name", code: "Unique Code", organization: "Organization",
      category: "Category", city: "City", state: "State", country: "Country",
      address: "Address", latitude: "Latitude", longitude: "Longitude",
      status: "Status", is_demo: "Sample Building Flag", accessibility_notes: "Accessibility Information",
    };
    return Object.keys(labels).filter((k) => cur[k] !== editBldgInitialSnapshot[k]).map((k) => labels[k]);
  }

  function updateEditBuildingCoordsPreview() {
    const box = document.getElementById("edit-bldg-loc-preview");
    if (!box) return { valid: true };
    const latRaw = (document.getElementById("edit-bldg-lat")?.value || "").trim();
    const lonRaw = (document.getElementById("edit-bldg-lon")?.value || "").trim();
    if (!latRaw && !lonRaw) {
      box.classList.remove("is-invalid");
      box.innerHTML = `<span class="text-xs text-muted">No new coordinates entered — existing saved coordinates will be preserved.</span>`;
      return { valid: true };
    }
    const lat = Number(latRaw);
    const lon = Number(lonRaw);
    if (!latRaw || !lonRaw || !Number.isFinite(lat) || !Number.isFinite(lon)) {
      box.classList.add("is-invalid");
      box.innerHTML = `<span class="text-xs" style="color:var(--danger);">Enter both latitude and longitude as valid decimal numbers.</span>`;
      return { valid: false, error: "Enter both latitude and longitude as valid decimal numbers." };
    }
    if (lat < -90 || lat > 90) {
      box.classList.add("is-invalid");
      box.innerHTML = `<span class="text-xs" style="color:var(--danger);">Latitude must be between -90 and 90.</span>`;
      return { valid: false, error: "Latitude must be between -90 and 90." };
    }
    if (lon < -180 || lon > 180) {
      box.classList.add("is-invalid");
      box.innerHTML = `<span class="text-xs" style="color:var(--danger);">Longitude must be between -180 and 180.</span>`;
      return { valid: false, error: "Longitude must be between -180 and 180." };
    }
    box.classList.remove("is-invalid");
    const osmUrl = `https://www.openstreetmap.org/?mlat=${encodeURIComponent(lat)}&mlon=${encodeURIComponent(lon)}#map=17/${encodeURIComponent(lat)}/${encodeURIComponent(lon)}`;
    box.innerHTML =
      `<span class="text-xs mono">Preview: <strong>${lat.toFixed(6)}, ${lon.toFixed(6)}</strong> <span class="text-muted">(not auto-saved)</span></span>` +
      `<a class="btn btn-outline btn-sm" href="${osmUrl}" target="_blank" rel="noopener noreferrer" style="padding:4px 10px;font-size:0.74rem;">OpenStreetMap Preview ↗</a>`;
    return { valid: true };
  }

  function updateEditBuildingDirtyUI() {
    const changed = getEditBuildingChangedFields();
    const coordCheck = updateEditBuildingCoordsPreview();
    const badge = document.getElementById("edit-bldg-dirty-badge");
    const saveBtn = document.getElementById("edit-bldg-save");
    const dirty = changed.length > 0;
    if (badge) {
      badge.className = `badge ${dirty ? "badge-amber" : "badge-grey"}`;
      badge.textContent = dirty ? `${changed.length} unsaved change${changed.length === 1 ? "" : "s"}` : "No changes";
    }
    if (saveBtn) {
      saveBtn.disabled = !dirty || !coordCheck.valid;
    }
  }

  function openEditBuilding(id) {
    const b = state.buildings.find((x) => x.id === id);
    if (!b) return;
    document.getElementById("edit-bldg-id").value = String(b.id);
    document.getElementById("edit-bldg-name").value = b.name || "";
    document.getElementById("edit-bldg-code").value = b.code || "";
    document.getElementById("edit-bldg-org").value = b.organization || "";
    document.getElementById("edit-bldg-cat").value = b.category || "Other";
    document.getElementById("edit-bldg-city").value = b.city || "";
    document.getElementById("edit-bldg-state").value = b.state || "";
    document.getElementById("edit-bldg-country").value = b.country || "India";
    document.getElementById("edit-bldg-addr").value = b.address || "";
    document.getElementById("edit-bldg-lat").value = b.latitude ?? "";
    document.getElementById("edit-bldg-lon").value = b.longitude ?? "";
    document.getElementById("edit-bldg-status").value = b.status || "draft";
    document.getElementById("edit-bldg-demo").checked = Boolean(b.is_demo);

    const parsedAcc = parseAccessibilityNotes(b.accessibility_notes || "");
    Object.entries(parsedAcc).forEach(([elId, val]) => {
      const el = document.getElementById(elId);
      if (el) el.value = val;
    });

    const errBox = document.getElementById("edit-bldg-error");
    if (errBox) { errBox.style.display = "none"; errBox.innerHTML = ""; }
    const saveBtn = document.getElementById("edit-bldg-save");
    if (saveBtn) { saveBtn.disabled = true; saveBtn.textContent = "Save Changes"; }
    editBldgInitialSnapshot = getEditBuildingSnapshot();
    updateEditBuildingDirtyUI();
    document.getElementById("edit-bldg-modal").classList.add("open");
  }

  async function loadFloorPositioning(floorId) {
    const out = document.getElementById("adm-positioning-lists");
    if (!out || !floorId) return;
    const res = await CP.apiFetch(`/api/admin/floors/${floorId}/positioning`);
    if (!res.ok) {
      out.textContent = "Unable to load positioning data for this floor.";
      return;
    }
    const ble = res.data.ble_beacons || [];
    const fps = res.data.wifi_fingerprints || [];
    let html = "";
    if (!ble.length && !fps.length) {
      out.innerHTML = `<div class="text-sm text-muted">No BLE beacons or Wi-Fi fingerprints configured on ${CP.escapeHtml(res.data.floor.label)} yet.</div>`;
      return;
    }
    if (ble.length) {
      html += `<div class="mb-2"><strong>BLE Beacons (${ble.length})</strong><div class="table-wrap mt-1"><table><thead><tr><th>Beacon ID</th><th>Label</th><th>(X, Y)</th><th>TX</th><th>Node</th><th></th></tr></thead><tbody>` +
        ble.map((b) => `<tr><td class="mono text-xs">${CP.escapeHtml(b.beacon_id)}</td><td>${CP.escapeHtml(b.label)}</td><td class="mono text-xs">${b.svg_x ?? "—"}, ${b.svg_y ?? "—"}</td><td class="mono">${b.tx_power ?? -59} dBm</td><td>${b.node_id ? "#" + b.node_id : "—"}</td><td><button type="button" class="btn btn-ghost btn-sm" style="color:var(--danger);" data-del-ble="${CP.escapeHtml(b.beacon_id)}">Remove</button></td></tr>`).join("") +
        `</tbody></table></div></div>`;
    }
    if (fps.length) {
      html += `<div><strong>Wi-Fi Fingerprints (${fps.length})</strong><div class="table-wrap mt-1"><table><thead><tr><th>ID</th><th>Label</th><th>(X, Y)</th><th>APs</th><th>Node</th><th></th></tr></thead><tbody>` +
        fps.map((f) => `<tr><td class="mono text-xs">${CP.escapeHtml(f.fp_id)}</td><td>${CP.escapeHtml(f.label)}</td><td class="mono text-xs">${f.svg_x ?? "—"}, ${f.svg_y ?? "—"}</td><td>${Object.keys(f.aps || {}).length}</td><td>${f.node_id ? "#" + f.node_id : "—"}</td><td><button type="button" class="btn btn-ghost btn-sm" style="color:var(--danger);" data-del-fp="${CP.escapeHtml(f.fp_id)}">Remove</button></td></tr>`).join("") +
        `</tbody></table></div></div>`;
    }
    out.innerHTML = html;
    out.querySelectorAll("[data-del-ble]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const dr = await CP.apiFetch(`/api/admin/floors/${floorId}/positioning/ble/${encodeURIComponent(btn.dataset.delBle)}`, { method: "DELETE" });
        if (dr.ok) { CP.toast("BLE beacon removed."); loadFloorPositioning(floorId); }
      });
    });
    out.querySelectorAll("[data-del-fp]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const dr = await CP.apiFetch(`/api/admin/floors/${floorId}/positioning/wifi/${encodeURIComponent(btn.dataset.delFp)}`, { method: "DELETE" });
        if (dr.ok) { CP.toast("Wi-Fi fingerprint removed."); loadFloorPositioning(floorId); }
      });
    });
  }

  async function runAdminDiscover(opts = {}) {
    const statusEl = document.getElementById("adm-discover-status");
    const listEl = document.getElementById("adm-discover-results");
    if (!statusEl || !listEl) return;
    const q = (document.getElementById("adm-discover-q")?.value || "").trim();
    const cat = document.getElementById("adm-discover-cat")?.value || "Hospitals and Clinics";

    const params = new URLSearchParams({ category: cat, radius_m: "5000" });
    if (opts.lat !== undefined && opts.lon !== undefined) {
      params.set("lat", String(opts.lat));
      params.set("lon", String(opts.lon));
    } else if (q) {
      params.set("q", q);
    } else {
      CP.toast("Enter a building name/address or click Use My Location.", "warn");
      return;
    }

    statusEl.style.display = "block";
    statusEl.textContent = "Searching real buildings…";
    listEl.innerHTML = "";
    const res = await CP.apiFetch(`/api/admin/buildings/discover?${params.toString()}`);
    if (!res.ok) {
      statusEl.textContent = res.data.error || "Discovery failed.";
      return;
    }
    const items = res.data.results || [];
    statusEl.textContent = items.length
      ? `Found ${items.length} real building(s). Click Import Building to add as a Draft.`
      : (res.data.message || "No matching real buildings found.");
    if (!items.length) return;

    listEl.innerHTML = items.map((it, idx) => {
      const distTxt = it.distance_m !== null && it.distance_m !== undefined
        ? (it.distance_m >= 1000 ? `${(it.distance_m / 1000).toFixed(2)} km` : `${Math.round(it.distance_m)} m`)
        : (it.distance_km !== null && it.distance_km !== undefined ? `${it.distance_km} km` : "");
      return `
        <div class="indoor-picker-item" style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;cursor:default;">
          <div style="flex:1;min-width:200px;">
            <strong style="font-size:0.93rem;">${CP.escapeHtml(it.name)}</strong>
            <span class="badge badge-navy" style="margin-left:6px;font-size:0.65rem;padding:2px 7px;">${CP.escapeHtml(it.category)}</span>
            ${distTxt ? `<span class="badge badge-grey" style="margin-left:4px;font-size:0.65rem;padding:2px 7px;">${CP.escapeHtml(distTxt)}</span>` : ""}
            <div class="text-xs text-muted" style="margin-top:2px;">${CP.escapeHtml(it.address || [it.city, it.state, it.country].filter(Boolean).join(", "))}</div>
            <div class="text-xs mono text-muted">${it.lat}, ${it.lon} · ${CP.escapeHtml(it.source)}</div>
          </div>
          ${it.already_imported
            ? `<button type="button" class="btn btn-outline btn-sm" data-manage-existing="${it.existing_building_id}">Already Imported · Manage</button>`
            : `<button type="button" class="btn btn-primary btn-sm" data-import-idx="${idx}">Import Building</button>`}
        </div>
      `;
    }).join("");

    listEl.querySelectorAll("[data-manage-existing]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.buildingId = Number(btn.dataset.manageExisting);
        document.getElementById("admin-building-filter").value = String(state.buildingId);
        loadOverview();
      });
    });
    listEl.querySelectorAll("[data-import-idx]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const picked = items[Number(btn.dataset.importIdx)];
        btn.disabled = true;
        btn.textContent = "Importing…";
        const ir = await CP.apiFetch("/api/admin/buildings/import", { method: "POST", body: picked });
        if (ir.ok) {
          CP.toast(ir.data.message || "Building imported as draft!");
          state.buildingId = ir.data.id;
          await loadReferenceData();
          await loadOverview();
          document.getElementById("admin-building-filter").value = String(ir.data.id);
          runAdminDiscover(opts);
        } else {
          CP.toast(ir.data.error || "Import failed.", "error");
          btn.disabled = false;
          btn.textContent = "Import Building";
        }
      });
    });
  }

  function bindForms() {
    document.querySelectorAll("[data-wizard-tab]").forEach((b) => {
      b.addEventListener("click", () => {
        const targetBtn = document.querySelector(`.tab-btn[data-tab="${b.dataset.wizardTab}"]`);
        if (targetBtn) targetBtn.click();
      });
    });
    const wizPubBtn = document.getElementById("wizard-publish-btn");
    if (wizPubBtn) {
      wizPubBtn.addEventListener("click", async () => {
        if (!state.buildingId) { CP.toast("Select or import a building first.", "warn"); return; }
        const vRes = await CP.apiFetch(`/api/admin/buildings/${state.buildingId}/validate`);
        if (!vRes.ok) { CP.toast(vRes.data.error || "Validation failed.", "error"); return; }
        const v = vRes.data.validation;
        if (!v.ready_to_publish) {
          CP.toast(`Not ready to publish yet: ${(v.warnings || ["Check floors, rooms, and paths."])[0]}`, "warn");
          const banner = document.getElementById("graph-health-banner");
          if (banner) {
            banner.className = "alert alert-warn mb-3";
            banner.style.display = "flex";
            banner.innerHTML = `<div><strong>Pre-Publish Validation Issues:</strong> ${(v.warnings || []).map(CP.escapeHtml).join(" · ")}</div>`;
          }
          return;
        }
        const pub = await CP.apiFetch(`/api/admin/buildings/${state.buildingId}`, {
          method: "PUT",
          body: { status: "active", strict_publish: true },
        });
        if (pub.ok) {
          CP.toast("Building validated & published live!");
          loadOverview();
        } else {
          CP.toast(pub.data.error || "Publish failed.", "error");
        }
      });
    }

    const discForm = document.getElementById("form-adm-discover");
    if (discForm) {
      discForm.addEventListener("submit", (e) => {
        e.preventDefault();
        runAdminDiscover();
      });
    }
    const discGpsBtn = document.getElementById("btn-adm-discover-gps");
    if (discGpsBtn) {
      discGpsBtn.addEventListener("click", () => {
        if (!navigator.geolocation) { CP.toast("Geolocation unavailable in this browser.", "warn"); return; }
        discGpsBtn.disabled = true;
        discGpsBtn.textContent = "Locating…";
        navigator.geolocation.getCurrentPosition(
          (pos) => {
            discGpsBtn.disabled = false;
            discGpsBtn.textContent = "📍 Use My Location (Nearby)";
            runAdminDiscover({ lat: pos.coords.latitude, lon: pos.coords.longitude });
          },
          (err) => {
            discGpsBtn.disabled = false;
            discGpsBtn.textContent = "📍 Use My Location (Nearby)";
            CP.toast(`Location failed: ${err.message}`, "warn");
          },
          { enableHighAccuracy: true, timeout: 10000 }
        );
      });
    }

    const autoFloorBtn = document.getElementById("btn-auto-connect-floor");
    if (autoFloorBtn) {
      autoFloorBtn.addEventListener("click", async () => {
        if (!state.previewFloorId) { CP.toast("Select a floor tab first.", "warn"); return; }
        const res = await CP.apiFetch(`/api/admin/floors/${state.previewFloorId}/auto-connect`, { method: "POST", body: {} });
        if (res.ok) { CP.toast(res.data.message); loadOverview(); }
        else CP.toast(res.data.error || "Auto-connect failed.", "error");
      });
    }
    const autoLiftsBtn = document.getElementById("btn-auto-connect-lifts");
    if (autoLiftsBtn) {
      autoLiftsBtn.addEventListener("click", async () => {
        if (!state.buildingId) { CP.toast("Select a building first.", "warn"); return; }
        const res = await CP.apiFetch(`/api/admin/buildings/${state.buildingId}/auto-connect-lifts`, { method: "POST", body: {} });
        if (res.ok) { CP.toast(res.data.message); loadOverview(); }
        else CP.toast(res.data.error || "Auto-connect lifts failed.", "error");
      });
    }
    const posFloorSel = document.getElementById("pos-floor-select");
    if (posFloorSel) posFloorSel.addEventListener("change", () => loadFloorPositioning(Number(posFloorSel.value)));
    const bleForm = document.getElementById("form-ble-beacon");
    if (bleForm) {
      bleForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fid = Number(document.getElementById("pos-floor-select").value);
        const res = await CP.apiFetch(`/api/admin/floors/${fid}/positioning/ble`, { method: "POST", body: formToJson(e.target) });
        if (res.ok) { CP.toast("BLE beacon saved."); e.target.reset(); loadFloorPositioning(fid); }
        else CP.toast(res.data.error || "Failed to save BLE beacon.", "error");
      });
    }
    const wifiForm = document.getElementById("form-wifi-fp");
    if (wifiForm) {
      wifiForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fid = Number(document.getElementById("pos-floor-select").value);
        const raw = formToJson(e.target);
        let aps = null;
        try { aps = JSON.parse(raw.aps_json || "{}"); } catch (_) { CP.toast("Invalid JSON in AP RSSI Map.", "error"); return; }
        const res = await CP.apiFetch(`/api/admin/floors/${fid}/positioning/wifi`, {
          method: "POST",
          body: { label: raw.label, node_id: raw.node_id, svg_x: raw.svg_x, svg_y: raw.svg_y, aps },
        });
        if (res.ok) { CP.toast("Wi-Fi fingerprint saved."); e.target.reset(); loadFloorPositioning(fid); }
        else CP.toast(res.data.error || "Failed to save fingerprint.", "error");
      });
    }
    document.getElementById("btn-bldg-use-gps").addEventListener("click", () => {
      if (!navigator.geolocation) {
        CP.toast("Geolocation unavailable in this browser.", "warn");
        return;
      }
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          document.getElementById("bldg-lat").value = pos.coords.latitude.toFixed(6);
          document.getElementById("bldg-lon").value = pos.coords.longitude.toFixed(6);
          CP.toast(`Captured current location (±${Math.round(pos.coords.accuracy)} m).`);
        },
        (err) => CP.toast(`Location failed: ${err.message}`, "warn"),
        { enableHighAccuracy: true, timeout: 10000 }
      );
    });

    document.getElementById("btn-suggest-qr").addEventListener("click", async () => {
      const floorId = document.getElementById("lm-floor-select").value;
      const nameInput = document.querySelector('#form-landmark input[name="name"]');
      const name = (nameInput && nameInput.value.trim()) || "LANDMARK";
      if (!state.buildingId || !floorId) {
        CP.toast("Select a building and floor first.", "warn");
        return;
      }
      const res = await CP.apiFetch(`/api/admin/landmarks/suggest-qr?building_id=${state.buildingId}&floor_id=${floorId}&name=${encodeURIComponent(name)}`);
      if (res.ok) {
        document.getElementById("lm-qr-input").value = res.data.qr_code_value;
        CP.toast("Generated unique building-scoped QR value.");
      } else {
        CP.toast(res.data.error || "Could not generate QR value.", "error");
      }
    });

    const editForm = document.getElementById("form-edit-building");
    if (editForm) {
      editForm.addEventListener("input", updateEditBuildingDirtyUI);
      editForm.addEventListener("change", updateEditBuildingDirtyUI);
    }

    const requestCloseEditModal = () => {
      const changed = getEditBuildingChangedFields();
      if (changed.length > 0 && !confirm("Discard unsaved building changes?")) return;
      document.getElementById("edit-bldg-modal").classList.remove("open");
      editBldgInitialSnapshot = null;
    };

    document.getElementById("edit-bldg-cancel").addEventListener("click", requestCloseEditModal);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && document.getElementById("edit-bldg-modal")?.classList.contains("open")) {
        requestCloseEditModal();
      }
    });

    document.getElementById("form-edit-building").addEventListener("submit", async (e) => {
      e.preventDefault();
      const saveBtn = document.getElementById("edit-bldg-save");
      const cancelBtn = document.getElementById("edit-bldg-cancel");
      const errBox = document.getElementById("edit-bldg-error");
      const showErr = (msg, warns = []) => {
        if (errBox) {
          const items = Array.isArray(warns) && warns.length
            ? `<ul style="margin:4px 0 0;padding-left:16px;">${warns.map((w) => `<li>${CP.escapeHtml(w)}</li>`).join("")}</ul>`
            : "";
          errBox.innerHTML = `<div><strong>Could not save changes:</strong> ${CP.escapeHtml(msg)}${items}</div>`;
          errBox.style.display = "block";
        }
        CP.toast(msg + (Array.isArray(warns) && warns.length ? " " + warns[0] : ""), "error");
      };

      if (saveBtn && saveBtn.disabled) return;
      if (errBox) { errBox.style.display = "none"; errBox.innerHTML = ""; }

      const id = Number(document.getElementById("edit-bldg-id")?.value);
      if (!Number.isInteger(id) || id <= 0) {
        showErr("Missing valid building ID. Close and reopen the modal.");
        return;
      }

      const snap = getEditBuildingSnapshot();
      if (!snap.name || !snap.code) {
        showErr("Building name and unique code are required.");
        return;
      }
      const coordCheck = updateEditBuildingCoordsPreview();
      if (!coordCheck.valid) {
        showErr(coordCheck.error || "Invalid coordinates.");
        return;
      }
      const changed = getEditBuildingChangedFields();
      if (!changed.length) {
        updateEditBuildingDirtyUI();
        return;
      }

      const confirmMsg =
        `Save changes to "${snap.name}"?\n\nModified fields:\n- ${changed.join("\n- ")}` +
        (snap.status === "active" && editBldgInitialSnapshot && editBldgInitialSnapshot.status !== "active"
          ? "\n\nNote: Changing status to Active requires full validation before publishing."
          : "");
      if (!confirm(confirmMsg)) return;

      const body = { ...snap, strict_publish: snap.status === "active" };

      if (saveBtn) { saveBtn.disabled = true; saveBtn.textContent = "Saving…"; }
      if (cancelBtn) cancelBtn.disabled = true;

      let res;
      try {
        res = await CP.apiFetch(`/api/admin/buildings/${id}`, { method: "PUT", body });
      } catch (err) {
        res = { ok: false, data: { error: err && err.message ? err.message : "Network error while saving." } };
      } finally {
        if (saveBtn) { saveBtn.disabled = false; saveBtn.textContent = "Save Changes"; }
        if (cancelBtn) cancelBtn.disabled = false;
      }

      if (res && res.ok && res.data && res.data.id) {
        document.getElementById("edit-bldg-modal").classList.remove("open");
        editBldgInitialSnapshot = null;
        const warns = res.data.validation && res.data.validation.warnings;
        CP.toast(warns && warns.length ? `Building updated (${warns.length} validation warning(s)).` : "Building updated successfully.");
        await loadOverview();
      } else {
        const warns = (res && res.data && res.data.validation && res.data.validation.warnings) || [];
        showErr((res && res.data && res.data.error) || "Failed to update building.", warns);
        updateEditBuildingDirtyUI();
      }
    });

    const valBtn = document.getElementById("btn-validate-publish");
    if (valBtn) {
      valBtn.addEventListener("click", async () => {
        if (!state.buildingId) {
          CP.toast("Select a building first.", "warn");
          return;
        }
        const res = await CP.apiFetch(`/api/admin/buildings/${state.buildingId}/validate`);
        const banner = document.getElementById("graph-health-banner");
        if (!res.ok) {
          CP.toast(res.data.error || "Validation failed.", "error");
          return;
        }
        const v = res.data.validation;
        banner.className = `alert ${v.ready_to_publish ? "alert-info" : "alert-warn"} mb-3`;
        banner.style.display = "flex";
        banner.innerHTML = v.ready_to_publish
          ? `<div><strong>Ready to Publish (${CP.escapeHtml(res.data.building.name)}):</strong> ${v.registered_floors} floor(s), ${v.room_count} room(s), ${v.node_count} nodes, ${v.edge_count} edges, ${v.accessible_cross_floor_edges} accessible lift link(s), ${v.qr_landmark_count} QR landmark(s) all connected.</div>`
          : `<div><strong>Pre-Publish Validation Issues (${CP.escapeHtml(res.data.building.name)}):</strong> ${(v.warnings || []).map(CP.escapeHtml).join(" · ") || "Check floors and graph connectivity."}</div>`;
        CP.toast(v.ready_to_publish ? "All floor connections & navigation paths are valid!" : "Validation found issues — see notice above.", v.ready_to_publish ? "info" : "warn");
      });
    }

    document.getElementById("bldg-category-select").addEventListener("change", (e) => {
      document.getElementById("bldg-custom-cat-wrap").style.display = e.target.value === "Other" ? "block" : "none";
    });

    document.getElementById("form-add-country").addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await CP.apiFetch("/api/admin/countries", { method: "POST", body: formToJson(e.target) });
      if (res.ok) { CP.toast("Country added!"); e.target.reset(); loadReferenceData(); }
      else CP.toast(res.data.error || "Failed to add country.", "error");
    });
    document.getElementById("form-add-state").addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await CP.apiFetch("/api/admin/states", { method: "POST", body: formToJson(e.target) });
      if (res.ok) { CP.toast("State/region added!"); e.target.reset(); loadReferenceData(); }
      else CP.toast(res.data.error || "Failed to add state.", "error");
    });
    document.getElementById("form-add-city").addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await CP.apiFetch("/api/admin/cities", { method: "POST", body: formToJson(e.target) });
      if (res.ok) { CP.toast("City/town added!"); e.target.reset(); loadReferenceData(); }
      else CP.toast(res.data.error || "Failed to add city.", "error");
    });
    document.getElementById("form-add-category").addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await CP.apiFetch("/api/admin/categories", { method: "POST", body: formToJson(e.target) });
      if (res.ok) { CP.toast("Custom building category added!"); e.target.reset(); loadReferenceData(); }
      else CP.toast(res.data.error || "Failed to add category.", "error");
    });

    document.getElementById("form-building").addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = formToJson(e.target);
      const customCat = document.getElementById("bldg-custom-cat").value.trim();
      if (body.category === "Other" && customCat) body.category = customCat;
      const res = await CP.apiFetch("/api/admin/buildings", { method: "POST", body });
      if (res.ok) {
        CP.toast("Building registered and location/category indexed!");
        e.target.reset();
        document.getElementById("bldg-custom-cat-wrap").style.display = "none";
        loadReferenceData();
        loadOverview();
      } else CP.toast(res.data.error || "Failed to add building.", "error");
    });

    const blockForm = document.getElementById("form-block");
    if (blockForm) {
      blockForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.buildingId) { CP.toast("Select a building first.", "warn"); return; }
        const body = formToJson(e.target);
        body.building_id = state.buildingId;
        const res = await CP.apiFetch("/api/admin/blocks", { method: "POST", body });
        if (res.ok) { CP.toast("Block added."); e.target.reset(); loadOverview(); }
        else CP.toast(res.data.error || "Failed to add block.", "error");
      });
    }

    const initFloorsForm = document.getElementById("form-init-floors");
    if (initFloorsForm) {
      ["init-block-select", "init-floor-count", "init-start-level"].forEach((id) => {
        const el = document.getElementById(id);
        if (!el) return;
        const evt = el.tagName === "SELECT" ? "change" : "input";
        el.addEventListener(evt, () => {
          state.initFloorsUserEdited = true;
          renderInitFloorsPreview();
        });
      });
      initFloorsForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!state.buildingId) { CP.toast("Select or import a building first.", "warn"); return; }
        const submitBtn = document.getElementById("btn-init-floors-submit");
        if (submitBtn && submitBtn.disabled) {
          CP.toast("All requested floor levels already exist for this block.", "info");
          return;
        }
        const body = formToJson(e.target);
        if (body.block_id !== "" && body.block_id !== undefined && body.block_id !== null) {
          body.block_id = Number(body.block_id);
        }
        const res = await CP.apiFetch(`/api/admin/buildings/${state.buildingId}/init-floors`, { method: "POST", body });
        if (res.ok) { CP.toast(res.data.message); loadOverview(); }
        else CP.toast(res.data.error || "Failed to initialize floors.", "error");
      });
    }

    document.getElementById("form-floor").addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = formToJson(e.target);
      body.building_id = state.buildingId;
      const res = await CP.apiFetch("/api/admin/floors", { method: "POST", body });
      if (res.ok) { CP.toast("Floor created."); e.target.reset(); loadOverview(); }
      else CP.toast(res.data.error || "Failed to add floor.", "error");
    });

    document.getElementById("form-upload-map").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      const fid = Number(fd.get("floor_id") || 0);
      const fl = (state.floors || []).find((f) => Number(f.id) === fid);
      if (fl && fl.map_image_path) {
        const ok = confirm(
          `Floor '${fl.label}' already has an uploaded map.\n\nReplace the active map reference? (The existing file in Supabase Storage will be preserved.)`
        );
        if (!ok) return;
        fd.append("confirm_replace", "true");
      }
      const res = await CP.apiFetch(`/api/admin/floors/${fid}/upload-map`, { method: "POST", body: fd });
      if (res.ok) { CP.toast("Floor plan uploaded and calibrated!"); e.target.reset(); loadOverview(); }
      else CP.toast(res.data.error || "Upload failed.", "error");
    });

    document.getElementById("form-room").addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = formToJson(e.target);
      body.building_id = state.buildingId;
      const res = await CP.apiFetch("/api/admin/rooms", { method: "POST", body });
      if (res.ok) { CP.toast("Room added."); e.target.reset(); loadOverview(); }
      else CP.toast(res.data.error || "Failed to add room.", "error");
    });

    document.getElementById("form-landmark").addEventListener("submit", async (e) => {
      e.preventDefault();
      const fd = new FormData(e.target);
      fd.append("building_id", state.buildingId);
      const res = await CP.apiFetch("/api/admin/landmarks", { method: "POST", body: fd });
      if (res.ok) { CP.toast("Landmark registered."); e.target.reset(); loadOverview(); }
      else CP.toast(res.data.error || "Failed to register landmark.", "error");
    });

    document.getElementById("form-node").addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await CP.apiFetch("/api/admin/nodes", { method: "POST", body: formToJson(e.target) });
      if (res.ok) { CP.toast("Navigation node added."); loadOverview(); }
      else CP.toast(res.data.error || "Failed to add node.", "error");
    });

    document.getElementById("form-edge").addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await CP.apiFetch("/api/admin/edges", { method: "POST", body: formToJson(e.target) });
      if (res.ok) { CP.toast("Edge connected."); loadOverview(); }
      else CP.toast(res.data.error || "Failed to add edge.", "error");
    });

    document.getElementById("form-settings").addEventListener("submit", async (e) => {
      e.preventDefault();
      const res = await CP.apiFetch("/api/admin/settings", { method: "PUT", body: formToJson(e.target) });
      if (res.ok) { CP.toast("Settings updated."); loadOverview(); }
      else CP.toast(res.data.error || "Failed to update settings.", "error");
    });
  }

  function renderMbTemplateTargets() {
    const srcEl = document.getElementById("mb-tpl-source");
    const box = document.getElementById("mb-tpl-targets");
    const applyBtn = document.getElementById("btn-mb-tpl-apply");
    if (!srcEl || !box) return;
    if (applyBtn) applyBtn.disabled = true;
    const srcId = Number(srcEl.value || 0);
    const others = (state.floors || []).filter((f) => Number(f.id) !== srcId);
    if (!others.length) {
      box.innerHTML = `<span class="text-muted">No other floors available in this building.</span>`;
      return;
    }
    box.innerHTML = others.map((f) => {
      const prefix = f.block_name ? `${f.block_name} · ` : "";
      const isGround = Number(f.floor_number) === 0;
      const note = isGround ? ` <span class="text-muted">(different layout — kept separate)</span>` : "";
      return `<label class="checkbox-row" style="margin:0;padding:4px 8px;border:1px solid var(--border);border-radius:8px;background:var(--bg-card);${isGround ? "opacity:0.75;" : ""}">` +
        `<input type="checkbox" class="mb-tpl-target-cb" value="${f.id}" />` +
        `<span>${CP.escapeHtml(prefix + f.label)} (L${f.floor_number})${note}</span></label>`;
    }).join("");
    box.querySelectorAll(".mb-tpl-target-cb").forEach((cb) => {
      cb.addEventListener("change", () => {
        if (applyBtn) applyBtn.disabled = true;
      });
    });
  }

  function getSelectedMbTargetIds() {
    return Array.from(document.querySelectorAll(".mb-tpl-target-cb:checked"))
      .map((cb) => Number(cb.value))
      .filter((n) => Number.isFinite(n) && n > 0);
  }

  function renderMbProgress(data) {
    const box = document.getElementById("mb-progress-box");
    if (!box) return;
    const checks = Array.isArray(data.checks) ? data.checks : [];
    const actions = Array.isArray(data.next_actions) ? data.next_actions : [];
    const ready = Boolean(data.ready_to_publish);
    const bName = (data.building && data.building.name) || "Selected Building";
    box.style.display = "block";
    box.innerHTML =
      `<div class="flex flex-wrap items-center justify-between gap-2 mb-2">` +
      `<strong class="text-sm">${CP.escapeHtml(bName)} — Configuration Readiness</strong>` +
      `<span class="badge ${ready ? "badge-teal" : "badge-amber"}">${ready ? "Ready for Publish Validation" : "Setup Incomplete"}</span>` +
      `</div>` +
      `<div class="flex flex-wrap gap-2 mb-2">` +
      checks.map((c) => `<span class="badge ${c.passed ? "badge-teal" : "badge-amber"}" style="font-weight:500;">${c.passed ? "✓" : "!"} ${CP.escapeHtml(c.label)}</span>`).join("") +
      `</div>` +
      (actions.length
        ? `<div class="text-xs text-muted"><strong>Next steps:</strong> ${actions.map(CP.escapeHtml).join(" · ")}</div>`
        : `<div class="text-xs text-muted">All required setup checks passed.</div>`);
  }

  const MB_SVG_NS = "http://www.w3.org/2000/svg";
  const MB_ROOM_TYPES = [
    { value: "room", label: "Classroom" },
    { value: "lab", label: "Laboratory" },
    { value: "auditorium", label: "Seminar Hall" },
    { value: "office", label: "Faculty Cabin" },
    { value: "facility", label: "Corridor" },
    { value: "stairs", label: "Staircase" },
    { value: "lift", label: "Lift" },
    { value: "restroom", label: "Restroom" },
  ];
  const MB_GENERIC_RE = /^(room candidate|corridor candidate|boundary|corridor band|unlabeled contour)\s*#?\d*$/i;
  const mbState = {
    imageUrl: "",
    mapWidth: 1000,
    mapHeight: 620,
    items: [],
    selectedId: null,
    tool: "select",
    zoom: 1,
    panX: 0,
    panY: 0,
    drag: null,
    manualSeq: 1,
    pendingSave: [],
    overlayBound: false,
  };

  function mbSvgEl(tag, attrs = {}, text = null) {
    const el = document.createElementNS(MB_SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== null && v !== undefined) el.setAttribute(k, String(v));
    }
    if (text !== null) el.textContent = text;
    return el;
  }

  function mbTypeLabel(val) {
    const found = MB_ROOM_TYPES.find((t) => t.value === val);
    return found ? found.label : val;
  }

  function mbUpdateSelectedDims() {
    const lbl = document.getElementById("mb-selected-dims");
    const delBtn = document.getElementById("mb-btn-del-selected");
    const it = mbState.items.find((x) => x.temp_id === mbState.selectedId);
    if (delBtn) delBtn.disabled = !it;
    if (!lbl) return;
    if (!it) {
      lbl.textContent = "Click a boundary to inspect coords";
      return;
    }
    lbl.textContent = `${it.label}: X=${Math.round(it.svg_x)}, Y=${Math.round(it.svg_y)}, W=${Math.round(it.width)}×H=${Math.round(it.height)}`;
  }

  function mbGetSvgPoint(svg, clientX, clientY) {
    const pt = svg.createSVGPoint();
    pt.x = clientX;
    pt.y = clientY;
    const ctm = svg.getScreenCTM();
    if (!ctm) return { x: 0, y: 0 };
    const p = pt.matrixTransform(ctm.inverse());
    return { x: (p.x - mbState.panX) / mbState.zoom, y: (p.y - mbState.panY) / mbState.zoom };
  }

  function mbRenderOverlay(svgId = "mb-overlay-svg", itemsOverride = null, readOnly = false) {
    const svg = document.getElementById(svgId);
    if (!svg) return;
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    const w = mbState.mapWidth;
    const h = mbState.mapHeight;
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);

    const layer = mbSvgEl("g", { id: readOnly ? "mb-cfm-layer" : "mb-ov-layer" });
    if (!readOnly) {
      layer.setAttribute("transform", `translate(${mbState.panX}, ${mbState.panY}) scale(${mbState.zoom})`);
    }
    layer.appendChild(mbSvgEl("rect", { x: 0, y: 0, width: w, height: h, fill: "#140D1E" }));
    if (mbState.imageUrl) {
      layer.appendChild(mbSvgEl("image", {
        href: mbState.imageUrl, x: 0, y: 0, width: w, height: h,
        preserveAspectRatio: "xMidYMid meet", opacity: 0.92,
      }));
    }

    const list = itemsOverride || mbState.items;
    list.forEach((it) => {
      const isSel = !readOnly && it.temp_id === mbState.selectedId;
      const isCor = Boolean(it.is_corridor || it.room_type === "facility");
      const active = readOnly ? true : Boolean(it.checked);
      const fill = readOnly
        ? "rgba(61,214,198,0.28)"
        : !active ? "rgba(185,163,199,0.08)"
          : isCor ? "rgba(167,43,174,0.18)" : "rgba(213,43,117,0.24)";
      const stroke = readOnly
        ? "#3DD6C6"
        : isSel ? "#FFFFFF" : !active ? "rgba(185,163,199,0.45)" : isCor ? "#E28BE8" : "#FF4D9A";

      const g = mbSvgEl("g", { "data-mb-rect": it.temp_id, style: readOnly ? "" : "cursor:pointer;" });
      g.appendChild(mbSvgEl("rect", {
        x: it.svg_x, y: it.svg_y, width: it.width, height: it.height, rx: 4,
        fill, stroke,
        "stroke-width": isSel || readOnly ? 2.6 : 1.8,
        "stroke-dasharray": isCor ? "6 4" : (!active ? "4 4" : null),
      }));
      const disp = [it.code, it.name].filter(Boolean).join(" ") || it.label;
      const cx = Number(it.svg_x) + Number(it.width) / 2;
      const cy = Number(it.svg_y) + Number(it.height) / 2;
      const badgeW = Math.min(Number(it.width) - 4, Math.max(44, disp.length * 6.5 + 10));
      if (badgeW >= 34 && Number(it.height) >= 22) {
        g.appendChild(mbSvgEl("rect", {
          x: cx - badgeW / 2, y: cy - 9, width: badgeW, height: 18, rx: 4,
          fill: "rgba(17,16,26,0.78)", "pointer-events": "none",
        }));
      }
      g.appendChild(mbSvgEl("text", {
        x: cx, y: cy + 3.5, "text-anchor": "middle",
        "font-size": 10.5, "font-weight": 700, fill: readOnly ? "#E8FFF9" : "#FFFFFF", "pointer-events": "none",
      }, disp.length > 20 ? disp.slice(0, 18) + "…" : disp));

      if (isSel && !readOnly && mbState.tool === "select") {
        g.appendChild(mbSvgEl("rect", {
          x: Number(it.svg_x) + Number(it.width) - 6,
          y: Number(it.svg_y) + Number(it.height) - 6,
          width: 12, height: 12, rx: 2,
          fill: "#D52B75", stroke: "#FFFFFF", "stroke-width": 1.6,
          "data-mb-resize": it.temp_id, style: "cursor:nwse-resize;",
        }));
      }
      layer.appendChild(g);
    });

    if (!readOnly && mbState.drag && mbState.drag.mode === "draw" && mbState.drag.preview) {
      const r = mbState.drag.preview;
      layer.appendChild(mbSvgEl("rect", {
        x: r.x, y: r.y, width: r.w, height: r.h, rx: 4,
        fill: "rgba(61,214,198,0.22)", stroke: "#3DD6C6", "stroke-width": 2.2, "stroke-dasharray": "6 4",
      }));
    }

    svg.appendChild(layer);
    if (!readOnly) mbUpdateSelectedDims();
  }

  function mbSyncRowInputs(it) {
    const tr = document.querySelector(`#mb-candidates-tbody tr[data-mb-id="${it.temp_id}"]`);
    if (!tr) return;
    const xEl = tr.querySelector("[data-mb-x]");
    const yEl = tr.querySelector("[data-mb-y]");
    const wEl = tr.querySelector("[data-mb-w]");
    const hEl = tr.querySelector("[data-mb-h]");
    if (xEl) xEl.value = String(Math.round(it.svg_x));
    if (yEl) yEl.value = String(Math.round(it.svg_y));
    if (wEl) wEl.value = String(Math.round(it.width));
    if (hEl) hEl.value = String(Math.round(it.height));
  }

  function mbHighlightTableRow() {
    document.querySelectorAll("#mb-candidates-tbody tr").forEach((tr) => {
      const active = tr.dataset.mbId === mbState.selectedId;
      tr.style.outline = active ? "2px solid var(--pink)" : "";
      tr.style.background = active ? "rgba(213,43,117,0.12)" : "";
    });
  }

  function renderMbCandidates(items) {
    const tbody = document.getElementById("mb-candidates-tbody");
    const wrap = document.getElementById("mb-candidates-wrap");
    if (!tbody || !wrap) return;
    mbState.items = Array.isArray(items) ? items : [];
    if (!mbState.items.length) {
      tbody.innerHTML = "";
      wrap.style.display = "none";
      mbState.selectedId = null;
      mbRenderOverlay();
      return;
    }
    tbody.innerHTML = mbState.items.map((it) => {
      const typeOpts = MB_ROOM_TYPES.map(
        (t) => `<option value="${t.value}" ${it.room_type === t.value ? "selected" : ""}>${t.label}</option>`
      ).join("");
      return `
        <tr data-mb-id="${CP.escapeHtml(it.temp_id)}">
          <td><input type="checkbox" data-mb-use ${it.checked ? "checked" : ""} aria-label="Include ${CP.escapeHtml(it.label)}" /></td>
          <td class="mono text-xs text-muted" style="white-space:nowrap;cursor:pointer;" data-mb-pick>${CP.escapeHtml(it.label)}</td>
          <td><input class="form-control text-xs mono" style="min-width:74px;padding:4px 6px;" data-mb-code value="${CP.escapeHtml(it.code || "")}" placeholder="e.g. 8102" /></td>
          <td><input class="form-control text-xs" style="min-width:120px;padding:4px 6px;" data-mb-name value="${CP.escapeHtml(it.name || "")}" placeholder="${it.is_corridor ? "e.g. Central Corridor" : "e.g. Lab A"}" /></td>
          <td><select class="form-control text-xs" style="min-width:110px;padding:4px 6px;" data-mb-type>${typeOpts}</select></td>
          <td>
            <div class="flex gap-1" style="min-width:190px;">
              <input class="form-control mono text-xs" style="width:46px;padding:4px;" type="number" step="1" data-mb-x value="${Math.round(it.svg_x)}" title="X" />
              <input class="form-control mono text-xs" style="width:46px;padding:4px;" type="number" step="1" data-mb-y value="${Math.round(it.svg_y)}" title="Y" />
              <input class="form-control mono text-xs" style="width:46px;padding:4px;" type="number" min="16" step="1" data-mb-w value="${Math.round(it.width)}" title="Width" />
              <input class="form-control mono text-xs" style="width:46px;padding:4px;" type="number" min="16" step="1" data-mb-h value="${Math.round(it.height)}" title="Height" />
            </div>
          </td>
          <td><button type="button" class="btn btn-ghost btn-sm" style="color:var(--danger);padding:2px 6px;" data-mb-del title="Remove boundary">✕</button></td>
        </tr>`;
    }).join("");

    tbody.querySelectorAll("tr").forEach((tr) => {
      const id = tr.dataset.mbId;
      const it = mbState.items.find((x) => x.temp_id === id);
      if (!it) return;
      const selectRow = () => {
        mbState.selectedId = id;
        mbHighlightTableRow();
        mbRenderOverlay();
      };
      tr.querySelector("[data-mb-pick]")?.addEventListener("click", selectRow);
      tr.querySelector("[data-mb-use]")?.addEventListener("change", (e) => {
        it.checked = e.target.checked;
        mbRenderOverlay();
      });
      tr.querySelector("[data-mb-code]")?.addEventListener("input", (e) => {
        it.code = e.target.value;
        mbRenderOverlay();
      });
      tr.querySelector("[data-mb-name]")?.addEventListener("input", (e) => {
        it.name = e.target.value;
        mbRenderOverlay();
      });
      tr.querySelector("[data-mb-type]")?.addEventListener("change", (e) => {
        it.room_type = e.target.value;
        it.is_corridor = e.target.value === "facility";
        mbRenderOverlay();
      });
      ["x", "y", "w", "h"].forEach((k) => {
        const keyMap = { x: "svg_x", y: "svg_y", w: "width", h: "height" };
        tr.querySelector(`[data-mb-${k}]`)?.addEventListener("input", (e) => {
          const val = Number(e.target.value);
          if (!Number.isFinite(val)) return;
          it[keyMap[k]] = (k === "w" || k === "h") ? Math.max(16, val) : Math.max(0, val);
          mbRenderOverlay();
        });
      });
      tr.querySelector("[data-mb-del]")?.addEventListener("click", () => {
        mbState.items = mbState.items.filter((x) => x.temp_id !== id);
        if (mbState.selectedId === id) mbState.selectedId = null;
        renderMbCandidates(mbState.items);
      });
    });

    wrap.style.display = "block";
    mbHighlightTableRow();
    mbRenderOverlay();
  }

  function mbSetTool(tool) {
    mbState.tool = tool;
    document.getElementById("mb-tool-select")?.classList.toggle("active", tool === "select");
    document.getElementById("mb-tool-draw")?.classList.toggle("active", tool === "draw");
    const svg = document.getElementById("mb-overlay-svg");
    if (svg) svg.style.cursor = tool === "draw" ? "crosshair" : "default";
    mbRenderOverlay();
  }

  function mbBindOverlayEvents() {
    if (mbState.overlayBound) return;
    const svg = document.getElementById("mb-overlay-svg");
    if (!svg) return;
    mbState.overlayBound = true;

    svg.addEventListener("wheel", (e) => {
      e.preventDefault();
      const next = Math.max(0.6, Math.min(4, mbState.zoom * (e.deltaY < 0 ? 1.15 : 0.87)));
      const pt = mbGetSvgPoint(svg, e.clientX, e.clientY);
      const ratio = next / mbState.zoom;
      mbState.panX = pt.x - (pt.x - mbState.panX) * ratio;
      mbState.panY = pt.y - (pt.y - mbState.panY) * ratio;
      mbState.zoom = next;
      mbRenderOverlay();
    }, { passive: false });

    svg.addEventListener("pointerdown", (e) => {
      const pt = mbGetSvgPoint(svg, e.clientX, e.clientY);
      const cx = Math.max(0, Math.min(mbState.mapWidth, pt.x));
      const cy = Math.max(0, Math.min(mbState.mapHeight, pt.y));

      if (mbState.tool === "draw") {
        mbState.drag = { mode: "draw", sx: cx, sy: cy, preview: { x: cx, y: cy, w: 0, h: 0 } };
        svg.setPointerCapture(e.pointerId);
        return;
      }
      const resizeId = e.target.getAttribute && e.target.getAttribute("data-mb-resize");
      if (resizeId) {
        mbState.selectedId = resizeId;
        mbState.drag = { mode: "resize", id: resizeId };
        svg.setPointerCapture(e.pointerId);
        return;
      }
      const g = e.target.closest("[data-mb-rect]");
      if (g) {
        const id = g.getAttribute("data-mb-rect");
        const it = mbState.items.find((x) => x.temp_id === id);
        if (it) {
          mbState.selectedId = id;
          mbState.drag = { mode: "move", id, offX: cx - it.svg_x, offY: cy - it.svg_y };
          svg.setPointerCapture(e.pointerId);
          mbHighlightTableRow();
          const row = document.querySelector(`#mb-candidates-tbody tr[data-mb-id="${id}"]`);
          if (row) row.scrollIntoView({ block: "nearest" });
          mbRenderOverlay();
        }
        return;
      }
      mbState.selectedId = null;
      mbHighlightTableRow();
      mbRenderOverlay();
    });

    svg.addEventListener("pointermove", (e) => {
      if (!mbState.drag) return;
      const pt = mbGetSvgPoint(svg, e.clientX, e.clientY);
      const cx = Math.max(0, Math.min(mbState.mapWidth, pt.x));
      const cy = Math.max(0, Math.min(mbState.mapHeight, pt.y));
      if (mbState.drag.mode === "draw") {
        mbState.drag.preview = {
          x: Math.min(mbState.drag.sx, cx),
          y: Math.min(mbState.drag.sy, cy),
          w: Math.abs(cx - mbState.drag.sx),
          h: Math.abs(cy - mbState.drag.sy),
        };
        mbRenderOverlay();
      } else if (mbState.drag.mode === "move") {
        const it = mbState.items.find((x) => x.temp_id === mbState.drag.id);
        if (it) {
          it.svg_x = Math.round(Math.max(0, Math.min(mbState.mapWidth - it.width, cx - mbState.drag.offX)));
          it.svg_y = Math.round(Math.max(0, Math.min(mbState.mapHeight - it.height, cy - mbState.drag.offY)));
          mbSyncRowInputs(it);
          mbRenderOverlay();
        }
      } else if (mbState.drag.mode === "resize") {
        const it = mbState.items.find((x) => x.temp_id === mbState.drag.id);
        if (it) {
          it.width = Math.round(Math.max(16, Math.min(mbState.mapWidth - it.svg_x, cx - it.svg_x)));
          it.height = Math.round(Math.max(16, Math.min(mbState.mapHeight - it.svg_y, cy - it.svg_y)));
          mbSyncRowInputs(it);
          mbRenderOverlay();
        }
      }
    });

    const end = () => {
      if (!mbState.drag) return;
      if (mbState.drag.mode === "draw") {
        const r = mbState.drag.preview;
        mbState.drag = null;
        if (r && r.w >= 16 && r.h >= 16) {
          const newId = `manual-${mbState.manualSeq++}`;
          mbState.items.push({
            temp_id: newId,
            label: `Manual #${mbState.manualSeq - 1}`,
            code: "",
            name: "",
            room_type: "room",
            is_corridor: false,
            svg_x: Math.round(r.x),
            svg_y: Math.round(r.y),
            width: Math.round(r.w),
            height: Math.round(r.h),
            checked: true,
          });
          mbState.selectedId = newId;
          mbSetTool("select");
          renderMbCandidates(mbState.items);
          const codeIn = document.querySelector(`#mb-candidates-tbody tr[data-mb-id="${newId}"] [data-mb-code]`);
          if (codeIn) codeIn.focus();
        } else {
          mbRenderOverlay();
        }
        return;
      }
      mbState.drag = null;
    };
    svg.addEventListener("pointerup", end);
    svg.addEventListener("pointercancel", end);
  }

  function resetMbPanels() {
    const box = document.getElementById("mb-progress-box");
    const status = document.getElementById("mb-analyze-status");
    const out = document.getElementById("mb-tpl-output");
    const applyBtn = document.getElementById("btn-mb-tpl-apply");
    if (box) { box.style.display = "none"; box.innerHTML = ""; }
    if (status) status.textContent = "";
    if (out) out.textContent = "";
    if (applyBtn) applyBtn.disabled = true;
    if (mbState.imageUrl) {
      URL.revokeObjectURL(mbState.imageUrl);
      mbState.imageUrl = "";
    }
    renderMbCandidates([]);
  }

  async function loadQualityAudit() {
    if (!state.buildingId) return;
    const badge = document.getElementById("adm-audit-status-badge");
    const tbody = document.getElementById("adm-audit-floors-tbody");
    const accBanner = document.getElementById("audit-accessibility-banner");
    const issuesBox = document.getElementById("adm-audit-issues-box");
    const res = await CP.apiFetch(`/api/admin/audit/${state.buildingId}`);
    if (!res.ok) {
      if (badge) { badge.className = "badge badge-danger"; badge.textContent = "Audit failed"; }
      return;
    }
    const { summary, floors, issues } = res.data;
    if (badge) {
      badge.className = `badge ${summary.ready_to_publish ? "badge-teal" : "badge-amber"}`;
      badge.textContent = summary.status_label;
    }
    const rv = document.getElementById("audit-rooms-val");
    const rs = document.getElementById("audit-rooms-sub");
    if (rv) rv.textContent = `${summary.verified_rooms} / ${summary.unverified_rooms}`;
    if (rs) rs.textContent = summary.unverified_rooms > 0 ? `${summary.unverified_rooms} draft/unverified (not surveyed)` : "All rooms verified";

    const nv = document.getElementById("audit-nodes-val");
    const ns = document.getElementById("audit-nodes-sub");
    if (nv) nv.textContent = `${summary.connected_nodes} / ${summary.disconnected_nodes}`;
    if (ns) ns.textContent = `${summary.full_graph_components} connected graph component(s)`;

    const mv = document.getElementById("audit-maps-val");
    const ms = document.getElementById("audit-maps-sub");
    if (mv) mv.textContent = `${summary.maps_uploaded} / ${summary.total_floors}`;
    if (ms) {
      ms.textContent = issues.missing_maps.length
        ? `Missing: ${issues.missing_maps.map((m) => `${m.block_name ? m.block_name + " · " : ""}${m.label} (#${m.id})`).join(", ")}`
        : "All floors have maps";
    }

    const qv = document.getElementById("audit-qr-val");
    const qs = document.getElementById("audit-qr-sub");
    if (qv) qv.textContent = `${summary.floors_with_qr} / ${summary.total_qr_floors}`;
    if (qs) qs.textContent = summary.total_landmarks > 0 ? `${summary.total_landmarks} total landmark(s)` : "No QR markers registered";

    if (accBanner) {
      accBanner.style.display = "flex";
      if (summary.step_free_route_available) {
        accBanner.className = "alert alert-info mb-3 text-sm";
        accBanner.innerHTML = `<div><strong>Accessibility Verified:</strong> Step-free route available (${summary.step_free_cross_edges} lift/ramp link(s), ${summary.staircase_edges} staircase link(s)).</div>`;
      } else {
        accBanner.className = "alert alert-warn mb-3 text-sm";
        accBanner.innerHTML = `<div><strong>Staircase-Only — No Step-Free Multi-Floor Route:</strong> ${summary.staircase_edges} staircase connection(s) · ${summary.step_free_cross_edges} lift/ramp connection(s) (${summary.step_free_components} disconnected step-free component(s)). Do not advertise wheelchair access until verified lifts/ramps are added.</div>`;
      }
    }

    if (issuesBox) {
      const msgs = [];
      if (issues.duplicate_room_names.length) msgs.push(`Duplicate room names: ${issues.duplicate_room_names.map((x) => `'${x.key}' (IDs ${x.ids.join(",")})`).join("; ")}`);
      if (issues.duplicate_room_codes.length) msgs.push(`Duplicate room numbers: ${issues.duplicate_room_codes.map((x) => `'${x.key}' (IDs ${x.ids.join(",")})`).join("; ")}`);
      if (issues.room_issues.length) msgs.push(...issues.room_issues);
      if (issues.duplicate_nodes.length) msgs.push(`Duplicate node labels: ${issues.duplicate_nodes.map((x) => `'${x.label}' (IDs ${x.ids.join(",")})`).join("; ")}`);
      if (issues.disconnected_nodes.length) msgs.push(`Disconnected nodes: ${issues.disconnected_nodes.map((x) => `#${x.id} ${x.label}`).join(", ")}`);
      if (issues.duplicate_edges.length) msgs.push(`Duplicate edges: ${issues.duplicate_edges.map((x) => `IDs ${x.ids.join(",")}`).join("; ")}`);
      if (issues.edge_issues.length) msgs.push(...issues.edge_issues);
      if (issues.missing_maps.length) msgs.push(`Missing floor map(s): ${issues.missing_maps.map((m) => `Floor #${m.id} (${m.block_name ? m.block_name + " · " : ""}${m.label})`).join(", ")}`);
      if (issues.missing_qr_floors.length) msgs.push(`Missing QR coverage on ${issues.missing_qr_floors.length} floor(s): ${issues.missing_qr_floors.map((m) => `#${m.id} L${m.floor_number}`).join(", ")}`);

      if (msgs.length) {
        issuesBox.style.display = "block";
        issuesBox.innerHTML = `<strong>Audit Findings (${msgs.length}):</strong><ul style="margin:4px 0 0;padding-left:16px;">${msgs.map((m) => `<li>${CP.escapeHtml(m)}</li>`).join("")}</ul>`;
      } else {
        issuesBox.style.display = "none";
      }
    }

    if (tbody) {
      tbody.innerHTML = (floors || []).map((f) => {
        const mapBadge = f.has_map
          ? `<span class="badge ${f.geometry_verified ? "badge-teal" : "badge-amber"}">${f.geometry_verified ? "Verified Map" : "Uploaded · Draft Schematic"}</span>`
          : `<span class="badge badge-danger">Missing Map</span>`;
        const qrBadge = f.qr_count > 0
          ? `<span class="badge ${f.unlinked_qr_count ? "badge-amber" : "badge-teal"}">${f.qr_count} QR${f.unlinked_qr_count ? ` (${f.unlinked_qr_count} unlinked)` : ""}</span>`
          : `<span class="badge badge-grey">0 QR</span>`;
        const ready = f.has_map && f.geometry_verified && f.room_count > 0 && f.qr_count > 0 && f.unlinked_qr_count === 0;
        return `
          <tr>
            <td class="mono">#${f.id} · <strong>${CP.escapeHtml(f.label)}</strong> (L${f.floor_number})</td>
            <td>${CP.escapeHtml(f.block_name || "Whole Building")}</td>
            <td>${mapBadge}</td>
            <td>${f.room_count}</td>
            <td>${f.node_count}</td>
            <td>${qrBadge}</td>
            <td><span class="badge ${ready ? "badge-teal" : "badge-amber"}">${ready ? "Complete" : "Pending Setup"}</span></td>
          </tr>`;
      }).join("") || `<tr><td colspan="7" class="text-muted">No floors found.</td></tr>`;
    }
  }

  function bindMapBuilder() {
    mbBindOverlayEvents();
    document.getElementById("btn-run-audit")?.addEventListener("click", loadQualityAudit);

    document.getElementById("mb-tool-select")?.addEventListener("click", () => mbSetTool("select"));
    document.getElementById("mb-tool-draw")?.addEventListener("click", () => mbSetTool("draw"));
    document.getElementById("mb-btn-del-selected")?.addEventListener("click", () => {
      if (!mbState.selectedId) return;
      mbState.items = mbState.items.filter((x) => x.temp_id !== mbState.selectedId);
      mbState.selectedId = null;
      renderMbCandidates(mbState.items);
    });
    document.getElementById("mb-ov-zoom-in")?.addEventListener("click", () => { mbState.zoom = Math.min(4, mbState.zoom * 1.25); mbRenderOverlay(); });
    document.getElementById("mb-ov-zoom-out")?.addEventListener("click", () => { mbState.zoom = Math.max(0.6, mbState.zoom / 1.25); mbRenderOverlay(); });
    document.getElementById("mb-ov-fit")?.addEventListener("click", () => { mbState.zoom = 1; mbState.panX = 0; mbState.panY = 0; mbRenderOverlay(); });
    document.getElementById("btn-mb-clear-all")?.addEventListener("click", () => {
      mbState.selectedId = null;
      renderMbCandidates([]);
      const statusEl = document.getElementById("mb-analyze-status");
      if (statusEl) statusEl.textContent = "Overlay cleared. No data was saved.";
    });

    const progBtn = document.getElementById("btn-mb-refresh-progress");
    if (progBtn) {
      progBtn.addEventListener("click", async () => {
        if (!state.buildingId) { CP.toast("Select a building first.", "warn"); return; }
        progBtn.disabled = true;
        const res = await CP.apiFetch(`/api/admin/map-builder/progress/${state.buildingId}`);
        progBtn.disabled = false;
        if (res.ok) renderMbProgress(res.data);
        else CP.toast((res.data && res.data.error) || "Unable to load setup progress.", "error");
      });
    }

    const analyzeForm = document.getElementById("form-mb-analyze");
    if (analyzeForm) {
      analyzeForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        const statusEl = document.getElementById("mb-analyze-status");
        const fileInput = document.getElementById("mb-plan-file");
        const file = fileInput && fileInput.files && fileInput.files[0];
        if (!file) { CP.toast("Select a floor plan image first.", "warn"); return; }

        if (mbState.imageUrl) { URL.revokeObjectURL(mbState.imageUrl); mbState.imageUrl = ""; }
        const fid = Number(document.getElementById("mb-floor-select")?.value || 0);
        const fl = (state.floors || []).find((f) => Number(f.id) === fid);
        let targetW = fl ? Number(fl.map_width || 1000) : 1000;
        let targetH = fl ? Number(fl.map_height || 620) : 620;

        if (file.type && file.type.startsWith("image/")) {
          const objUrl = URL.createObjectURL(file);
          mbState.imageUrl = objUrl;
          try {
            await new Promise((resolve, reject) => {
              const img = new Image();
              img.onload = () => {
                const nw = img.naturalWidth || 1000;
                const nh = img.naturalHeight || 620;
                const sc = Math.min(1, 1200 / Math.max(nw, nh));
                targetW = Math.max(400, Math.round(nw * sc));
                targetH = Math.max(300, Math.round(nh * sc));
                resolve();
              };
              img.onerror = reject;
              img.src = objUrl;
            });
          } catch (_) {}
        }
        mbState.mapWidth = targetW;
        mbState.mapHeight = targetH;
        mbState.zoom = 1;
        mbState.panX = 0;
        mbState.panY = 0;

        const fd = new FormData(e.target);
        fd.set("map_width", String(targetW));
        fd.set("map_height", String(targetH));
        if (statusEl) statusEl.textContent = "Extracting contour rectangles with OpenCV (not OCR)…";
        const res = await CP.apiFetch("/api/admin/map-builder/analyze", { method: "POST", body: fd });
        if (!res.ok) {
          if (statusEl) statusEl.textContent = (res.data && res.data.error) || "Analysis failed.";
          renderMbCandidates([]);
          return;
        }
        const cands = (res.data.candidates || []).map((c) => ({
          temp_id: c.temp_id,
          label: c.label || c.temp_id,
          code: c.suggested_code || "",
          name: c.ocr_detected ? (c.suggested_name || "") : "",
          room_type: c.suggested_type || "room",
          is_corridor: false,
          svg_x: Number(c.svg_x),
          svg_y: Number(c.svg_y),
          width: Number(c.width),
          height: Number(c.height),
          checked: false, // require explicit selection & labeling — never auto-select unlabeled contours!
        }));
        const cors = (res.data.corridors || []).map((c) => ({
          temp_id: c.temp_id,
          label: c.label || c.temp_id,
          code: "",
          name: "",
          room_type: "facility",
          is_corridor: true,
          svg_x: Number(c.svg_x),
          svg_y: Number(c.svg_y),
          width: Number(c.width),
          height: Number(c.height),
          checked: false,
        }));
        const ocrTxt = res.data.ocr_available
          ? "OCR available (still verify every label)"
          : "OpenCV contour geometry only — NOT OCR";
        if (statusEl) {
          statusEl.textContent =
            `Overlaid ${cands.length} unlabeled room boundary(ies) and ${cors.length} corridor band(s) ` +
            `(${res.data.image_size.width}×${res.data.image_size.height}px). ${ocrTxt}. Check only verified rooms after naming them.`;
        }
        renderMbCandidates(cands.concat(cors));
      });
    }

    // Visual Confirmation Step before saving!
    const approveBtn = document.getElementById("btn-mb-approve");
    if (approveBtn) {
      approveBtn.addEventListener("click", async () => {
        if (!state.buildingId) { CP.toast("Select a building first.", "warn"); return; }
        const floorId = Number(document.getElementById("mb-floor-select")?.value || 0);
        if (!floorId) { CP.toast("Select a target floor first.", "warn"); return; }
        const fl = (state.floors || []).find((f) => Number(f.id) === floorId);
        const bldg = (state.buildings || []).find((b) => Number(b.id) === Number(state.buildingId));

        const chosen = mbState.items.filter((x) => x.checked);
        if (!chosen.length) {
          CP.toast("Check the room boundaries you have labeled and want to verify.", "warn");
          return;
        }

        // Check existing rooms on same building + block + floor for duplicate name or room number
        const rRes = await CP.apiFetch(`/api/admin/rooms?building_id=${state.buildingId}`);
        const existingFloorRooms = (rRes.ok ? (rRes.data.rooms || []) : []).filter(
          (r) => Number(r.floor_id) === floorId && (fl ? (r.block_id || null) === (fl.block_id || null) : true)
        );
        const exNames = new Set(existingFloorRooms.map((r) => String(r.name || "").trim().toLowerCase()).filter(Boolean));
        const exCodes = new Set(existingFloorRooms.map((r) => String(r.code || "").trim().toLowerCase()).filter(Boolean));

        const errs = [];
        const batchNames = new Set();
        const batchCodes = new Set();
        const prepared = chosen.map((it) => {
          const code = String(it.code || "").trim();
          const name = String(it.name || "").trim() || code;
          if (!name) errs.push(`${it.label}: Enter an actual room number or room name.`);
          else if (MB_GENERIC_RE.test(name)) errs.push(`${it.label}: Replace generic label '${name}' with an actual room name.`);
          else if (exNames.has(name.toLowerCase()) || batchNames.has(name.toLowerCase())) errs.push(`Duplicate room name on this floor: '${name}'.`);
          if (code && (exCodes.has(code.toLowerCase()) || batchCodes.has(code.toLowerCase()))) errs.push(`Duplicate room number on this floor: '${code}'.`);
          if (name) batchNames.add(name.toLowerCase());
          if (code) batchCodes.add(code.toLowerCase());
          return {
            temp_id: it.temp_id,
            label: it.label,
            code,
            name,
            room_type: it.room_type,
            is_corridor: Boolean(it.is_corridor || it.room_type === "facility"),
            svg_x: Math.round(it.svg_x),
            svg_y: Math.round(it.svg_y),
            width: Math.round(it.width),
            height: Math.round(it.height),
            create_node: true,
          };
        });

        mbState.pendingSave = prepared;
        const targetEl = document.getElementById("mb-confirm-target");
        if (targetEl) {
          targetEl.textContent = `Target: ${bldg ? bldg.name : "Building"} · ${fl ? ((fl.block_name ? fl.block_name + " · " : "") + fl.label + " (L" + fl.floor_number + ")") : "Floor"} — ${prepared.length} room(s) selected.`;
        }
        const errBox = document.getElementById("mb-confirm-errors");
        const saveBtn = document.getElementById("mb-confirm-save");
        if (errBox) {
          if (errs.length) {
            errBox.style.display = "block";
            errBox.innerHTML = `<strong>Fix before saving:</strong><ul style="margin:4px 0 0;padding-left:16px;">${errs.map((m) => `<li>${CP.escapeHtml(m)}</li>`).join("")}</ul>`;
          } else {
            errBox.style.display = "none";
            errBox.innerHTML = "";
          }
        }
        if (saveBtn) saveBtn.disabled = errs.length > 0;

        const tbody = document.getElementById("mb-confirm-tbody");
        if (tbody) {
          tbody.innerHTML = prepared.map((p) => `
            <tr>
              <td class="mono">${CP.escapeHtml(p.code || "—")}</td>
              <td><strong>${CP.escapeHtml(p.name || "(missing)")}</strong></td>
              <td>${CP.escapeHtml(mbTypeLabel(p.room_type))}</td>
              <td class="mono text-xs">(${p.svg_x}, ${p.svg_y})</td>
              <td class="mono text-xs">${p.width} × ${p.height}</td>
            </tr>`).join("");
        }
        mbRenderOverlay("mb-confirm-svg", prepared, true);
        document.getElementById("mb-confirm-modal")?.classList.add("open");
      });
    }

    document.getElementById("mb-confirm-cancel")?.addEventListener("click", () => {
      document.getElementById("mb-confirm-modal")?.classList.remove("open");
    });

    document.getElementById("mb-confirm-save")?.addEventListener("click", async () => {
      const saveBtn = document.getElementById("mb-confirm-save");
      const floorId = Number(document.getElementById("mb-floor-select")?.value || 0);
      if (!state.buildingId || !floorId || !mbState.pendingSave.length) return;
      saveBtn.disabled = true;
      const res = await CP.apiFetch("/api/admin/map-builder/approve-candidates", {
        method: "POST",
        body: {
          building_id: state.buildingId,
          floor_id: floorId,
          verified: true,
          candidates: mbState.pendingSave,
        },
      });
      saveBtn.disabled = false;
      if (res.ok) {
        document.getElementById("mb-confirm-modal")?.classList.remove("open");
        CP.toast(`Saved ${res.data.created_rooms} verified room(s) and ${res.data.created_nodes} node(s).`);
        renderMbCandidates([]);
        const statusEl = document.getElementById("mb-analyze-status");
        if (statusEl) statusEl.textContent = "Verified rooms saved as draft. Open Visual Floor Editor to connect corridor paths before publishing.";
        loadOverview();
      } else {
        const errBox = document.getElementById("mb-confirm-errors");
        if (errBox) {
          errBox.style.display = "block";
          errBox.textContent = (res.data && res.data.error) || "Unable to save verified rooms.";
        }
        CP.toast((res.data && res.data.error) || "Failed to save verified rooms.", "error");
      }
    });

    const srcSel = document.getElementById("mb-tpl-source");
    if (srcSel) srcSel.addEventListener("change", renderMbTemplateTargets);
    const renumCb = document.getElementById("mb-tpl-renumber");
    if (renumCb) {
      renumCb.addEventListener("change", () => {
        const applyBtn = document.getElementById("btn-mb-tpl-apply");
        if (applyBtn) applyBtn.disabled = true;
      });
    }

    const previewBtn = document.getElementById("btn-mb-tpl-preview");
    if (previewBtn) {
      previewBtn.addEventListener("click", async () => {
        const srcFid = Number(document.getElementById("mb-tpl-source")?.value || 0);
        const targets = getSelectedMbTargetIds();
        const out = document.getElementById("mb-tpl-output");
        const applyBtn = document.getElementById("btn-mb-tpl-apply");
        if (!srcFid || !targets.length) { CP.toast("Select a source floor and at least one target floor.", "warn"); return; }
        const autoRenumber = Boolean(document.getElementById("mb-tpl-renumber")?.checked);
        if (out) out.textContent = "Building copy preview…";
        const res = await CP.apiFetch("/api/admin/map-builder/template-preview", {
          method: "POST",
          body: { source_floor_id: srcFid, target_floor_ids: targets, auto_renumber: autoRenumber },
        });
        if (!res.ok) {
          if (out) out.textContent = (res.data && res.data.error) || "Preview failed.";
          if (applyBtn) applyBtn.disabled = true;
          return;
        }
        const lines = (res.data.targets || []).map((t) => {
          const toAdd = (t.rooms_to_create || []).map((r) => CP.escapeHtml(r.name));
          const skipped = (t.rooms_skipped_existing || []).map(CP.escapeHtml);
          return `<div class="mt-1"><strong>${CP.escapeHtml(t.label)} (L${t.floor_number}):</strong> ` +
            `${toAdd.length} room(s) to create${toAdd.length ? ` (${toAdd.join(", ")})` : ""}` +
            `${skipped.length ? ` · ${skipped.length} existing skipped (${skipped.join(", ")})` : ""}` +
            ` · ${t.nodes_to_copy} node(s), ${t.intra_edges_to_copy} corridor edge(s).</div>`;
        });
        if (out) {
          out.innerHTML = lines.join("") + `<div class="mt-1">${CP.escapeHtml(res.data.note || "")}</div>`;
        }
        if (applyBtn) applyBtn.disabled = !(res.data.targets || []).length;
      });
    }

    const applyBtn = document.getElementById("btn-mb-tpl-apply");
    if (applyBtn) {
      applyBtn.addEventListener("click", async () => {
        const srcFid = Number(document.getElementById("mb-tpl-source")?.value || 0);
        const targets = getSelectedMbTargetIds();
        const out = document.getElementById("mb-tpl-output");
        if (!srcFid || !targets.length) { CP.toast("Preview at least one target floor first.", "warn"); return; }
        const autoRenumber = Boolean(document.getElementById("mb-tpl-renumber")?.checked);
        applyBtn.disabled = true;
        const res = await CP.apiFetch("/api/admin/map-builder/template-apply", {
          method: "POST",
          body: { source_floor_id: srcFid, target_floor_ids: targets, auto_renumber: autoRenumber },
        });
        if (res.ok) {
          const totalRooms = (res.data.summary || []).reduce((acc, s) => acc + (s.rooms_created || 0), 0);
          const totalNodes = (res.data.summary || []).reduce((acc, s) => acc + (s.nodes_created || 0), 0);
          const totalEdges = (res.data.summary || []).reduce((acc, s) => acc + (s.edges_created || 0), 0);
          CP.toast(`Template applied: ${totalRooms} room(s), ${totalNodes} node(s), ${totalEdges} edge(s) created.`);
          if (out) {
            out.innerHTML = (res.data.summary || []).map(
              (s) => `<div class="mt-1"><strong>${CP.escapeHtml(s.label)}:</strong> +${s.rooms_created} rooms, +${s.nodes_created} nodes, +${s.edges_created} corridor edges.</div>`
            ).join("");
          }
          loadOverview();
        } else {
          CP.toast((res.data && res.data.error) || "Template copy failed.", "error");
          if (out) out.textContent = (res.data && res.data.error) || "Template copy failed.";
        }
      });
    }
  }

  window.CPAdminRefresh = () => loadOverview();

  document.addEventListener("DOMContentLoaded", () => {
    initTabs();
    bindForms();
    bindMapBuilder();
    adminMap = CPMap(document.getElementById("adm-map-svg"), document.getElementById("adm-map-viewport"), {
      showGraphNodes: true,
      onMapClick: async ({ x, y }) => {
        document.getElementById("node-x").value = x;
        document.getElementById("node-y").value = y;
        const bx = document.getElementById("ble-x"); const by = document.getElementById("ble-y");
        const wx = document.getElementById("wifi-x"); const wy = document.getElementById("wifi-y");
        if (bx) bx.value = x; if (by) by.value = y;
        if (wx) wx.value = x; if (wy) wy.value = y;

        const mode = document.getElementById("adm-map-mode")?.value || "pick";
        if (mode !== "pick" && state.buildingId && state.previewFloorId) {
          const customLabel = (document.getElementById("adm-quick-label")?.value || "").trim();
          const label = customLabel || `${mode.charAt(0).toUpperCase() + mode.slice(1)} (${x}, ${y})`;
          const res = await CP.apiFetch(`/api/admin/buildings/${state.buildingId}/quick-place`, {
            method: "POST",
            body: { floor_id: state.previewFloorId, kind: mode, label, svg_x: x, svg_y: y, create_room: mode !== "corridor" },
          });
          if (res.ok) {
            CP.toast(`Placed ${mode}: ${label}`);
            if (document.getElementById("adm-quick-label")) document.getElementById("adm-quick-label").value = "";
            loadOverview();
          } else {
            CP.toast(res.data.error || "Could not place item.", "error");
          }
          return;
        }
        document.getElementById("adm-click-coords").textContent = `Picked coordinate: svg_x = ${x}, svg_y = ${y} (copied into Add Node & Positioning forms).`;
      },
    });
    document.getElementById("admin-building-filter").addEventListener("change", (e) => {
      state.buildingId = Number(e.target.value);
      state.initFloorsUserEdited = false;
      state.initFloorsPrefilledFor = null;
      resetMbPanels();
      loadOverview();
    });
    const qp = new URLSearchParams(window.location.search);
    const setupBid = qp.get("setup_building_id");
    const setupStep = qp.get("step");
    if (setupBid) {
      state.buildingId = Number(setupBid) || null;
    }
    loadReferenceData();
    loadOverview().then(() => {
      if (setupBid) {
        if (setupStep) {
          const tBtn = document.querySelector(`.tab-btn[data-tab="${setupStep}"]`);
          if (tBtn) tBtn.click();
        }
        CP.toast("Building selected in guided setup wizard — add floors & upload floor plans next!");
      }
    });
  });
})();
