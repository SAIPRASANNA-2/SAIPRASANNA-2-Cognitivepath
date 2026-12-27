/* CognitivePath Dual-Engine Outdoor Map Adapter
 * - Primary: Google Maps JavaScript API (ONLY when GOOGLE_MAPS_API_KEY is configured server-side)
 * - Automatic Fallback: Leaflet + OpenStreetMap (when key is absent, blocked, or fails to load)
 * Preserves existing indoor SVG map completely separate from outdoor maps.
 */
window.CP_MAP = (function () {
  let googleLoadPromise = null;
  let googleFailed = false;

  function getConfig() {
    return window.CP_MAPS_CONFIG || { googleMapsEnabled: false, googleMapsKey: "" };
  }

  function loadGoogleMapsOnce() {
    const cfg = getConfig();
    if (!cfg.googleMapsEnabled || !cfg.googleMapsKey || googleFailed) {
      return Promise.resolve(false);
    }
    if (window.google && window.google.maps) {
      return Promise.resolve(true);
    }
    if (googleLoadPromise) return googleLoadPromise;

    googleLoadPromise = new Promise((resolve) => {
      const prevAuthFail = window.gm_authFailure;
      window.gm_authFailure = () => {
        googleFailed = true;
        if (typeof prevAuthFail === "function") prevAuthFail();
        resolve(false);
      };
      const cbName = "__cpGoogleMapsReady";
      window[cbName] = () => {
        resolve(Boolean(window.google && window.google.maps && !googleFailed));
      };
      const s = document.createElement("script");
      s.src = `https://maps.googleapis.com/maps/api/js?key=${encodeURIComponent(cfg.googleMapsKey)}&callback=${cbName}&v=weekly`;
      s.async = true;
      s.defer = true;
      s.onerror = () => {
        googleFailed = true;
        resolve(false);
      };
      document.head.appendChild(s);
    });
    return googleLoadPromise;
  }

  function createLeafletAdapter(el, opts) {
    if (typeof window.L === "undefined") {
      el.innerHTML = `<div style="display:grid;place-items:center;height:100%;padding:20px;text-align:center;" class="text-sm text-muted">Map unavailable right now. You can still use location search and directions.</div>`;
      return null;
    }
    const map = L.map(el, { zoomControl: true, attributionControl: false }).setView(opts.center || [20.5937, 78.9629], opts.zoom || 5);
    let fallbackUsed = false;
    let errCount = 0;
    const primaryTiles = L.tileLayer("https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19,
    });
    primaryTiles.on("tileerror", () => {
      errCount += 1;
      if (errCount >= 3 && !fallbackUsed) {
        fallbackUsed = true;
        updateCreditsText(true);
        const alt = L.tileLayer("https://{s}.basemaps.cartocdn.com/rastertiles/voyager/{z}/{x}/{y}{r}.png", {
          maxZoom: 19,
        });
        alt.on("tileerror", () => {
          if (opts.onStatus) opts.onStatus("Map tiles could not load. Please check your internet connection.");
        });
        alt.addTo(map);
      }
    });
    primaryTiles.on("tileload", () => { if (opts.onStatus) opts.onStatus(""); });
    primaryTiles.addTo(map);

    // Discreet map info / credits control (keeps legally required attribution accessible without clutter)
    const creditsWrap = document.createElement("div");
    creditsWrap.style.cssText = "position:absolute;right:8px;bottom:8px;z-index:500;display:flex;flex-direction:column;align-items:flex-end;gap:4px;pointer-events:none;";
    const creditsPop = document.createElement("div");
    creditsPop.style.cssText = "display:none;background:rgba(29,20,42,0.96);color:#E8DCEF;border:1px solid rgba(232,220,239,0.22);border-radius:8px;padding:6px 10px;font-size:11px;line-height:1.35;box-shadow:0 6px 18px rgba(6,4,12,0.45);pointer-events:auto;max-width:240px;";
    const creditsBtn = document.createElement("button");
    creditsBtn.type = "button";
    creditsBtn.setAttribute("aria-label", "Map information and credits");
    creditsBtn.setAttribute("aria-expanded", "false");
    creditsBtn.title = "Map credits";
    creditsBtn.textContent = "ⓘ";
    creditsBtn.style.cssText = "width:24px;height:24px;border-radius:50%;border:1px solid rgba(232,220,239,0.34);background:rgba(36,19,47,0.92);color:#FFFFFF;font-size:13px;font-weight:700;line-height:1;display:grid;place-items:center;cursor:pointer;pointer-events:auto;box-shadow:0 2px 8px rgba(0,0,0,0.35);padding:0;";
    function updateCreditsText(withCarto) {
      creditsPop.innerHTML =
        `Map data &copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer" style="color:#FF95C3;">OpenStreetMap</a> contributors` +
        (withCarto ? `, &copy; <a href="https://carto.com/attributions" target="_blank" rel="noopener noreferrer" style="color:#FF95C3;">CARTO</a>` : "") +
        ` · Rendered with <a href="https://leafletjs.com" target="_blank" rel="noopener noreferrer" style="color:#FF95C3;">Leaflet</a>`;
    }
    updateCreditsText(false);
    creditsBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const open = creditsPop.style.display === "none";
      creditsPop.style.display = open ? "block" : "none";
      creditsBtn.setAttribute("aria-expanded", String(open));
    });
    creditsWrap.appendChild(creditsPop);
    creditsWrap.appendChild(creditsBtn);
    el.style.position = el.style.position || "relative";
    el.appendChild(creditsWrap);

    const markers = new Map();
    const circles = new Map();
    const lines = new Map();

    return {
      engine: "leaflet",
      getEngine: () => "leaflet",
      setView(lat, lon, zoom) { map.setView([lat, lon], zoom || map.getZoom()); },
      fitBounds(pts, pad = 40) {
        if (!pts || !pts.length) return;
        if (pts.length === 1) map.setView(pts[0], 14);
        else map.fitBounds(pts, { padding: [pad, pad] });
      },
      fitCircle(key, pad = 25) {
        const c = circles.get(key);
        if (c) map.fitBounds(c.getBounds(), { padding: [pad, pad] });
      },
      setMarker(key, mOpts) {
        const ll = [Number(mOpts.lat), Number(mOpts.lon)];
        let mk = markers.get(key);
        if (mk) {
          mk.setLatLng(ll);
        } else {
          mk = L.circleMarker(ll, {
            radius: mOpts.radius || 8,
            color: mOpts.strokeColor || "#FFFFFF",
            weight: mOpts.strokeWeight || 2.5,
            fillColor: mOpts.color || "#C27439",
            fillOpacity: mOpts.fillOpacity ?? 0.95,
          }).addTo(map);
          markers.set(key, mk);
        }
        if (mOpts.popupNode) mk.bindPopup(mOpts.popupNode);
        else if (mOpts.popupHtml) mk.bindPopup(mOpts.popupHtml);
        return mk;
      },
      openPopup(key) {
        const mk = markers.get(key);
        if (mk) {
          map.setView(mk.getLatLng(), Math.max(map.getZoom(), 14));
          mk.openPopup();
        }
      },
      removeMarker(key) {
        const mk = markers.get(key);
        if (mk) { map.removeLayer(mk); markers.delete(key); }
      },
      clearPrefix(prefix) {
        [...markers.keys()].filter((k) => k.startsWith(prefix)).forEach((k) => {
          map.removeLayer(markers.get(k));
          markers.delete(k);
        });
      },
      setCircle(key, cOpts) {
        const ll = [Number(cOpts.lat), Number(cOpts.lon)];
        let c = circles.get(key);
        if (c) {
          c.setLatLng(ll).setRadius(cOpts.radiusM);
        } else {
          c = L.circle(ll, {
            radius: cOpts.radiusM,
            color: cOpts.color || "#A72BAE",
            weight: 1.5,
            dashArray: cOpts.dashed ? "6 6" : null,
            fillColor: cOpts.fillColor || "#D52B75",
            fillOpacity: cOpts.fillOpacity ?? 0.06,
          }).addTo(map);
          circles.set(key, c);
        }
      },
      removeCircle(key) {
        const c = circles.get(key);
        if (c) { map.removeLayer(c); circles.delete(key); }
      },
      setPolyline(key, coords, lOpts = {}) {
        const old = lines.get(key);
        if (old) map.removeLayer(old);
        const ln = L.polyline(coords, {
          color: lOpts.color || "#D52B75",
          weight: lOpts.weight || 5,
          opacity: 0.9,
          dashArray: lOpts.dashed ? "8 8" : null,
        }).addTo(map);
        lines.set(key, ln);
        map.fitBounds(ln.getBounds(), { padding: [45, 45] });
      },
      removePolyline(key) {
        const ln = lines.get(key);
        if (ln) { map.removeLayer(ln); lines.delete(key); }
      },
      invalidateSize() { setTimeout(() => map.invalidateSize(), 80); },
    };
  }

  function createGoogleAdapter(el, opts) {
    const gm = window.google.maps;
    const center = opts.center ? { lat: Number(opts.center[0]), lng: Number(opts.center[1]) } : { lat: 20.5937, lng: 78.9629 };
    const map = new gm.Map(el, {
      center,
      zoom: opts.zoom || 5,
      mapTypeControl: true,
      streetViewControl: false,
      fullscreenControl: true,
    });
    const infoWin = new gm.InfoWindow();
    const markers = new Map();
    const circles = new Map();
    const lines = new Map();

    return {
      engine: "google",
      getEngine: () => "google",
      setView(lat, lon, zoom) {
        map.setCenter({ lat: Number(lat), lng: Number(lon) });
        if (zoom) map.setZoom(zoom);
      },
      fitBounds(pts, pad = 40) {
        if (!pts || !pts.length) return;
        if (pts.length === 1) {
          map.setCenter({ lat: Number(pts[0][0]), lng: Number(pts[0][1]) });
          map.setZoom(14);
          return;
        }
        const b = new gm.LatLngBounds();
        pts.forEach((p) => b.extend({ lat: Number(p[0]), lng: Number(p[1]) }));
        map.fitBounds(b, pad);
      },
      fitCircle(key, pad = 25) {
        const c = circles.get(key);
        if (c && c.getBounds()) map.fitBounds(c.getBounds(), pad);
      },
      setMarker(key, mOpts) {
        const pos = { lat: Number(mOpts.lat), lng: Number(mOpts.lon) };
        let rec = markers.get(key);
        if (rec) {
          rec.marker.setPosition(pos);
          rec.content = mOpts.popupNode || mOpts.popupHtml || "";
        } else {
          const marker = new gm.Marker({
            position: pos,
            map,
            title: mOpts.title || "",
            icon: {
              path: gm.SymbolPath.CIRCLE,
              scale: mOpts.radius || 8,
              fillColor: mOpts.color || "#C27439",
              fillOpacity: mOpts.fillOpacity ?? 0.95,
              strokeColor: mOpts.strokeColor || "#FFFFFF",
              strokeWeight: mOpts.strokeWeight || 2.5,
            },
          });
          rec = { marker, content: mOpts.popupNode || mOpts.popupHtml || "" };
          marker.addListener("click", () => {
            if (!rec.content) return;
            infoWin.setContent(rec.content);
            infoWin.open(map, marker);
          });
          markers.set(key, rec);
        }
        return rec.marker;
      },
      openPopup(key) {
        const rec = markers.get(key);
        if (!rec) return;
        map.setCenter(rec.marker.getPosition());
        map.setZoom(Math.max(map.getZoom() || 14, 14));
        if (rec.content) {
          infoWin.setContent(rec.content);
          infoWin.open(map, rec.marker);
        }
      },
      removeMarker(key) {
        const rec = markers.get(key);
        if (rec) { rec.marker.setMap(null); markers.delete(key); }
      },
      clearPrefix(prefix) {
        [...markers.keys()].filter((k) => k.startsWith(prefix)).forEach((k) => {
          markers.get(k).marker.setMap(null);
          markers.delete(k);
        });
      },
      setCircle(key, cOpts) {
        const pos = { lat: Number(cOpts.lat), lng: Number(cOpts.lon) };
        let c = circles.get(key);
        if (c) {
          c.setCenter(pos);
          c.setRadius(cOpts.radiusM);
        } else {
          c = new gm.Circle({
            map,
            center: pos,
            radius: cOpts.radiusM,
            strokeColor: cOpts.color || "#A72BAE",
            strokeOpacity: 0.7,
            strokeWeight: 1.5,
            fillColor: cOpts.fillColor || "#D52B75",
            fillOpacity: cOpts.fillOpacity ?? 0.06,
          });
          circles.set(key, c);
        }
      },
      removeCircle(key) {
        const c = circles.get(key);
        if (c) { c.setMap(null); circles.delete(key); }
      },
      setPolyline(key, coords, lOpts = {}) {
        const old = lines.get(key);
        if (old) old.setMap(null);
        const path = coords.map((p) => ({ lat: Number(p[0]), lng: Number(p[1]) }));
        const ln = new gm.Polyline({
          path,
          geodesic: true,
          strokeColor: lOpts.color || "#D52B75",
          strokeOpacity: 0.9,
          strokeWeight: lOpts.weight || 5,
          map,
        });
        lines.set(key, ln);
        this.fitBounds(coords, 45);
      },
      removePolyline(key) {
        const ln = lines.get(key);
        if (ln) { ln.setMap(null); lines.delete(key); }
      },
      invalidateSize() {
        gm.event.trigger(map, "resize");
      },
    };
  }

  async function create(elementId, opts = {}) {
    const el = typeof elementId === "string" ? document.getElementById(elementId) : elementId;
    if (!el) return null;
    const useGoogle = await loadGoogleMapsOnce();
    if (useGoogle && window.google && window.google.maps) {
      return createGoogleAdapter(el, opts);
    }
    return createLeafletAdapter(el, opts);
  }

  return { create, loadGoogleMapsOnce, getConfig };
})();
