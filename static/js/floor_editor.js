/* CognitivePath — Interactive Visual Floor Plan Editor (Admin Studio) */
(function () {
  const SVG_NS = "http://www.w3.org/2000/svg";

  const ROOM_CATEGORIES = [
    { value: "room", label: "Classroom" },
    { value: "lab", label: "Laboratory" },
    { value: "auditorium", label: "Seminar Hall / Auditorium" },
    { value: "office", label: "Faculty Cabin / Office" },
    { value: "facility", label: "Corridor / Facility Zone" },
    { value: "entrance", label: "Entrance" },
    { value: "exit", label: "Exit" },
    { value: "stairs", label: "Staircase" },
    { value: "lift", label: "Lift / Elevator" },
    { value: "library", label: "Library" },
    { value: "reception", label: "Reception" },
    { value: "department", label: "Department" },
    { value: "restroom", label: "Restroom" },
  ];

  const NODE_TYPES = [
    { value: "corridor", label: "Corridor" },
    { value: "junction", label: "Junction" },
    { value: "room", label: "Room Door" },
    { value: "entrance", label: "Entrance" },
    { value: "exit", label: "Exit" },
    { value: "stairs", label: "Staircase" },
    { value: "lift", label: "Lift / Elevator" },
    { value: "landmark", label: "Landmark" },
  ];

  const LANDMARK_TYPES = [
    { value: "qr", label: "QR Code Marker" },
    { value: "sign", label: "Visual Sign / Board" },
    { value: "entrance", label: "Entrance" },
    { value: "exit", label: "Exit" },
    { value: "stairs", label: "Staircase" },
    { value: "lift", label: "Lift / Elevator" },
    { value: "reception", label: "Reception" },
    { value: "lab", label: "Laboratory" },
    { value: "library", label: "Library" },
    { value: "department", label: "Department" },
    { value: "facility", label: "Facility" },
  ];

  const state = {
    buildingId: null,
    floors: [],
    allRooms: [],
    allNodes: [],
    allEdges: [],
    allLandmarks: [],
    activeFloorId: null,
    compareFloorId: null,
    drafts: {},
    tool: "select",
    selected: null, // { kind: 'room'|'node'|'edge'|'landmark', id: string }
    connectStartNodeId: null,
    tmpCounter: 1,
    zoom: 1,
    panX: 0,
    panY: 0,
    imgOpacity: 0.92,
    layers: { rooms: true, graph: true, landmarks: true },
    drag: null,
    initialized: false,
  };

  function svgEl(tag, attrs = {}, text = null) {
    const el = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== null && v !== undefined) el.setAttribute(k, String(v));
    }
    if (text !== null) el.textContent = text;
    return el;
  }

  function nextTmp(prefix) {
    return `tmp-${prefix}-${state.tmpCounter++}`;
  }

  function activeFloor() {
    return state.floors.find((f) => Number(f.id) === Number(state.activeFloorId)) || null;
  }

  function activeDraft() {
    return state.activeFloorId ? state.drafts[String(state.activeFloorId)] || null : null;
  }

  function clone(obj) {
    return JSON.parse(JSON.stringify(obj));
  }

  function isCorridorZone(rm) {
    const rt = String(rm.room_type || "").toLowerCase();
    const nm = String(rm.name || "").toLowerCase();
    const kw = String(rm.keywords || "").toLowerCase();
    return rt === "facility" && (nm.includes("corridor") || nm.includes("hallway") || kw.includes("corridor"));
  }

  function segmentIntersectsRectInterior(x1, y1, x2, y2, rx, ry, rw, rh, margin = 6) {
    if (rw <= margin * 2 || rh <= margin * 2) return false;
    const minX = rx + margin, maxX = rx + rw - margin;
    const minY = ry + margin, maxY = ry + rh - margin;
    const dx = x2 - x1, dy = y2 - y1;
    let t0 = 0, t1 = 1;
    const checks = [
      [-dx, x1 - minX],
      [dx, maxX - x1],
      [-dy, y1 - minY],
      [dy, maxY - y1],
    ];
    for (const [p, q] of checks) {
      if (Math.abs(p) < 1e-9) {
        if (q < 0) return false;
      } else {
        const r = q / p;
        if (p < 0) {
          if (r > t1) return false;
          if (r > t0) t0 = r;
        } else {
          if (r < t0) return false;
          if (r < t1) t1 = r;
        }
      }
    }
    return t0 < t1 - 1e-6;
  }

  function pointInRect(px, py, rx, ry, rw, rh, pad = 6) {
    return px >= rx - pad && px <= rx + rw + pad && py >= ry - pad && py <= ry + rh + pad;
  }

  function findWallCrossingRoom(nA, nB, rooms) {
    for (const rm of rooms) {
      if (isCorridorZone(rm)) continue;
      if (String(rm.node_id || "") === String(nA.id) || String(rm.node_id || "") === String(nB.id)) continue;
      const rx = Number(rm.svg_x), ry = Number(rm.svg_y), rw = Number(rm.width), rh = Number(rm.height);
      if (pointInRect(Number(nA.svg_x), Number(nA.svg_y), rx, ry, rw, rh)) continue;
      if (pointInRect(Number(nB.svg_x), Number(nB.svg_y), rx, ry, rw, rh)) continue;
      if (segmentIntersectsRectInterior(Number(nA.svg_x), Number(nA.svg_y), Number(nB.svg_x), Number(nB.svg_y), rx, ry, rw, rh, 6)) {
        return rm;
      }
    }
    return null;
  }

  function makeDraftFromLoaded(floor) {
    const fid = Number(floor.id);
    const rooms = clone(state.allRooms.filter((r) => Number(r.floor_id) === fid)).map((r) => ({ ...r, id: String(r.id), node_id: r.node_id ? String(r.node_id) : "" }));
    const nodes = clone(state.allNodes.filter((n) => Number(n.floor_id) === fid)).map((n) => ({ ...n, id: String(n.id) }));
    const floorNodeIds = new Set(nodes.map((n) => n.id));
    const edges = clone(
      state.allEdges.filter((e) => floorNodeIds.has(String(e.from_node_id)) || floorNodeIds.has(String(e.to_node_id)))
    ).map((e) => ({ ...e, id: String(e.id), from_node_id: String(e.from_node_id), to_node_id: String(e.to_node_id) }));
    const landmarks = clone(state.allLandmarks.filter((l) => Number(l.floor_id) === fid)).map((l) => ({ ...l, id: String(l.id), node_id: l.node_id ? String(l.node_id) : "" }));
    return {
      rooms,
      nodes,
      edges,
      landmarks,
      map_width: Number(floor.map_width || 1000),
      map_height: Number(floor.map_height || 620),
      scale_meters_per_unit: Number(floor.scale_meters_per_unit || 0.08),
      floorDirty: false,
      upserts: { rooms: new Set(), nodes: new Set(), edges: new Set(), landmarks: new Set() },
      deletes: { rooms: new Set(), nodes: new Set(), edges: new Set(), landmarks: new Set() },
      validation: null,
    };
  }

  function countChanges(d) {
    if (!d) return 0;
    return (
      d.upserts.rooms.size + d.upserts.nodes.size + d.upserts.edges.size + d.upserts.landmarks.size +
      d.deletes.rooms.size + d.deletes.nodes.size + d.deletes.edges.size + d.deletes.landmarks.size +
      (d.floorDirty ? 1 : 0)
    );
  }

  function updateDirtyUI() {
    const d = activeDraft();
    const cnt = countChanges(d);
    const badge = document.getElementById("vfe-dirty-badge");
    const saveBtn = document.getElementById("vfe-btn-save");
    const discBtn = document.getElementById("vfe-btn-discard");
    if (badge) {
      badge.className = `badge ${cnt > 0 ? "badge-amber" : "badge-grey"}`;
      badge.textContent = cnt > 0 ? `${cnt} unsaved change${cnt === 1 ? "" : "s"}` : "No unsaved changes";
    }
    if (saveBtn) saveBtn.disabled = cnt === 0;
    if (discBtn) discBtn.disabled = cnt === 0;
    renderFloorTabs();
  }

  function renderFloorTabs() {
    const tabsEl = document.getElementById("vfe-floor-tabs");
    const cmpSel = document.getElementById("vfe-compare-select");
    if (!tabsEl) return;
    if (!state.floors.length) {
      tabsEl.innerHTML = `<span class="text-xs text-muted">No floors configured for this building.</span>`;
      return;
    }
    tabsEl.innerHTML = state.floors.map((f) => {
      const d = state.drafts[String(f.id)];
      const dirty = countChanges(d) > 0;
      const prefix = f.block_code ? `${f.block_code} · ` : "";
      const active = Number(f.id) === Number(state.activeFloorId) ? "active" : "";
      return `<button type="button" class="floor-tab ${active}" data-vfe-floor="${f.id}">${CP.escapeHtml(prefix + f.label)} (L${f.floor_number})${dirty ? `<span class="vfe-dirty-dot" title="Unsaved changes"></span>` : ""}</button>`;
    }).join("");
    tabsEl.querySelectorAll("[data-vfe-floor]").forEach((btn) => {
      btn.addEventListener("click", () => selectFloor(Number(btn.dataset.vfeFloor)));
    });
    if (cmpSel) {
      const prev = state.compareFloorId ? String(state.compareFloorId) : "";
      cmpSel.innerHTML = `<option value="">Off</option>` + state.floors
        .filter((f) => Number(f.id) !== Number(state.activeFloorId))
        .map((f) => {
          const prefix = f.block_name ? `${f.block_name} · ` : "";
          return `<option value="${f.id}">${CP.escapeHtml(prefix + f.label)} (L${f.floor_number})</option>`;
        }).join("");
      cmpSel.value = prev && prev !== String(state.activeFloorId) ? prev : "";
    }
  }

  function setStatus(msg) {
    const el = document.getElementById("vfe-status-line");
    if (el) el.textContent = msg;
  }

  function setTool(tool) {
    state.tool = tool;
    state.connectStartNodeId = null;
    document.querySelectorAll("[data-vfe-tool]").forEach((b) => {
      b.classList.toggle("active", b.dataset.vfeTool === tool);
    });
    const vp = document.getElementById("vfe-viewport");
    if (vp) {
      vp.className = `map-viewport vfe-viewport tool-${tool}`;
    }
    const hints = {
      select: "Click any room, node, edge, or landmark to edit. Drag rooms to move or corner square to resize.",
      pan: "Drag anywhere on the canvas to pan. Scroll wheel to zoom.",
      "draw-room": "Click and drag on the floor plan image to draw a room boundary.",
      "add-node": "Click a corridor, entrance, stairs, or lift point to place a navigation node.",
      connect: "Click the first node, then click a second node to connect (corridor edges through room walls are blocked).",
      "add-landmark": "Click the exact location of a QR code or visual signboard to place a landmark.",
    };
    setStatus(hints[tool] || "");
    renderActiveCanvas();
  }

  function roomPalette(rtype) {
    switch (rtype) {
      case "lift": return { fill: "rgba(167,43,174,0.34)", stroke: "#E28BE8", text: "#FFFFFF" };
      case "stairs": return { fill: "rgba(101,68,119,0.42)", stroke: "#C5B4D4", text: "#FFFFFF" };
      case "lab": return { fill: "rgba(70,130,220,0.28)", stroke: "#7CB2FF", text: "#FFFFFF" };
      case "auditorium": return { fill: "rgba(213,43,117,0.30)", stroke: "#FF75B0", text: "#FFFFFF" };
      case "office": return { fill: "rgba(140,95,215,0.28)", stroke: "#C2A1FF", text: "#FFFFFF" };
      case "facility": return { fill: "rgba(232,220,239,0.12)", stroke: "rgba(232,220,239,0.45)", text: "#E8DCEF" };
      case "entrance":
      case "exit": return { fill: "rgba(213,43,117,0.45)", stroke: "#FFFFFF", text: "#FFFFFF" };
      default: return { fill: "rgba(36,19,47,0.58)", stroke: "#B27ED1", text: "#FFFFFF" };
    }
  }

  function getSvgPoint(svg, clientX, clientY) {
    const pt = svg.createSVGPoint();
    pt.x = clientX;
    pt.y = clientY;
    const ctm = svg.getScreenCTM();
    if (!ctm) return { x: 0, y: 0 };
    const p = pt.matrixTransform(ctm.inverse());
    return {
      x: (p.x - state.panX) / state.zoom,
      y: (p.y - state.panY) / state.zoom,
    };
  }

  function fitToScreen() {
    state.zoom = 1;
    state.panX = 0;
    state.panY = 0;
    applyTransform();
  }

  function setZoom(next, anchorX = null, anchorY = null) {
    const d = activeDraft();
    const w = d ? d.map_width : 1000;
    const h = d ? d.map_height : 620;
    const clamped = Math.max(0.45, Math.min(5, next));
    const ax = anchorX !== null ? anchorX : w / 2;
    const ay = anchorY !== null ? anchorY : h / 2;
    const ratio = clamped / state.zoom;
    state.panX = ax - (ax - state.panX) * ratio;
    state.panY = ay - (ay - state.panY) * ratio;
    state.zoom = clamped;
    applyTransform();
  }

  function applyTransform() {
    const layer = document.querySelector("#vfe-svg #vfe-layer");
    if (layer) {
      layer.setAttribute("transform", `translate(${state.panX}, ${state.panY}) scale(${state.zoom})`);
    }
    const zLbl = document.getElementById("vfe-zoom-label");
    if (zLbl) zLbl.textContent = `${Math.round(state.zoom * 100)}%`;
  }

  function computeDisconnectedSet(d) {
    const deg = {};
    d.nodes.forEach((n) => { deg[n.id] = 0; });
    d.edges.forEach((e) => {
      if (deg[e.from_node_id] !== undefined) deg[e.from_node_id]++;
      if (deg[e.to_node_id] !== undefined) deg[e.to_node_id]++;
    });
    return new Set(Object.entries(deg).filter(([, v]) => v === 0).map(([k]) => k));
  }

  function renderCanvasContents(svg, floor, d, opts = {}) {
    const readOnly = Boolean(opts.readOnly);
    while (svg.firstChild) svg.removeChild(svg.firstChild);
    if (!floor || !d) {
      svg.setAttribute("viewBox", "0 0 1000 620");
      svg.appendChild(svgEl("rect", { x: 0, y: 0, width: 1000, height: 620, fill: "#140D1E" }));
      svg.appendChild(svgEl("text", { x: 500, y: 310, "text-anchor": "middle", "font-size": 16, fill: "#B9A3C7" }, "Select a building and floor to open the editor."));
      return;
    }

    const w = d.map_width;
    const h = d.map_height;
    svg.setAttribute("viewBox", `0 0 ${w} ${h}`);

    const defs = svgEl("defs");
    const grid = svgEl("pattern", { id: readOnly ? "vfe-grid-cmp" : "vfe-grid", width: 40, height: 40, patternUnits: "userSpaceOnUse" });
    grid.appendChild(svgEl("path", { d: "M 40 0 L 0 0 0 40", fill: "none", stroke: "rgba(232,220,239,0.06)", "stroke-width": 1 }));
    defs.appendChild(grid);
    svg.appendChild(defs);

    const layer = svgEl("g", { id: readOnly ? "vfe-cmp-layer" : "vfe-layer" });
    layer.appendChild(svgEl("rect", { x: 0, y: 0, width: w, height: h, fill: "#140D1E" }));
    layer.appendChild(svgEl("rect", { x: 0, y: 0, width: w, height: h, fill: `url(#${readOnly ? "vfe-grid-cmp" : "vfe-grid"})` }));

    if (floor.map_image_path) {
      layer.appendChild(svgEl("image", {
        href: floor.map_image_path,
        x: 0, y: 0, width: w, height: h,
        preserveAspectRatio: "xMidYMid meet",
        opacity: readOnly ? 0.88 : state.imgOpacity,
      }));
    } else {
      layer.appendChild(svgEl("rect", { x: 20, y: 20, width: w - 40, height: h - 40, rx: 12, fill: "#1B1226", stroke: "rgba(232,220,239,0.22)", "stroke-width": 2, "stroke-dasharray": "8 6" }));
      layer.appendChild(svgEl("text", { x: w / 2, y: h / 2, "text-anchor": "middle", "font-size": 15, fill: "#B9A3C7" }, "No floor plan image uploaded yet — click 'Upload Floor Image' to load PNG/JPG/WebP/SVG."));
    }

    const nodeById = {};
    d.nodes.forEach((n) => { nodeById[n.id] = n; });
    const disconnected = computeDisconnectedSet(d);
    const badEdgeIds = new Set(
      ((d.validation && d.validation.wall_crossing_edges) || []).map((wce) => String(wce.edge_id || ""))
    );

    // 1. Rooms
    if (state.layers.rooms) {
      d.rooms.forEach((rm) => {
        const pal = roomPalette(rm.room_type);
        const isSel = !readOnly && state.selected && state.selected.kind === "room" && state.selected.id === rm.id;
        const g = svgEl("g", { class: "vfe-room-g", "data-id": rm.id, style: readOnly ? "" : "cursor:pointer;" });
        g.appendChild(svgEl("rect", {
          x: rm.svg_x, y: rm.svg_y, width: rm.width, height: rm.height, rx: 6,
          fill: pal.fill,
          stroke: isSel ? "#FFFFFF" : pal.stroke,
          "stroke-width": isSel ? 3 : 1.7,
          "stroke-dasharray": isCorridorZone(rm) ? "5 4" : null,
        }));
        const cx = Number(rm.svg_x) + Number(rm.width) / 2;
        const cy = Number(rm.svg_y) + Number(rm.height) / 2;
        g.appendChild(svgEl("text", {
          x: cx, y: cy + (rm.code ? -3 : 4),
          "text-anchor": "middle", "font-size": 11.5, "font-weight": 700, fill: pal.text, "pointer-events": "none",
        }, rm.name.length > 22 ? rm.name.slice(0, 20) + "…" : rm.name));
        if (rm.code) {
          g.appendChild(svgEl("text", {
            x: cx, y: cy + 12,
            "text-anchor": "middle", "font-size": 9.5, fill: pal.text, opacity: 0.78, "pointer-events": "none",
          }, rm.code));
        }
        if (isSel && state.tool === "select") {
          const hx = Number(rm.svg_x) + Number(rm.width);
          const hy = Number(rm.svg_y) + Number(rm.height);
          g.appendChild(svgEl("rect", {
            x: hx - 6, y: hy - 6, width: 12, height: 12, rx: 2,
            fill: "#D52B75", stroke: "#FFFFFF", "stroke-width": 1.6,
            class: "vfe-resize-handle", "data-resize-room": rm.id, style: "cursor:nwse-resize;",
          }));
        }
        layer.appendChild(g);
      });
    }

    // 2. Edges & Nodes
    if (state.layers.graph) {
      d.edges.forEach((e) => {
        const u = nodeById[e.from_node_id];
        const v = nodeById[e.to_node_id];
        if (!u || !v) return; // cross-floor edges render as badge on floor node below
        const isSel = !readOnly && state.selected && state.selected.kind === "edge" && state.selected.id === e.id;
        const isBad = badEdgeIds.has(e.id) || (e.edge_type !== "stairs" && e.edge_type !== "lift" && findWallCrossingRoom(u, v, d.rooms));
        layer.appendChild(svgEl("line", {
          x1: u.svg_x, y1: u.svg_y, x2: v.svg_x, y2: v.svg_y,
          stroke: isBad ? "#FF4D6D" : isSel ? "#FFFFFF" : e.is_blocked ? "#FF6B8A" : "#3DD6C6",
          "stroke-width": isSel || isBad ? 4.5 : 2.8,
          "stroke-dasharray": e.is_blocked ? "6 5" : isBad ? "4 3" : null,
          opacity: 0.92,
          "data-edge-id": e.id,
          style: readOnly ? "" : "cursor:pointer;",
        }));
      });

      const crossFloorNodeIds = new Set();
      d.edges.forEach((e) => {
        if (!nodeById[e.from_node_id] && nodeById[e.to_node_id]) crossFloorNodeIds.add(e.to_node_id);
        if (nodeById[e.from_node_id] && !nodeById[e.to_node_id]) crossFloorNodeIds.add(e.from_node_id);
      });

      d.nodes.forEach((n) => {
        const isSel = !readOnly && state.selected && state.selected.kind === "node" && state.selected.id === n.id;
        const isConnStart = !readOnly && state.connectStartNodeId === n.id;
        const isDisc = disconnected.has(n.id);
        const col = n.node_type === "lift" ? "#E28BE8" : n.node_type === "stairs" ? "#B9A3C7" : n.node_type === "entrance" || n.node_type === "exit" ? "#FF75B0" : "#3DD6C6";
        const g = svgEl("g", { class: "vfe-node-g", "data-node-id": n.id, style: readOnly ? "" : "cursor:pointer;" });
        if (isDisc) {
          g.appendChild(svgEl("circle", {
            cx: n.svg_x, cy: n.svg_y, r: 13, fill: "none",
            stroke: "#F59E0B", "stroke-width": 2, "stroke-dasharray": "4 3",
          }));
        }
        if (isConnStart || isSel) {
          g.appendChild(svgEl("circle", { cx: n.svg_x, cy: n.svg_y, r: 11, fill: "rgba(255,255,255,0.2)", stroke: "#FFFFFF", "stroke-width": 2 }));
        }
        g.appendChild(svgEl("circle", { cx: n.svg_x, cy: n.svg_y, r: 6.8, fill: col, stroke: "#140D1E", "stroke-width": 1.8 }));
        if (crossFloorNodeIds.has(n.id)) {
          g.appendChild(svgEl("text", { x: Number(n.svg_x) + 10, y: Number(n.svg_y) - 6, "font-size": 9, "font-weight": 800, fill: "#E28BE8", "pointer-events": "none" }, "↕"));
        }
        g.appendChild(svgEl("text", {
          x: n.svg_x, y: Number(n.svg_y) - 10, "text-anchor": "middle",
          "font-size": 9, "font-weight": 700, fill: isDisc ? "#FCD34D" : "#E8DCEF", "pointer-events": "none",
        }, n.label.length > 20 ? n.label.slice(0, 18) + "…" : n.label));
        layer.appendChild(g);
      });
    }

    // 3. Landmarks
    if (state.layers.landmarks) {
      d.landmarks.forEach((lm) => {
        const isSel = !readOnly && state.selected && state.selected.kind === "landmark" && state.selected.id === lm.id;
        const g = svgEl("g", { class: "vfe-lm-g", "data-lm-id": lm.id, style: readOnly ? "" : "cursor:pointer;" });
        g.appendChild(svgEl("circle", {
          cx: lm.svg_x, cy: lm.svg_y, r: isSel ? 12 : 9.5,
          fill: "#3A1D4D", stroke: isSel ? "#FFFFFF" : "#D52B75", "stroke-width": isSel ? 2.8 : 2,
        }));
        g.appendChild(svgEl("text", {
          x: lm.svg_x, y: Number(lm.svg_y) + 3.2, "text-anchor": "middle",
          "font-size": 8, "font-weight": 800, fill: "#FFFFFF", "pointer-events": "none",
        }, lm.qr_code_value ? "QR" : "L"));
        layer.appendChild(g);
      });
    }

    // Active drag rectangle preview for Draw Room tool
    if (!readOnly && state.drag && state.drag.mode === "draw-room") {
      const r = state.drag.previewRect;
      if (r) {
        layer.appendChild(svgEl("rect", {
          x: r.x, y: r.y, width: r.w, height: r.h, rx: 4,
          fill: "rgba(213,43,117,0.22)", stroke: "#FF4D9A", "stroke-width": 2.2, "stroke-dasharray": "6 4",
        }));
      }
    }

    svg.appendChild(layer);
    if (!readOnly) applyTransform();
  }

  function renderActiveCanvas() {
    const svg = document.getElementById("vfe-svg");
    const floor = activeFloor();
    const d = activeDraft();
    if (!svg) return;
    renderCanvasContents(svg, floor, d, { readOnly: false });
    const lbl = document.getElementById("vfe-active-label");
    if (lbl) {
      lbl.textContent = floor
        ? `${floor.block_name ? floor.block_name + " · " : ""}${floor.label} (L${floor.floor_number})${floor.map_image_path ? "" : " — no image yet"}`
        : "Active Floor";
    }
    const scaleIn = document.getElementById("vfe-scale-input");
    const dimsIn = document.getElementById("vfe-dims-readonly");
    if (scaleIn && d) scaleIn.value = String(d.scale_meters_per_unit);
    if (dimsIn && d) dimsIn.value = `${Math.round(d.map_width)} × ${Math.round(d.map_height)}`;
    renderCrossFloorPanel();
  }

  function renderCompareCanvas() {
    const wrap = document.getElementById("vfe-compare-wrap");
    const canvases = document.getElementById("vfe-canvases");
    const svg = document.getElementById("vfe-compare-svg");
    const lbl = document.getElementById("vfe-compare-label");
    if (!wrap || !canvases || !svg) return;
    if (!state.compareFloorId) {
      wrap.style.display = "none";
      canvases.classList.remove("is-comparing");
      return;
    }
    const cmpFloor = state.floors.find((f) => Number(f.id) === Number(state.compareFloorId));
    const cmpDraft = state.drafts[String(state.compareFloorId)];
    if (!cmpFloor || !cmpDraft) return;
    wrap.style.display = "block";
    canvases.classList.add("is-comparing");
    if (lbl) lbl.textContent = `Reference: ${cmpFloor.block_name ? cmpFloor.block_name + " · " : ""}${cmpFloor.label} (L${cmpFloor.floor_number})`;
    renderCanvasContents(svg, cmpFloor, cmpDraft, { readOnly: true });
  }

  function renderCrossFloorPanel() {
    const fromSel = document.getElementById("vfe-cf-from");
    const toSel = document.getElementById("vfe-cf-to");
    const d = activeDraft();
    if (!fromSel || !toSel || !d) return;
    const verticalFirst = [...d.nodes].sort((a, b) => {
      const av = (a.node_type === "stairs" || a.node_type === "lift") ? 0 : 1;
      const bv = (b.node_type === "stairs" || b.node_type === "lift") ? 0 : 1;
      return av - bv;
    });
    fromSel.innerHTML = verticalFirst.map(
      (n) => `<option value="${CP.escapeHtml(n.id)}">${CP.escapeHtml(n.label)} (${n.node_type})</option>`
    ).join("") || `<option value="">No nodes on floor</option>`;

    const otherNodes = state.allNodes.filter(
      (n) => Number(n.floor_id) !== Number(state.activeFloorId) && (n.node_type === "stairs" || n.node_type === "lift")
    );
    const flById = {};
    state.floors.forEach((f) => { flById[f.id] = f; });
    toSel.innerHTML = otherNodes.map((n) => {
      const fl = flById[n.floor_id];
      const ftxt = fl ? `L${fl.floor_number} ${fl.label}` : `Floor #${n.floor_id}`;
      return `<option value="${n.id}">${CP.escapeHtml(ftxt)} · ${CP.escapeHtml(n.label)} (${n.node_type})</option>`;
    }).join("") || `<option value="">No stairs/lift nodes on other floors</option>`;
  }

  function nodeOptionsHtml(d, selectedVal) {
    return `<option value="">— Unlinked —</option>` + d.nodes.map(
      (n) => `<option value="${CP.escapeHtml(n.id)}" ${String(selectedVal || "") === n.id ? "selected" : ""}>${CP.escapeHtml(n.label)} (${n.node_type})</option>`
    ).join("");
  }

  function renderInspector() {
    const body = document.getElementById("vfe-inspector-body");
    const d = activeDraft();
    const floor = activeFloor();
    if (!body) return;
    if (!d || !floor || !state.selected) {
      body.innerHTML = `<h3 class="card-title text-sm mb-1">Inspector</h3>` +
        `<p class="text-xs text-muted">Click any room, node, edge, or landmark to edit its properties — or choose <strong>Draw Room</strong>, <strong>Add Node</strong>, <strong>Connect Nodes</strong>, or <strong>Add Landmark</strong>.</p>` +
        (d ? `<div class="text-xs text-muted mt-2">Rooms: <strong>${d.rooms.length}</strong> · Nodes: <strong>${d.nodes.length}</strong> · Edges: <strong>${d.edges.length}</strong> · Landmarks: <strong>${d.landmarks.length}</strong></div>` : "");
      return;
    }

    const { kind, id } = state.selected;
    if (kind === "room") {
      const rm = d.rooms.find((r) => r.id === id);
      if (!rm) { state.selected = null; renderInspector(); return; }
      const catOpts = ROOM_CATEGORIES.map((c) => `<option value="${c.value}" ${rm.room_type === c.value ? "selected" : ""}>${c.label}</option>`).join("");
      body.innerHTML = `
        <h3 class="card-title text-sm mb-2">Edit Room Boundary</h3>
        <div class="form-group mb-2"><label class="form-label text-xs">Room Name</label><input id="vfe-i-name" class="form-control vfe-compact-select" style="width:100%;" value="${CP.escapeHtml(rm.name)}" /></div>
        <div class="form-row mb-2">
          <div class="form-group mb-0"><label class="form-label text-xs">Room Number / Code</label><input id="vfe-i-code" class="form-control vfe-compact-select" style="width:100%;" value="${CP.escapeHtml(rm.code || "")}" placeholder="e.g. 8102" /></div>
          <div class="form-group mb-0"><label class="form-label text-xs">Floor</label><input class="form-control vfe-compact-select" style="width:100%;" readonly value="${CP.escapeHtml(floor.label)} (L${floor.floor_number})" /></div>
        </div>
        <div class="form-group mb-2"><label class="form-label text-xs">Category</label><select id="vfe-i-type" class="form-control vfe-compact-select" style="width:100%;">${catOpts}</select></div>
        <div class="form-row mb-2">
          <div><label class="form-label text-xs">X</label><input id="vfe-i-x" type="number" class="form-control vfe-compact-select mono" style="width:100%;" value="${Math.round(rm.svg_x)}" /></div>
          <div><label class="form-label text-xs">Y</label><input id="vfe-i-y" type="number" class="form-control vfe-compact-select mono" style="width:100%;" value="${Math.round(rm.svg_y)}" /></div>
        </div>
        <div class="form-row mb-2">
          <div><label class="form-label text-xs">Width</label><input id="vfe-i-w" type="number" min="16" class="form-control vfe-compact-select mono" style="width:100%;" value="${Math.round(rm.width)}" /></div>
          <div><label class="form-label text-xs">Height</label><input id="vfe-i-h" type="number" min="16" class="form-control vfe-compact-select mono" style="width:100%;" value="${Math.round(rm.height)}" /></div>
        </div>
        <div class="form-group mb-2"><label class="form-label text-xs">Linked Navigation Node</label><select id="vfe-i-node" class="form-control vfe-compact-select" style="width:100%;">${nodeOptionsHtml(d, rm.node_id)}</select></div>
        <label class="checkbox-row mb-2 text-xs"><input type="checkbox" id="vfe-i-acc" ${rm.is_accessible ? "checked" : ""} /><span>Wheelchair / step-free accessible</span></label>
        <div class="flex flex-wrap gap-2">
          <button id="vfe-i-auto-door" class="btn btn-outline btn-sm" type="button">Link Door Node</button>
          <button id="vfe-i-delete" class="btn btn-ghost btn-sm" style="color:var(--danger);" type="button">Delete</button>
        </div>`;

      const commitRoom = () => {
        rm.name = document.getElementById("vfe-i-name").value;
        rm.code = document.getElementById("vfe-i-code").value;
        rm.room_type = document.getElementById("vfe-i-type").value;
        rm.svg_x = Math.max(0, Number(document.getElementById("vfe-i-x").value) || 0);
        rm.svg_y = Math.max(0, Number(document.getElementById("vfe-i-y").value) || 0);
        rm.width = Math.max(16, Number(document.getElementById("vfe-i-w").value) || 40);
        rm.height = Math.max(16, Number(document.getElementById("vfe-i-h").value) || 40);
        rm.node_id = document.getElementById("vfe-i-node").value;
        rm.is_accessible = document.getElementById("vfe-i-acc").checked ? 1 : 0;
        if (rm.room_type === "facility" && !String(rm.keywords || "").includes("corridor")) {
          rm.keywords = `${rm.name} ${rm.code} corridor`.trim().toLowerCase();
        }
        d.upserts.rooms.add(rm.id);
        updateDirtyUI();
        renderActiveCanvas();
      };
      ["vfe-i-name", "vfe-i-code", "vfe-i-type", "vfe-i-x", "vfe-i-y", "vfe-i-w", "vfe-i-h", "vfe-i-node", "vfe-i-acc"].forEach((fid) => {
        const el = document.getElementById(fid);
        el.addEventListener(el.tagName === "SELECT" || el.type === "checkbox" ? "change" : "input", commitRoom);
      });
      document.getElementById("vfe-i-auto-door").addEventListener("click", () => {
        let targetNode = rm.node_id ? d.nodes.find((n) => n.id === rm.node_id) : null;
        if (!targetNode) {
          const nid = nextTmp("node");
          const ntype = rm.room_type === "stairs" ? "stairs" : rm.room_type === "lift" ? "lift" : (rm.room_type === "entrance" || rm.room_type === "exit") ? rm.room_type : "room";
          targetNode = {
            id: nid, floor_id: floor.id, label: rm.name.trim() || "Room Node", node_type: ntype,
            svg_x: Math.round(rm.svg_x + rm.width / 2), svg_y: Math.round(rm.svg_y + rm.height / 2),
            accessible: ntype === "stairs" ? 0 : 1,
          };
          d.nodes.push(targetNode);
          d.upserts.nodes.add(nid);
          rm.node_id = nid;
          d.upserts.rooms.add(rm.id);
        }
        // Try connecting to nearest corridor/junction node if path does not cross unrelated room
        const corridors = d.nodes
          .filter((n) => n.id !== targetNode.id && (n.node_type === "corridor" || n.node_type === "junction"))
          .sort((a, b) => Math.hypot(a.svg_x - targetNode.svg_x, a.svg_y - targetNode.svg_y) - Math.hypot(b.svg_x - targetNode.svg_x, b.svg_y - targetNode.svg_y));
        const nearest = corridors.find((c) => !findWallCrossingRoom(targetNode, c, d.rooms));
        if (nearest) {
          const already = d.edges.some((e) => (e.from_node_id === targetNode.id && e.to_node_id === nearest.id) || (e.from_node_id === nearest.id && e.to_node_id === targetNode.id));
          if (!already) {
            const dist = Math.max(0.5, Number((Math.hypot(nearest.svg_x - targetNode.svg_x, nearest.svg_y - targetNode.svg_y) * d.scale_meters_per_unit).toFixed(2)));
            const eid = nextTmp("edge");
            d.edges.push({ id: eid, from_node_id: targetNode.id, to_node_id: nearest.id, distance_m: dist, edge_type: "corridor", is_accessible: 1, is_blocked: 0, bidirectional: 1 });
            d.upserts.edges.add(eid);
            CP.toast(`Linked '${rm.name}' to corridor node '${nearest.label}'.`);
          }
        } else {
          CP.toast(`Created node for '${rm.name}'. Use Connect Nodes to join it to a corridor without crossing walls.`, "info");
        }
        updateDirtyUI();
        renderActiveCanvas();
        renderInspector();
      });
      document.getElementById("vfe-i-delete").addEventListener("click", () => deleteSelected());
      return;
    }

    if (kind === "node") {
      const n = d.nodes.find((x) => x.id === id);
      if (!n) { state.selected = null; renderInspector(); return; }
      const typeOpts = NODE_TYPES.map((t) => `<option value="${t.value}" ${n.node_type === t.value ? "selected" : ""}>${t.label}</option>`).join("");
      body.innerHTML = `
        <h3 class="card-title text-sm mb-2">Edit Navigation Node</h3>
        <div class="form-group mb-2"><label class="form-label text-xs">Label</label><input id="vfe-i-nlabel" class="form-control vfe-compact-select" style="width:100%;" value="${CP.escapeHtml(n.label)}" /></div>
        <div class="form-group mb-2"><label class="form-label text-xs">Node Type</label><select id="vfe-i-ntype" class="form-control vfe-compact-select" style="width:100%;">${typeOpts}</select></div>
        <div class="form-row mb-2">
          <div><label class="form-label text-xs">X</label><input id="vfe-i-nx" type="number" class="form-control vfe-compact-select mono" style="width:100%;" value="${Math.round(n.svg_x)}" /></div>
          <div><label class="form-label text-xs">Y</label><input id="vfe-i-ny" type="number" class="form-control vfe-compact-select mono" style="width:100%;" value="${Math.round(n.svg_y)}" /></div>
        </div>
        <label class="checkbox-row mb-2 text-xs"><input type="checkbox" id="vfe-i-nacc" ${n.accessible ? "checked" : ""} /><span>Accessible node</span></label>
        <div class="flex gap-2">
          <button id="vfe-i-nconn" class="btn btn-outline btn-sm" type="button">Connect…</button>
          <button id="vfe-i-delete" class="btn btn-ghost btn-sm" style="color:var(--danger);" type="button">Delete</button>
        </div>`;
      const commitNode = () => {
        n.label = document.getElementById("vfe-i-nlabel").value;
        n.node_type = document.getElementById("vfe-i-ntype").value;
        n.svg_x = Math.max(0, Number(document.getElementById("vfe-i-nx").value) || 0);
        n.svg_y = Math.max(0, Number(document.getElementById("vfe-i-ny").value) || 0);
        n.accessible = document.getElementById("vfe-i-nacc").checked ? 1 : 0;
        d.upserts.nodes.add(n.id);
        updateDirtyUI();
        renderActiveCanvas();
      };
      ["vfe-i-nlabel", "vfe-i-ntype", "vfe-i-nx", "vfe-i-ny", "vfe-i-nacc"].forEach((fid) => {
        const el = document.getElementById(fid);
        el.addEventListener(el.tagName === "SELECT" || el.type === "checkbox" ? "change" : "input", commitNode);
      });
      document.getElementById("vfe-i-nconn").addEventListener("click", () => {
        setTool("connect");
        state.connectStartNodeId = n.id;
        setStatus(`Connecting from '${n.label}' — click a target node on this floor.`);
        renderActiveCanvas();
      });
      document.getElementById("vfe-i-delete").addEventListener("click", () => deleteSelected());
      return;
    }

    if (kind === "edge") {
      const e = d.edges.find((x) => x.id === id);
      if (!e) { state.selected = null; renderInspector(); return; }
      const nA = d.nodes.find((x) => x.id === e.from_node_id) || state.allNodes.find((x) => String(x.id) === e.from_node_id);
      const nB = d.nodes.find((x) => x.id === e.to_node_id) || state.allNodes.find((x) => String(x.id) === e.to_node_id);
      body.innerHTML = `
        <h3 class="card-title text-sm mb-2">Edit Path Connection</h3>
        <div class="text-xs text-muted mb-2">${CP.escapeHtml(nA ? nA.label : e.from_node_id)} ↔ ${CP.escapeHtml(nB ? nB.label : e.to_node_id)}</div>
        <div class="form-row mb-2">
          <div><label class="form-label text-xs">Type</label>
            <select id="vfe-i-etype" class="form-control vfe-compact-select" style="width:100%;">
              ${["corridor", "ramp", "entrance", "stairs", "lift"].map((t) => `<option value="${t}" ${e.edge_type === t ? "selected" : ""}>${t}</option>`).join("")}
            </select>
          </div>
          <div><label class="form-label text-xs">Distance (m)</label><input id="vfe-i-edist" type="number" step="0.1" min="0.1" class="form-control vfe-compact-select mono" style="width:100%;" value="${e.distance_m}" /></div>
        </div>
        <label class="checkbox-row mb-2 text-xs"><input type="checkbox" id="vfe-i-eacc" ${e.is_accessible ? "checked" : ""} /><span>Step-free accessible</span></label>
        <label class="checkbox-row mb-2 text-xs"><input type="checkbox" id="vfe-i-eblk" ${e.is_blocked ? "checked" : ""} /><span>Temporarily blocked</span></label>
        <button id="vfe-i-delete" class="btn btn-ghost btn-sm" style="color:var(--danger);" type="button">Delete Edge</button>`;
      const commitEdge = () => {
        e.edge_type = document.getElementById("vfe-i-etype").value;
        e.distance_m = Math.max(0.1, Number(document.getElementById("vfe-i-edist").value) || 1);
        e.is_accessible = document.getElementById("vfe-i-eacc").checked ? 1 : 0;
        e.is_blocked = document.getElementById("vfe-i-eblk").checked ? 1 : 0;
        d.upserts.edges.add(e.id);
        updateDirtyUI();
        renderActiveCanvas();
      };
      ["vfe-i-etype", "vfe-i-edist", "vfe-i-eacc", "vfe-i-eblk"].forEach((fid) => {
        const el = document.getElementById(fid);
        el.addEventListener(el.tagName === "SELECT" || el.type === "checkbox" ? "change" : "input", commitEdge);
      });
      document.getElementById("vfe-i-delete").addEventListener("click", () => deleteSelected());
      return;
    }

    if (kind === "landmark") {
      const lm = d.landmarks.find((x) => x.id === id);
      if (!lm) { state.selected = null; renderInspector(); return; }
      const lOpts = LANDMARK_TYPES.map((t) => `<option value="${t.value}" ${lm.landmark_type === t.value ? "selected" : ""}>${t.label}</option>`).join("");
      body.innerHTML = `
        <h3 class="card-title text-sm mb-2">Edit Landmark / QR Marker</h3>
        <div class="form-group mb-2"><label class="form-label text-xs">Name</label><input id="vfe-i-lname" class="form-control vfe-compact-select" style="width:100%;" value="${CP.escapeHtml(lm.name)}" /></div>
        <div class="form-group mb-2"><label class="form-label text-xs">Type</label><select id="vfe-i-ltype" class="form-control vfe-compact-select" style="width:100%;">${lOpts}</select></div>
        <div class="form-group mb-2"><label class="form-label text-xs">Sign Text</label><input id="vfe-i-lsign" class="form-control vfe-compact-select" style="width:100%;" value="${CP.escapeHtml(lm.sign_text || "")}" /></div>
        <div class="form-group mb-2">
          <label class="form-label text-xs">QR Code Value (unique)</label>
          <div class="flex gap-1">
            <input id="vfe-i-lqr" class="form-control vfe-compact-select mono" style="flex:1;width:100%;" value="${CP.escapeHtml(lm.qr_code_value || "")}" placeholder="Optional QR value" />
            <button id="vfe-i-genqr" class="btn btn-outline btn-sm" type="button">Gen</button>
          </div>
        </div>
        <div class="form-group mb-2"><label class="form-label text-xs">Linked Navigation Node</label><select id="vfe-i-lnode" class="form-control vfe-compact-select" style="width:100%;">${nodeOptionsHtml(d, lm.node_id)}</select></div>
        <div class="form-row mb-2">
          <div><label class="form-label text-xs">X</label><input id="vfe-i-lx" type="number" class="form-control vfe-compact-select mono" style="width:100%;" value="${Math.round(lm.svg_x)}" /></div>
          <div><label class="form-label text-xs">Y</label><input id="vfe-i-ly" type="number" class="form-control vfe-compact-select mono" style="width:100%;" value="${Math.round(lm.svg_y)}" /></div>
        </div>
        <button id="vfe-i-delete" class="btn btn-ghost btn-sm" style="color:var(--danger);" type="button">Delete Landmark</button>`;
      const commitLm = () => {
        lm.name = document.getElementById("vfe-i-lname").value;
        lm.landmark_type = document.getElementById("vfe-i-ltype").value;
        lm.sign_text = document.getElementById("vfe-i-lsign").value;
        lm.qr_code_value = document.getElementById("vfe-i-lqr").value;
        lm.node_id = document.getElementById("vfe-i-lnode").value;
        lm.svg_x = Math.max(0, Number(document.getElementById("vfe-i-lx").value) || 0);
        lm.svg_y = Math.max(0, Number(document.getElementById("vfe-i-ly").value) || 0);
        d.upserts.landmarks.add(lm.id);
        updateDirtyUI();
        renderActiveCanvas();
      };
      ["vfe-i-lname", "vfe-i-ltype", "vfe-i-lsign", "vfe-i-lqr", "vfe-i-lnode", "vfe-i-lx", "vfe-i-ly"].forEach((fid) => {
        const el = document.getElementById(fid);
        el.addEventListener(el.tagName === "SELECT" ? "change" : "input", commitLm);
      });
      document.getElementById("vfe-i-genqr").addEventListener("click", async () => {
        const nm = (document.getElementById("vfe-i-lname").value || "LANDMARK").trim();
        const r = await CP.apiFetch(`/api/admin/landmarks/suggest-qr?building_id=${state.buildingId}&floor_id=${floor.id}&name=${encodeURIComponent(nm)}`);
        if (r.ok) {
          document.getElementById("vfe-i-lqr").value = r.data.qr_code_value;
          commitLm();
        } else {
          CP.toast((r.data && r.data.error) || "Could not generate QR value.", "error");
        }
      });
      document.getElementById("vfe-i-delete").addEventListener("click", () => deleteSelected());
    }
  }

  function deleteSelected() {
    const d = activeDraft();
    if (!d || !state.selected) return;
    const { kind, id } = state.selected;
    if (kind === "room") {
      d.rooms = d.rooms.filter((r) => r.id !== id);
      d.upserts.rooms.delete(id);
      if (!id.startsWith("tmp-")) d.deletes.rooms.add(id);
    } else if (kind === "node") {
      d.nodes = d.nodes.filter((n) => n.id !== id);
      d.upserts.nodes.delete(id);
      if (!id.startsWith("tmp-")) d.deletes.nodes.add(id);
      d.edges.filter((e) => e.from_node_id === id || e.to_node_id === id).forEach((e) => {
        d.upserts.edges.delete(e.id);
        if (!e.id.startsWith("tmp-")) d.deletes.edges.add(e.id);
      });
      d.edges = d.edges.filter((e) => e.from_node_id !== id && e.to_node_id !== id);
      d.rooms.forEach((r) => { if (r.node_id === id) { r.node_id = ""; d.upserts.rooms.add(r.id); } });
      d.landmarks.forEach((l) => { if (l.node_id === id) { l.node_id = ""; d.upserts.landmarks.add(l.id); } });
    } else if (kind === "edge") {
      d.edges = d.edges.filter((e) => e.id !== id);
      d.upserts.edges.delete(id);
      if (!id.startsWith("tmp-")) d.deletes.edges.add(id);
    } else if (kind === "landmark") {
      d.landmarks = d.landmarks.filter((l) => l.id !== id);
      d.upserts.landmarks.delete(id);
      if (!id.startsWith("tmp-")) d.deletes.landmarks.add(id);
    }
    state.selected = null;
    updateDirtyUI();
    renderActiveCanvas();
    renderInspector();
  }

  function renderValidationBox(val) {
    const box = document.getElementById("vfe-validation-box");
    if (!box) return;
    if (!val) {
      box.innerHTML = `Click <strong>Validate Floor</strong> to check boundaries, duplicates, disconnected nodes, and wall crossings.`;
      return;
    }
    const errs = val.errors || [];
    const warns = val.warnings || [];
    let html = `<div class="mb-1"><span class="badge ${val.valid ? "badge-teal" : "badge-danger"}">${val.valid ? "Valid for Save" : `${errs.length} Blocking Error(s)`}</span>` +
      (warns.length ? ` <span class="badge badge-amber">${warns.length} Warning(s)</span>` : "") + `</div>`;
    if (errs.length) {
      html += `<ul class="vfe-val-list" style="color:var(--danger);">${errs.map((m) => `<li>${CP.escapeHtml(m)}</li>`).join("")}</ul>`;
    }
    if (warns.length) {
      html += `<ul class="vfe-val-list" style="color:#FCD34D;">${warns.slice(0, 8).map((m) => `<li>${CP.escapeHtml(m)}</li>`).join("")}${warns.length > 8 ? `<li>…and ${warns.length - 8} more</li>` : ""}</ul>`;
    }
    if (!errs.length && !warns.length) {
      html += `<div class="text-muted mt-1">All room boundaries, node links, landmarks, and paths look clean on this floor.</div>`;
    }
    box.innerHTML = html;
  }

  async function validateActiveFloor() {
    const d = activeDraft();
    const floor = activeFloor();
    if (!d || !floor || !state.buildingId) return null;
    const res = await CP.apiFetch("/api/admin/floor-editor/validate", {
      method: "POST",
      body: {
        building_id: state.buildingId,
        floor_id: floor.id,
        map_width: d.map_width,
        map_height: d.map_height,
        rooms: d.rooms,
        nodes: d.nodes,
        edges: d.edges,
        landmarks: d.landmarks,
      },
    });
    if (!res.ok) {
      CP.toast((res.data && res.data.error) || "Validation request failed.", "error");
      return null;
    }
    d.validation = res.data;
    renderValidationBox(res.data);
    renderActiveCanvas();
    return res.data;
  }

  async function saveActiveFloor() {
    const d = activeDraft();
    const floor = activeFloor();
    if (!d || !floor || !state.buildingId) return;
    if (countChanges(d) === 0) return;

    const btn = document.getElementById("vfe-btn-save");
    if (btn) btn.disabled = true;

    const changeset = {
      floor_updates: d.floorDirty ? {
        map_width: d.map_width,
        map_height: d.map_height,
        scale_meters_per_unit: d.scale_meters_per_unit,
      } : {},
      rooms: {
        upsert: d.rooms.filter((r) => d.upserts.rooms.has(r.id)),
        delete_ids: Array.from(d.deletes.rooms),
      },
      nodes: {
        upsert: d.nodes.filter((n) => d.upserts.nodes.has(n.id)),
        delete_ids: Array.from(d.deletes.nodes),
      },
      edges: {
        upsert: d.edges.filter((e) => d.upserts.edges.has(e.id)),
        delete_ids: Array.from(d.deletes.edges),
      },
      landmarks: {
        upsert: d.landmarks.filter((l) => d.upserts.landmarks.has(l.id)),
        delete_ids: Array.from(d.deletes.landmarks),
      },
    };

    const res = await CP.apiFetch("/api/admin/floor-editor/save", {
      method: "POST",
      body: { building_id: state.buildingId, floor_id: floor.id, changeset },
    });
    if (!res.ok) {
      if (btn) btn.disabled = false;
      if (res.data && res.data.validation) {
        d.validation = res.data.validation;
        renderValidationBox(res.data.validation);
        renderActiveCanvas();
      }
      CP.toast((res.data && res.data.error) || "Unable to save changes — fix validation errors.", "error");
      return;
    }

    const s = res.data.summary || {};
    CP.toast(`Saved: ${s.rooms_saved || 0} room(s), ${s.nodes_saved || 0} node(s), ${s.edges_saved || 0} edge(s), ${s.landmarks_saved || 0} landmark(s).`);
    // Refresh authoritative DB records for this building while preserving other floors' drafts
    const keepOtherDrafts = {};
    Object.entries(state.drafts).forEach(([k, v]) => {
      if (Number(k) !== Number(floor.id) && countChanges(v) > 0) keepOtherDrafts[k] = v;
    });
    await loadBuilding(state.buildingId, floor.id, keepOtherDrafts);
    if (res.data.validation) renderValidationBox(res.data.validation);
    if (window.CPAdminRefresh) window.CPAdminRefresh();
  }

  function discardActiveFloor() {
    const floor = activeFloor();
    if (!floor) return;
    state.drafts[String(floor.id)] = makeDraftFromLoaded(floor);
    state.selected = null;
    updateDirtyUI();
    renderActiveCanvas();
    renderInspector();
    renderValidationBox(null);
    CP.toast(`Discarded unsaved edits on ${floor.label}.`, "info");
  }

  function selectFloor(floorId) {
    state.activeFloorId = Number(floorId);
    state.selected = null;
    state.connectStartNodeId = null;
    if (!state.drafts[String(floorId)]) {
      const f = activeFloor();
      if (f) state.drafts[String(floorId)] = makeDraftFromLoaded(f);
    }
    if (Number(state.compareFloorId) === Number(floorId)) state.compareFloorId = null;
    fitToScreen();
    renderFloorTabs();
    renderActiveCanvas();
    renderCompareCanvas();
    renderInspector();
    const d = activeDraft();
    renderValidationBox(d ? d.validation : null);
  }

  async function loadBuilding(buildingId, preferredFloorId = null, preserveDrafts = null) {
    if (!buildingId) return;
    state.buildingId = Number(buildingId);
    const [fRes, rRes, gRes, lRes] = await Promise.all([
      CP.apiFetch(`/api/admin/floors?building_id=${state.buildingId}`),
      CP.apiFetch(`/api/admin/rooms?building_id=${state.buildingId}`),
      CP.apiFetch(`/api/admin/graph/${state.buildingId}`),
      CP.apiFetch(`/api/admin/landmarks?building_id=${state.buildingId}`),
    ]);
    state.floors = fRes.ok ? (fRes.data.floors || []) : [];
    state.allRooms = rRes.ok ? (rRes.data.rooms || []) : [];
    state.allNodes = gRes.ok ? (gRes.data.nodes || []) : [];
    state.allEdges = gRes.ok ? (gRes.data.edges || []) : [];
    state.allLandmarks = lRes.ok ? (lRes.data.landmarks || []) : [];
    state.drafts = preserveDrafts ? { ...preserveDrafts } : {};
    state.floors.forEach((f) => {
      if (!state.drafts[String(f.id)]) state.drafts[String(f.id)] = makeDraftFromLoaded(f);
    });
    const pickId = preferredFloorId && state.floors.some((f) => Number(f.id) === Number(preferredFloorId))
      ? Number(preferredFloorId)
      : (state.floors[0] ? Number(state.floors[0].id) : null);
    state.activeFloorId = pickId;
    renderFloorTabs();
    renderActiveCanvas();
    renderCompareCanvas();
    renderInspector();
    updateDirtyUI();
  }

  function handleCanvasEvents() {
    const svg = document.getElementById("vfe-svg");
    const vp = document.getElementById("vfe-viewport");
    if (!svg || !vp) return;

    vp.addEventListener("wheel", (e) => {
      e.preventDefault();
      const pt = getSvgPoint(svg, e.clientX, e.clientY);
      setZoom(state.zoom * (e.deltaY < 0 ? 1.15 : 0.87), pt.x, pt.y);
    }, { passive: false });

    svg.addEventListener("pointerdown", (e) => {
      const d = activeDraft();
      const floor = activeFloor();
      if (!d || !floor) return;
      const pt = getSvgPoint(svg, e.clientX, e.clientY);
      const clampedX = Math.max(0, Math.min(d.map_width, pt.x));
      const clampedY = Math.max(0, Math.min(d.map_height, pt.y));

      if (e.button === 1 || state.tool === "pan") {
        state.drag = { mode: "pan", startClientX: e.clientX, startClientY: e.clientY, startPanX: state.panX, startPanY: state.panY };
        svg.setPointerCapture(e.pointerId);
        return;
      }

      if (state.tool === "draw-room") {
        state.drag = { mode: "draw-room", startX: clampedX, startY: clampedY, previewRect: { x: clampedX, y: clampedY, w: 0, h: 0 } };
        svg.setPointerCapture(e.pointerId);
        return;
      }

      if (state.tool === "add-node") {
        const nid = nextTmp("node");
        const count = d.nodes.length + 1;
        const n = { id: nid, floor_id: floor.id, label: `Corridor Node ${count}`, node_type: "corridor", svg_x: Math.round(clampedX), svg_y: Math.round(clampedY), accessible: 1 };
        d.nodes.push(n);
        d.upserts.nodes.add(nid);
        state.selected = { kind: "node", id: nid };
        updateDirtyUI();
        renderActiveCanvas();
        renderInspector();
        return;
      }

      if (state.tool === "add-landmark") {
        const lid = nextTmp("lm");
        const lm = {
          id: lid, building_id: state.buildingId, floor_id: floor.id, node_id: "",
          name: `Landmark ${d.landmarks.length + 1}`, sign_text: "", landmark_type: "qr",
          qr_code_value: "", svg_x: Math.round(clampedX), svg_y: Math.round(clampedY),
          confidence_threshold: 0.65,
        };
        d.landmarks.push(lm);
        d.upserts.landmarks.add(lid);
        state.selected = { kind: "landmark", id: lid };
        updateDirtyUI();
        renderActiveCanvas();
        renderInspector();
        return;
      }

      const nodeEl = e.target.closest("[data-node-id]");
      if (state.tool === "connect") {
        if (!nodeEl) return;
        const clickedId = nodeEl.getAttribute("data-node-id");
        if (!state.connectStartNodeId) {
          state.connectStartNodeId = clickedId;
          const n = d.nodes.find((x) => x.id === clickedId);
          setStatus(`Connecting from '${n ? n.label : clickedId}' — click the second node.`);
          renderActiveCanvas();
          return;
        }
        if (state.connectStartNodeId === clickedId) {
          state.connectStartNodeId = null;
          renderActiveCanvas();
          return;
        }
        const nA = d.nodes.find((x) => x.id === state.connectStartNodeId);
        const nB = d.nodes.find((x) => x.id === clickedId);
        if (nA && nB) {
          const dup = d.edges.some((ed) => (ed.from_node_id === nA.id && ed.to_node_id === nB.id) || (ed.from_node_id === nB.id && ed.to_node_id === nA.id));
          if (dup) {
            CP.toast("These two nodes are already connected.", "warn");
          } else {
            const blocker = findWallCrossingRoom(nA, nB, d.rooms);
            if (blocker) {
              CP.toast(`Blocked: path cuts through '${blocker.name}' boundary. Route via corridor nodes.`, "error");
              setStatus(`Blocked connection through '${blocker.name}' wall.`);
            } else {
              const eid = nextTmp("edge");
              const dist = Math.max(0.5, Number((Math.hypot(nB.svg_x - nA.svg_x, nB.svg_y - nA.svg_y) * d.scale_meters_per_unit).toFixed(2)));
              d.edges.push({ id: eid, from_node_id: nA.id, to_node_id: nB.id, distance_m: dist, edge_type: "corridor", is_accessible: 1, is_blocked: 0, bidirectional: 1 });
              d.upserts.edges.add(eid);
              state.selected = { kind: "edge", id: eid };
              updateDirtyUI();
              renderInspector();
            }
          }
        }
        state.connectStartNodeId = null;
        renderActiveCanvas();
        return;
      }

      // SELECT tool hit testing (resize handle -> landmark -> node -> edge -> room)
      const resizeId = e.target.getAttribute && e.target.getAttribute("data-resize-room");
      if (resizeId) {
        const rm = d.rooms.find((r) => r.id === resizeId);
        if (rm) {
          state.selected = { kind: "room", id: rm.id };
          state.drag = { mode: "resize-room", id: rm.id };
          svg.setPointerCapture(e.pointerId);
        }
        return;
      }
      const lmEl = e.target.closest("[data-lm-id]");
      if (lmEl) {
        const lid = lmEl.getAttribute("data-lm-id");
        state.selected = { kind: "landmark", id: lid };
        const lm = d.landmarks.find((x) => x.id === lid);
        state.drag = { mode: "move-lm", id: lid, offX: clampedX - lm.svg_x, offY: clampedY - lm.svg_y };
        svg.setPointerCapture(e.pointerId);
        renderActiveCanvas();
        renderInspector();
        return;
      }
      if (nodeEl) {
        const nid = nodeEl.getAttribute("data-node-id");
        state.selected = { kind: "node", id: nid };
        const n = d.nodes.find((x) => x.id === nid);
        state.drag = { mode: "move-node", id: nid, offX: clampedX - n.svg_x, offY: clampedY - n.svg_y };
        svg.setPointerCapture(e.pointerId);
        renderActiveCanvas();
        renderInspector();
        return;
      }
      const edgeEl = e.target.closest("[data-edge-id]");
      if (edgeEl) {
        state.selected = { kind: "edge", id: edgeEl.getAttribute("data-edge-id") };
        renderActiveCanvas();
        renderInspector();
        return;
      }
      const roomEl = e.target.closest("[data-id]");
      if (roomEl && roomEl.classList.contains("vfe-room-g")) {
        const rid = roomEl.getAttribute("data-id");
        state.selected = { kind: "room", id: rid };
        const rm = d.rooms.find((x) => x.id === rid);
        state.drag = { mode: "move-room", id: rid, offX: clampedX - rm.svg_x, offY: clampedY - rm.svg_y };
        svg.setPointerCapture(e.pointerId);
        renderActiveCanvas();
        renderInspector();
        return;
      }
      state.selected = null;
      renderActiveCanvas();
      renderInspector();
    });

    svg.addEventListener("pointermove", (e) => {
      if (!state.drag) return;
      const d = activeDraft();
      if (!d) return;
      if (state.drag.mode === "pan") {
        const rect = svg.getBoundingClientRect();
        const scaleX = d.map_width / Math.max(1, rect.width);
        const scaleY = d.map_height / Math.max(1, rect.height);
        state.panX = state.drag.startPanX + (e.clientX - state.drag.startClientX) * scaleX;
        state.panY = state.drag.startPanY + (e.clientY - state.drag.startClientY) * scaleY;
        applyTransform();
        return;
      }
      const pt = getSvgPoint(svg, e.clientX, e.clientY);
      const cx = Math.max(0, Math.min(d.map_width, pt.x));
      const cy = Math.max(0, Math.min(d.map_height, pt.y));
      if (state.drag.mode === "draw-room") {
        const sx = state.drag.startX, sy = state.drag.startY;
        state.drag.previewRect = { x: Math.min(sx, cx), y: Math.min(sy, cy), w: Math.abs(cx - sx), h: Math.abs(cy - sy) };
        renderActiveCanvas();
      } else if (state.drag.mode === "move-room") {
        const rm = d.rooms.find((r) => r.id === state.drag.id);
        if (rm) {
          rm.svg_x = Math.round(Math.max(0, Math.min(d.map_width - rm.width, cx - state.drag.offX)));
          rm.svg_y = Math.round(Math.max(0, Math.min(d.map_height - rm.height, cy - state.drag.offY)));
          d.upserts.rooms.add(rm.id);
          renderActiveCanvas();
        }
      } else if (state.drag.mode === "resize-room") {
        const rm = d.rooms.find((r) => r.id === state.drag.id);
        if (rm) {
          rm.width = Math.round(Math.max(16, Math.min(d.map_width - rm.svg_x, cx - rm.svg_x)));
          rm.height = Math.round(Math.max(16, Math.min(d.map_height - rm.svg_y, cy - rm.svg_y)));
          d.upserts.rooms.add(rm.id);
          renderActiveCanvas();
        }
      } else if (state.drag.mode === "move-node") {
        const n = d.nodes.find((x) => x.id === state.drag.id);
        if (n) {
          n.svg_x = Math.round(cx);
          n.svg_y = Math.round(cy);
          d.upserts.nodes.add(n.id);
          renderActiveCanvas();
        }
      } else if (state.drag.mode === "move-lm") {
        const lm = d.landmarks.find((x) => x.id === state.drag.id);
        if (lm) {
          lm.svg_x = Math.round(cx);
          lm.svg_y = Math.round(cy);
          d.upserts.landmarks.add(lm.id);
          renderActiveCanvas();
        }
      }
    });

    const endDrag = () => {
      if (!state.drag) return;
      const d = activeDraft();
      const floor = activeFloor();
      if (state.drag.mode === "draw-room" && d && floor) {
        const r = state.drag.previewRect;
        state.drag = null;
        if (r && r.w >= 20 && r.h >= 20) {
          const rid = nextTmp("room");
          const rm = {
            id: rid, building_id: state.buildingId, floor_id: floor.id, node_id: "",
            name: `New Room ${d.rooms.length + 1}`, code: "", room_type: "room",
            svg_x: Math.round(r.x), svg_y: Math.round(r.y), width: Math.round(r.w), height: Math.round(r.h),
            is_accessible: 1, keywords: "",
          };
          d.rooms.push(rm);
          d.upserts.rooms.add(rid);
          state.selected = { kind: "room", id: rid };
          setTool("select");
          updateDirtyUI();
          renderInspector();
          const nameIn = document.getElementById("vfe-i-name");
          if (nameIn) { nameIn.focus(); nameIn.select(); }
        } else {
          renderActiveCanvas();
        }
        return;
      }
      if (state.drag.mode !== "pan") {
        updateDirtyUI();
        renderInspector();
      }
      state.drag = null;
    };
    svg.addEventListener("pointerup", endDrag);
    svg.addEventListener("pointercancel", endDrag);

    document.addEventListener("keydown", (e) => {
      if (!document.getElementById("tab-editor")?.classList.contains("active")) return;
      const tag = (e.target && e.target.tagName) || "";
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
      const k = e.key.toLowerCase();
      if (k === "v") setTool("select");
      else if (k === "h") setTool("pan");
      else if (k === "r") setTool("draw-room");
      else if (k === "n") setTool("add-node");
      else if (k === "c") setTool("connect");
      else if (k === "l") setTool("add-landmark");
      else if (k === "escape") { state.connectStartNodeId = null; state.drag = null; renderActiveCanvas(); }
      else if ((k === "delete" || k === "backspace") && state.selected) { e.preventDefault(); deleteSelected(); }
    });
  }

  function bindControls() {
    document.querySelectorAll("[data-vfe-tool]").forEach((btn) => {
      btn.addEventListener("click", () => setTool(btn.dataset.vfeTool));
    });
    document.getElementById("vfe-zoom-in")?.addEventListener("click", () => setZoom(state.zoom * 1.25));
    document.getElementById("vfe-zoom-out")?.addEventListener("click", () => setZoom(state.zoom / 1.25));
    document.getElementById("vfe-fit")?.addEventListener("click", fitToScreen);
    document.getElementById("vfe-show-rooms")?.addEventListener("change", (e) => { state.layers.rooms = e.target.checked; renderActiveCanvas(); renderCompareCanvas(); });
    document.getElementById("vfe-show-graph")?.addEventListener("change", (e) => { state.layers.graph = e.target.checked; renderActiveCanvas(); renderCompareCanvas(); });
    document.getElementById("vfe-show-landmarks")?.addEventListener("change", (e) => { state.layers.landmarks = e.target.checked; renderActiveCanvas(); renderCompareCanvas(); });
    document.getElementById("vfe-img-opacity")?.addEventListener("input", (e) => { state.imgOpacity = Number(e.target.value); renderActiveCanvas(); });
    document.getElementById("vfe-compare-select")?.addEventListener("change", (e) => {
      state.compareFloorId = e.target.value ? Number(e.target.value) : null;
      renderCompareCanvas();
    });
    document.getElementById("vfe-btn-validate")?.addEventListener("click", validateActiveFloor);
    document.getElementById("vfe-btn-save")?.addEventListener("click", saveActiveFloor);
    document.getElementById("vfe-btn-discard")?.addEventListener("click", discardActiveFloor);
    document.getElementById("vfe-scale-input")?.addEventListener("change", (e) => {
      const d = activeDraft();
      const v = Number(e.target.value);
      if (d && Number.isFinite(v) && v > 0) {
        d.scale_meters_per_unit = v;
        d.floorDirty = true;
        updateDirtyUI();
      }
    });
    document.getElementById("vfe-btn-cf-link")?.addEventListener("click", () => {
      const d = activeDraft();
      const fromId = document.getElementById("vfe-cf-from")?.value;
      const toId = document.getElementById("vfe-cf-to")?.value;
      const etype = document.getElementById("vfe-cf-type")?.value || "stairs";
      const dist = Math.max(1, Number(document.getElementById("vfe-cf-dist")?.value) || 4.5);
      if (!d || !fromId || !toId) { CP.toast("Select nodes on both floors to link.", "warn"); return; }
      const dup = d.edges.some((e) => (e.from_node_id === fromId && e.to_node_id === toId) || (e.from_node_id === toId && e.to_node_id === fromId));
      if (dup) { CP.toast("Cross-floor link already exists.", "warn"); return; }
      const eid = nextTmp("edge");
      d.edges.push({
        id: eid, from_node_id: fromId, to_node_id: toId, distance_m: dist,
        edge_type: etype, is_accessible: etype === "lift" ? 1 : 0, is_blocked: 0, bidirectional: 1,
      });
      d.upserts.edges.add(eid);
      updateDirtyUI();
      renderActiveCanvas();
      CP.toast(`Staged ${etype} connection — click Save Changes to persist.`);
    });

    document.getElementById("vfe-btn-copy-template")?.addEventListener("click", () => {
      const bTab = document.querySelector('.tab-btn[data-tab="buildings"]');
      if (bTab) bTab.click();
      document.getElementById("ai-map-builder-card")?.scrollIntoView({ behavior: "smooth", block: "start" });
      CP.toast("Use 'Copy Repeated Floor Template' to preview & copy an approved floor layout.", "info");
    });

    document.getElementById("btn-open-visual-editor")?.addEventListener("click", () => {
      const eTab = document.querySelector('.tab-btn[data-tab="editor"]');
      if (eTab) eTab.click();
    });

    // Proportional image upload directly inside the editor
    document.getElementById("vfe-upload-input")?.addEventListener("change", async (e) => {
      const file = e.target.files && e.target.files[0];
      const floor = activeFloor();
      if (!file || !floor) return;
      let targetW = 1000, targetH = 620;
      const objUrl = URL.createObjectURL(file);
      try {
        await new Promise((resolve, reject) => {
          const img = new Image();
          img.onload = () => {
            const nw = img.naturalWidth || 1000;
            const nh = img.naturalHeight || 620;
            const scale = Math.min(1, 1200 / Math.max(nw, nh));
            targetW = Math.max(400, Math.round(nw * scale));
            targetH = Math.max(300, Math.round(nh * scale));
            resolve();
          };
          img.onerror = reject;
          img.src = objUrl;
        });
      } catch (_) {
        // SVG or unreadable dimensions — keep floor default
      } finally {
        URL.revokeObjectURL(objUrl);
      }

      const fd = new FormData();
      if (floor.map_image_path) {
        const ok = confirm(
          `Floor '${floor.label}' already has an uploaded map.\n\nReplace the active map reference? (The existing file in Supabase Storage will be preserved.)`
        );
        if (!ok) { e.target.value = ""; return; }
        fd.append("confirm_replace", "true");
      }
      fd.append("map_file", file);
      fd.append("map_width", String(targetW));
      fd.append("map_height", String(targetH));
      fd.append("scale_meters_per_unit", String(activeDraft()?.scale_meters_per_unit || 0.08));
      setStatus("Uploading floor plan image preserving original proportions…");
      const res = await CP.apiFetch(`/api/admin/floors/${floor.id}/upload-map`, { method: "POST", body: fd });
      e.target.value = "";
      if (res.ok) {
        CP.toast(`Uploaded floor plan (${targetW}×${targetH} proportional canvas).`);
        await loadBuilding(state.buildingId, floor.id, state.drafts);
        const fRef = activeFloor();
        if (fRef) {
          fRef.map_image_path = res.data.map_image_path;
          fRef.map_width = targetW;
          fRef.map_height = targetH;
          if (state.drafts[String(floor.id)]) {
            state.drafts[String(floor.id)].map_width = targetW;
            state.drafts[String(floor.id)].map_height = targetH;
          }
        }
        fitToScreen();
        renderActiveCanvas();
      } else {
        CP.toast((res.data && res.data.error) || "Upload failed.", "error");
        setStatus((res.data && res.data.error) || "Upload failed.");
      }
    });
  }

  function init() {
    if (state.initialized) return;
    state.initialized = true;
    bindControls();
    handleCanvasEvents();
    document.querySelectorAll('.tab-btn[data-tab="editor"]').forEach((btn) => {
      btn.addEventListener("click", () => {
        const bSel = document.getElementById("admin-building-filter");
        const bid = bSel ? Number(bSel.value) : state.buildingId;
        if (bid && bid !== state.buildingId) loadBuilding(bid);
        else renderActiveCanvas();
      });
    });
  }

  window.CPFloorEditor = {
    init,
    loadBuilding,
  };

  document.addEventListener("DOMContentLoaded", init);
})();
