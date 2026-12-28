/* CognitivePath Reusable Interactive SVG Indoor Map Renderer */
window.CPMap = function (svgEl, viewportEl, options = {}) {
  const SVG_NS = "http://www.w3.org/2000/svg";
  let payload = null;
  let routeSegments = [];
  let routeNodeIds = new Set();
  let startNodeId = null;
  let endNodeId = null;
  let currentNodeId = null;
  let showGraphNodes = Boolean(options.showGraphNodes);
  let onRoomClick = options.onRoomClick || null;
  let onMapClick = options.onMapClick || null;

  let viewW = 1000;
  let viewH = 620;
  let zoom = 1;
  let panX = 0;
  let panY = 0;
  let dragging = false;
  let dragStart = { x: 0, y: 0, px: 0, py: 0 };
  let movedDistance = 0;

  function el(tag, attrs = {}, text = null) {
    const node = document.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v !== null && v !== undefined) node.setAttribute(k, String(v));
    }
    if (text !== null) node.textContent = text;
    return node;
  }

  function applyTransform() {
    const g = svgEl.querySelector("#cp-map-layer");
    if (g) {
      g.setAttribute("transform", `translate(${panX}, ${panY}) scale(${zoom})`);
    }
    if (options.onZoomChange) {
      options.onZoomChange(Math.round(zoom * 100));
    }
  }

  function setZoom(nextZoom) {
    const clamped = Math.max(0.65, Math.min(3.2, nextZoom));
    const cx = viewW / 2;
    const cy = viewH / 2;
    const ratio = clamped / zoom;
    panX = cx - (cx - panX) * ratio;
    panY = cy - (cy - panY) * ratio;
    zoom = clamped;
    applyTransform();
  }

  function resetView() {
    zoom = 1;
    panX = 0;
    panY = 0;
    applyTransform();
  }

  function attachPanZoom() {
    if (!viewportEl) return;
    viewportEl.addEventListener("pointerdown", (e) => {
      if (e.button !== 0 && e.pointerType === "mouse") return;
      dragging = true;
      movedDistance = 0;
      dragStart = { x: e.clientX, y: e.clientY, px: panX, py: panY };
      viewportEl.setPointerCapture(e.pointerId);
    });
    viewportEl.addEventListener("pointermove", (e) => {
      if (!dragging) return;
      const rect = viewportEl.getBoundingClientRect();
      const sx = viewW / rect.width;
      const sy = viewH / rect.height;
      const dx = e.clientX - dragStart.x;
      const dy = e.clientY - dragStart.y;
      movedDistance = Math.hypot(dx, dy);
      panX = dragStart.px + dx * sx;
      panY = dragStart.py + dy * sy;
      applyTransform();
    });
    const endDrag = () => { dragging = false; };
    viewportEl.addEventListener("pointerup", endDrag);
    viewportEl.addEventListener("pointercancel", endDrag);

    viewportEl.addEventListener("wheel", (e) => {
      e.preventDefault();
      setZoom(zoom * (e.deltaY < 0 ? 1.12 : 0.9));
    }, { passive: false });

    if (onMapClick) {
      svgEl.addEventListener("click", (e) => {
        if (movedDistance > 6) return;
        const rect = svgEl.getBoundingClientRect();
        const rawX = ((e.clientX - rect.left) / rect.width) * viewW;
        const rawY = ((e.clientY - rect.top) / rect.height) * viewH;
        const mapX = Math.round((rawX - panX) / zoom);
        const mapY = Math.round((rawY - panY) / zoom);
        onMapClick({ x: mapX, y: mapY });
      });
    }
  }

  function roomColors(roomType) {
    switch (roomType) {
      case "lift": return { fill: "#3B1E4F", stroke: "#E28BE8", text: "#F8E8FF" };
      case "stairs": return { fill: "#2E243C", stroke: "#9B86B0", text: "#E8DCEF" };
      case "entrance":
      case "exit": return { fill: "#D52B75", stroke: "#FFFFFF", text: "#FFFFFF" };
      case "library": return { fill: "#281D45", stroke: "#C84ED0", text: "#F1E6FA" };
      case "restroom": return { fill: "#22203B", stroke: "#7C6FA6", text: "#E8DCEF" };
      case "reception": return { fill: "#3D1D3B", stroke: "#E63E88", text: "#FFFFFF" };
      default: return { fill: "#241936", stroke: "#654477", text: "#FFFFFF" };
    }
  }

  function render() {
    while (svgEl.firstChild) svgEl.removeChild(svgEl.firstChild);
    if (!payload || !payload.floor) return;

    viewW = Number(payload.floor.map_width || 1000);
    viewH = Number(payload.floor.map_height || 620);
    svgEl.setAttribute("viewBox", `0 0 ${viewW} ${viewH}`);

    const defs = el("defs");
    // Subtle blueprint dot grid
    const pattern = el("pattern", { id: "cp-grid", width: "40", height: "40", patternUnits: "userSpaceOnUse" });
    pattern.appendChild(el("path", { d: "M 40 0 L 0 0 0 40", fill: "none", stroke: "rgba(232,220,239,0.06)", "stroke-width": "1" }));
    defs.appendChild(pattern);

    const arrow = el("marker", { id: "cp-arrow", viewBox: "0 0 10 10", refX: "6", refY: "5", markerWidth: "5", markerHeight: "5", orient: "auto-start-reverse" });
    arrow.appendChild(el("path", { d: "M 0 1 L 10 5 L 0 9 z", fill: "#D52B75" }));
    defs.appendChild(arrow);
    svgEl.appendChild(defs);

    const layer = el("g", { id: "cp-map-layer" });
    layer.appendChild(el("rect", { x: 0, y: 0, width: viewW, height: viewH, fill: "#171022" }));
    layer.appendChild(el("rect", { x: 0, y: 0, width: viewW, height: viewH, fill: "url(#cp-grid)" }));

    // Uploaded custom floor plan image if configured
    if (payload.floor.map_image_path) {
      layer.appendChild(el("image", {
        href: payload.floor.map_image_path,
        x: 0, y: 0, width: viewW, height: viewH,
        preserveAspectRatio: "xMidYMid meet",
        opacity: 0.92,
      }));
    } else {
      // Architectural outer floor shell
      layer.appendChild(el("rect", {
        x: 34, y: 34, width: viewW - 68, height: viewH - 68, rx: 18,
        fill: "#1E142D", stroke: "#654477", "stroke-width": 2.5,
      }));
      // Soft corridor band along central spine
      layer.appendChild(el("rect", {
        x: 62, y: 240, width: viewW - 124, height: 150, rx: 10,
        fill: "#2A1C3E", stroke: "rgba(232,220,239,0.12)", "stroke-width": 1.2,
      }));
    }

    const currentFloorId = payload.floor.id;

    // 1. Rooms
    (payload.rooms || []).forEach((r) => {
      const c = roomColors(r.room_type);
      const isStart = r.node_id && r.node_id === startNodeId;
      const isEnd = r.node_id && r.node_id === endNodeId;
      const g = el("g", { class: "room-group", "data-room-id": r.id, tabindex: "0", role: "button", "aria-label": `${r.name} (${r.room_type})` });

      let stroke = c.stroke;
      let sw = 1.6;
      if (isEnd) { stroke = "#A72BAE"; sw = 3.5; }
      else if (isStart) { stroke = "#E8DCEF"; sw = 3.5; }

      g.appendChild(el("rect", {
        x: r.svg_x, y: r.svg_y, width: r.width, height: r.height, rx: 10,
        fill: c.fill, stroke, "stroke-width": sw,
      }));

      // Room label (wrapped cleanly)
      const cx = Number(r.svg_x) + Number(r.width) / 2;
      const cy = Number(r.svg_y) + Number(r.height) / 2;
      const words = (r.name || "").split(" ");
      let line1 = r.name, line2 = "";
      if (r.name.length > 16 && words.length > 1) {
        const mid = Math.ceil(words.length / 2);
        line1 = words.slice(0, mid).join(" ");
        line2 = words.slice(mid).join(" ");
      }
      if (line2) {
        g.appendChild(el("text", { x: cx, y: cy - 8, "text-anchor": "middle", "font-size": 12.5, "font-weight": 700, fill: c.text }, line1));
        g.appendChild(el("text", { x: cx, y: cy + 8, "text-anchor": "middle", "font-size": 12.5, "font-weight": 700, fill: c.text }, line2));
        g.appendChild(el("text", { x: cx, y: cy + 25, "text-anchor": "middle", "font-size": 10, fill: c.text, opacity: 0.72 }, r.code || r.room_type));
      } else {
        g.appendChild(el("text", { x: cx, y: cy - 2, "text-anchor": "middle", "font-size": 13, "font-weight": 700, fill: c.text }, line1));
        g.appendChild(el("text", { x: cx, y: cy + 16, "text-anchor": "middle", "font-size": 10, fill: c.text, opacity: 0.72 }, r.code || r.room_type));
      }

      if (r.room_type === "lift") {
        g.appendChild(el("text", { x: cx, y: Number(r.svg_y) + 20, "text-anchor": "middle", "font-size": 9.5, "font-weight": 700, fill: "#E28BE8" }, "♿ ELEVATOR"));
      } else if (r.room_type === "stairs") {
        g.appendChild(el("text", { x: cx, y: Number(r.svg_y) + 20, "text-anchor": "middle", "font-size": 9.5, "font-weight": 700, fill: "#C5B4D4" }, "STAIRS"));
      }

      if (onRoomClick) {
        g.addEventListener("click", (e) => {
          e.stopPropagation();
          if (movedDistance > 6) return;
          onRoomClick(r);
        });
        g.addEventListener("keydown", (e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onRoomClick(r);
          }
        });
      }
      layer.appendChild(g);
    });

    // 2. Navigation edges on current floor (corridor network + blocked paths)
    (payload.edges || []).forEach((e) => {
      if (e.from_floor_id !== currentFloorId || e.to_floor_id !== currentFloorId) return;
      if (e.is_blocked) {
        layer.appendChild(el("line", {
          x1: e.x1, y1: e.y1, x2: e.x2, y2: e.y2,
          stroke: "#B3403A", "stroke-width": 4.5, "stroke-dasharray": "7 6", opacity: 0.85,
        }));
        const mx = (Number(e.x1) + Number(e.x2)) / 2;
        const my = (Number(e.y1) + Number(e.y2)) / 2;
        layer.appendChild(el("circle", { cx: mx, cy: my, r: 9, fill: "#B3403A", stroke: "#fff", "stroke-width": 2 }));
        layer.appendChild(el("text", { x: mx, y: my + 3.5, "text-anchor": "middle", "font-size": 10, "font-weight": 800, fill: "#fff" }, "✕"));
      } else {
        layer.appendChild(el("line", {
          x1: e.x1, y1: e.y1, x2: e.x2, y2: e.y2,
          stroke: showGraphNodes ? "rgba(232,220,239,0.52)" : "rgba(232,220,239,0.18)",
          "stroke-width": showGraphNodes ? 2.5 : 2,
          "stroke-linecap": "round",
        }));
      }
    });

    // 3. Active Route Segments on current floor (with directional arrows)
    const floorSegs = routeSegments.filter((s) => s.from_floor_id === currentFloorId && s.to_floor_id === currentFloorId);
    floorSegs.forEach((s) => {
      layer.appendChild(el("line", {
        x1: s.x1, y1: s.y1, x2: s.x2, y2: s.y2,
        stroke: "#D52B75", "stroke-width": 12, "stroke-linecap": "round", opacity: 0.28,
      }));
      layer.appendChild(el("line", {
        x1: s.x1, y1: s.y1, x2: s.x2, y2: s.y2,
        stroke: "#FF4D9A", "stroke-width": 4.8, "stroke-linecap": "round",
        class: "route-path-anim",
      }));
      // Draw a crisp midpoint chevron arrow showing travel direction
      const dx = Number(s.x2) - Number(s.x1);
      const dy = Number(s.y2) - Number(s.y1);
      const len = Math.hypot(dx, dy);
      if (len >= 48) {
        const mx = (Number(s.x1) + Number(s.x2)) / 2;
        const my = (Number(s.y1) + Number(s.y2)) / 2;
        const angle = (Math.atan2(dy, dx) * 180) / Math.PI;
        layer.appendChild(el("path", {
          d: "M -6 -5 L 5 0 L -6 5 Z",
          fill: "#FFFFFF",
          stroke: "#D52B75",
          "stroke-width": 1.2,
          transform: `translate(${mx}, ${my}) rotate(${angle})`,
        }));
      }
    });

    // Floor transition indicator badge on cross-floor route segment
    routeSegments.forEach((s) => {
      if (s.from_floor_id === currentFloorId && s.to_floor_id !== currentFloorId) {
        const badgeText = s.edge_type === "lift" ? "LIFT ↕" : "STAIRS ↕";
        layer.appendChild(el("rect", { x: s.x1 - 34, y: s.y1 - 34, width: 68, height: 22, rx: 11, fill: "#D52B75" }));
        layer.appendChild(el("text", { x: s.x1, y: s.y1 - 19, "text-anchor": "middle", "font-size": 10, "font-weight": 800, fill: "#FFFFFF" }, badgeText));
      }
    });

    // 4. Registered Landmarks / QR Markers
    (payload.landmarks || []).forEach((lm) => {
      const g = el("g");
      g.appendChild(el("circle", { cx: lm.svg_x, cy: lm.svg_y, r: 9.5, fill: "#3A1D4D", stroke: "#D52B75", "stroke-width": 2 }));
      g.appendChild(el("text", { x: lm.svg_x, y: Number(lm.svg_y) + 3, "text-anchor": "middle", "font-size": 8.5, "font-weight": 800, fill: "#FFFFFF" }, lm.qr_code_value ? "QR" : "L"));
      g.appendChild(el("title", {}, `${lm.name}${lm.qr_code_value ? " · " + lm.qr_code_value : ""}`));
      layer.appendChild(g);
    });

    // 5. Optional Admin Graph Nodes overlay
    if (showGraphNodes) {
      (payload.nodes || []).forEach((n) => {
        const nodeColor = n.node_type === "lift" ? "#E28BE8" : n.node_type === "stairs" ? "#B9A3C7" : "#D52B75";
        layer.appendChild(el("circle", { cx: n.svg_x, cy: n.svg_y, r: 6, fill: nodeColor, stroke: "#fff", "stroke-width": 1.6 }));
        layer.appendChild(el("text", { x: n.svg_x, y: Number(n.svg_y) - 10, "text-anchor": "middle", "font-size": 9, "font-weight": 700, fill: "#E8DCEF" }, `#${n.id} ${n.label}`));
      });
    }

    // 6. Start, Destination & Current Position Markers
    const nodeIndex = {};
    (payload.nodes || []).forEach((n) => { nodeIndex[n.id] = n; });

    if (startNodeId && nodeIndex[startNodeId]) {
      const sn = nodeIndex[startNodeId];
      layer.appendChild(el("circle", { cx: sn.svg_x, cy: sn.svg_y, r: 10.5, fill: "#E8DCEF", stroke: "#171022", "stroke-width": 3 }));
      layer.appendChild(el("text", { x: sn.svg_x, y: Number(sn.svg_y) + 4, "text-anchor": "middle", "font-size": 10, "font-weight": 800, fill: "#171022" }, "S"));
    }

    if (endNodeId && nodeIndex[endNodeId]) {
      const en = nodeIndex[endNodeId];
      layer.appendChild(el("circle", { cx: en.svg_x, cy: en.svg_y, r: 15, fill: "#A72BAE", opacity: 0.42, class: "pulse-ring" }));
      layer.appendChild(el("circle", { cx: en.svg_x, cy: en.svg_y, r: 11.5, fill: "#A72BAE", stroke: "#E8DCEF", "stroke-width": 2.5 }));
      layer.appendChild(el("text", { x: en.svg_x, y: Number(en.svg_y) + 4, "text-anchor": "middle", "font-size": 10.5, "font-weight": 800, fill: "#FFFFFF" }, "D"));
    }

    if (currentNodeId && nodeIndex[currentNodeId]) {
      const cn = nodeIndex[currentNodeId];
      const labelText = "YOU ARE HERE";
      const pillW = 92;
      const pillX = Math.max(8, Math.min(viewW - pillW - 8, Number(cn.svg_x) - pillW / 2));
      const pillY = Number(cn.svg_y) > 64 ? Number(cn.svg_y) - 42 : Number(cn.svg_y) + 20;
      layer.appendChild(el("circle", { cx: cn.svg_x, cy: cn.svg_y, r: 19, fill: "#D52B75", opacity: 0.34, class: "pulse-ring" }));
      layer.appendChild(el("circle", { cx: cn.svg_x, cy: cn.svg_y, r: 9.5, fill: "#FFFFFF", stroke: "#D52B75", "stroke-width": 3.5 }));
      layer.appendChild(el("rect", {
        x: pillX, y: pillY, width: pillW, height: 20, rx: 10,
        fill: "#D52B75", stroke: "#FFFFFF", "stroke-width": 1.4,
      }));
      layer.appendChild(el("text", {
        x: pillX + pillW / 2, y: pillY + 13.5, "text-anchor": "middle",
        "font-size": 9, "font-weight": 800, fill: "#FFFFFF", "letter-spacing": "0.04em",
      }, labelText));
    }

    // Floor label watermark
    layer.appendChild(el("text", {
      x: 52, y: viewH - 48, "font-size": 12, "font-weight": 700, fill: "rgba(232,220,239,0.65)",
    }, `${payload.floor.building_name} · ${payload.floor.label} (Scale: ${payload.floor.scale_meters_per_unit} m/unit)`));

    svgEl.appendChild(layer);
    applyTransform();
  }

  function clear(message = "Select a building and floor to view the map.") {
    payload = null;
    routeSegments = [];
    routeNodeIds = new Set();
    startNodeId = null;
    endNodeId = null;
    currentNodeId = null;
    svgEl.setAttribute("viewBox", "0 0 1000 620");
    svgEl.innerHTML = "";
    svgEl.appendChild(el("rect", { x: 0, y: 0, width: 1000, height: 620, fill: "#171022" }));
    svgEl.appendChild(el("rect", {
      x: 40, y: 40, width: 920, height: 540, rx: 16,
      fill: "#1E142D", stroke: "rgba(232,220,239,0.22)", "stroke-width": 2, "stroke-dasharray": "8 8",
    }));
    svgEl.appendChild(el("text", {
      x: 500, y: 315, "text-anchor": "middle", "font-size": 20, "font-weight": 700, fill: "#B9A3C7",
    }, message));
  }

  attachPanZoom();

  return {
    setFloorData(data) {
      payload = data;
      render();
    },
    clear,
    setRoute(route, sId, eId, cId) {
      routeSegments = route ? (route.segments || []) : [];
      routeNodeIds = new Set(route ? (route.node_ids || []) : []);
      if (sId !== undefined) startNodeId = sId;
      if (eId !== undefined) endNodeId = eId;
      if (cId !== undefined) currentNodeId = cId;
      render();
    },
    setMarkers({ start, end, current }) {
      if (start !== undefined) startNodeId = start;
      if (end !== undefined) endNodeId = end;
      if (current !== undefined) currentNodeId = current;
      render();
    },
    setShowGraphNodes(val) {
      showGraphNodes = Boolean(val);
      render();
    },
    zoomIn() { setZoom(zoom * 1.2); },
    zoomOut() { setZoom(zoom / 1.2); },
    resetView,
    focusOnNode(nodeId, targetZoom = 1.28) {
      if (!payload || !payload.nodes) return;
      const target = payload.nodes.find((n) => n.id === Number(nodeId));
      if (!target) return;
      const z = Math.max(1.0, Math.min(2.0, targetZoom));
      zoom = z;
      panX = viewW / 2 - Number(target.svg_x) * z;
      panY = viewH / 2 - Number(target.svg_y) * z;
      applyTransform();
    },
    render,
  };
};
