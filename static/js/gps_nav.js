/* CognitivePath Automatic GPS Current Location -> Manual Destination -> Outdoor Route Controller */
(function () {
  const state = {
    current: null, // { lat, lon, accuracy, label, country, state, district, city, source }
    destination: null, // { name, address, category, lat, lon, is_registered, building_id, building_code, source }
    route: null,
    navigating: false,
    destSuggestions: [],
    startSuggestions: [],
    map: null,
    mapReadyPromise: null,
    hasRoute: false,
    hasRadius: false,
    watchId: null,
  };

  let destTimer = null;
  let startTimer = null;

  function speakText(text, opts = { force: true }) {
    if (!text) return;
    if (window.CPVoice) {
      window.CPVoice.speak(String(text), {
        language: opts.language || undefined,
        ignoreMute: Boolean(opts.ignoreMute),
      }).catch(() => {});
      return;
    }
    if (typeof window.CP_VOICE_SPEAK === "function") {
      window.CP_VOICE_SPEAK(text, opts);
    }
  }

  function cancelVoice() {
    if (window.CPVoice) {
      window.CPVoice.stop();
      return;
    }
    if (typeof window.CP_VOICE_CANCEL === "function") {
      window.CP_VOICE_CANCEL();
    }
  }

  function announceKey(key, params = {}) {
    const msg = window.CPVoice
      ? window.CPVoice.formatAnnouncement(key, params)
      : (params.fallback || "");
    if (msg) speakText(msg, { force: true });
    return msg;
  }

  function haversineM(lat1, lon1, lat2, lon2) {
    const R = 6371000;
    const toRad = (d) => (d * Math.PI) / 180;
    const dLat = toRad(lat2 - lat1);
    const dLon = toRad(lon2 - lon1);
    const a = Math.sin(dLat / 2) ** 2 + Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
    return 2 * R * Math.asin(Math.min(1, Math.sqrt(a)));
  }

  function pointToSegM(lat, lon, aLat, aLon, bLat, bLon) {
    const mLat = 111132.92;
    const mLon = Math.max(1000, 111412.84 * Math.cos(((lat * Math.PI) / 180)));
    const px = (lon - aLon) * mLon;
    const py = (lat - aLat) * mLat;
    const bx = (bLon - aLon) * mLon;
    const by = (bLat - aLat) * mLat;
    const lenSq = bx * bx + by * by;
    const t = lenSq > 1e-6 ? Math.max(0, Math.min(1, (px * bx + py * by) / lenSq)) : 0;
    const cx = t * bx;
    const cy = t * by;
    return { distM: Math.hypot(px - cx, py - cy), t };
  }

  function computePolylineProgress(lat, lon, coords) {
    if (!Array.isArray(coords) || coords.length < 2) return null;
    let best = { distM: Infinity, segIdx: 0, t: 0 };
    for (let i = 0; i < coords.length - 1; i++) {
      const p = pointToSegM(lat, lon, coords[i][0], coords[i][1], coords[i + 1][0], coords[i + 1][1]);
      if (p.distM < best.distM) best = { distM: p.distM, segIdx: i, t: p.t };
    }
    const segLen = haversineM(coords[best.segIdx][0], coords[best.segIdx][1], coords[best.segIdx + 1][0], coords[best.segIdx + 1][1]);
    let remainingM = segLen * (1 - best.t);
    for (let i = best.segIdx + 1; i < coords.length - 1; i++) {
      remainingM += haversineM(coords[i][0], coords[i][1], coords[i + 1][0], coords[i + 1][1]);
    }
    return { offRouteM: best.distM, remainingM };
  }

  function publishJourneyContext(overrides = {}) {
    const rt = state.route;
    const steps = (rt && rt.steps) || [];
    window.CP_ACTIVE_JOURNEY = {
      mode: "outdoor",
      active: Boolean(state.navigating && rt),
      startLabel: state.current ? state.current.label : "",
      destLabel: state.destination ? state.destination.name : "",
      remainingDistM: overrides.remainingDistM !== undefined ? overrides.remainingDistM : (rt ? Number(rt.distance_m) : null),
      etaSeconds: overrides.etaSeconds !== undefined ? overrides.etaSeconds : (rt ? Number(rt.duration_s) : null),
      nextInstruction: steps[0] ? steps[0].instruction : "",
      alternatives: rt && Array.isArray(rt.alternatives) ? rt.alternatives : [],
      reached: Boolean(overrides.reached),
      updatedAt: Date.now(),
    };
  }

  let spokenMilestones = new Set();
  let offRouteFixes = 0;
  let lastRerouteAt = 0;

  function formatDist(meters) {
    const m = Number(meters) || 0;
    return m >= 1000 ? `${(m / 1000).toFixed(2)} km` : `${Math.round(m)} m`;
  }

  function setMapNote(msg) {
    const note = document.getElementById("outdoor-map-status");
    if (!note) return;
    if (msg) {
      note.textContent = msg;
      note.style.display = "block";
    } else {
      note.style.display = "none";
      note.textContent = "";
    }
  }

  async function initMap() {
    const el = document.getElementById("outdoor-map");
    if (!el || !window.CP_MAP) return null;
    if (state.map) {
      state.map.invalidateSize();
      return state.map;
    }
    if (!state.mapReadyPromise) {
      state.mapReadyPromise = window.CP_MAP.create("outdoor-map", {
        center: [20.5937, 78.9629],
        zoom: 5,
        onStatus: setMapNote,
      });
    }
    state.map = await state.mapReadyPromise;
    if (state.map) state.map.invalidateSize();
    return state.map;
  }

  function updateMapMarkers() {
    if (!state.map) return;
    const bounds = [];

    if (state.current && state.current.lat !== null && state.current.lon !== null) {
      const ll = [state.current.lat, state.current.lon];
      bounds.push(ll);
      state.map.setMarker("user:current", {
        lat: state.current.lat,
        lon: state.current.lon,
        radius: 9,
        color: "#1F756D",
        strokeColor: "#FFFFFF",
        strokeWeight: 3,
        fillOpacity: 1,
        title: "Your Location",
        popupHtml: `<strong>Your Location</strong><br/>${CP.escapeHtml(state.current.label || "Current position")}`,
      });
      if (state.current.accuracy && state.current.accuracy > 0) {
        state.map.setCircle("user:acc", {
          lat: state.current.lat,
          lon: state.current.lon,
          radiusM: state.current.accuracy,
          color: "#1F756D",
          fillColor: "#1F756D",
          fillOpacity: 0.1,
        });
      }
    }

    if (state.destination && state.destination.lat !== null && state.destination.lon !== null) {
      bounds.push([state.destination.lat, state.destination.lon]);
      state.map.setMarker("user:dest", {
        lat: state.destination.lat,
        lon: state.destination.lon,
        radius: 9,
        color: "#E9A36B",
        strokeColor: "#24364B",
        strokeWeight: 3,
        fillOpacity: 1,
        title: state.destination.name,
        popupHtml: `<strong>Destination</strong><br/>${CP.escapeHtml(state.destination.name)}`,
      });
    }

    if (bounds.length && !state.hasRoute) {
      state.map.fitBounds(bounds, 45);
    }
  }

  function setGpsBadge(label, cls) {
    const b = document.getElementById("auto-gps-badge");
    b.className = `badge ${cls}`;
    b.innerHTML = `<span class="badge-dot"></span>${CP.escapeHtml(label)}`;
  }

  function showLocError(msg) {
    const el = document.getElementById("auto-loc-error");
    if (msg) {
      el.textContent = msg;
      el.style.display = "flex";
      document.getElementById("manual-start-fallback").style.display = "block";
    } else {
      el.style.display = "none";
    }
  }

  function accuracyLabel(accM) {
    if (!accM || accM <= 0) return "";
    if (accM <= 40) return "High accuracy";
    if (accM <= 150) return "Good accuracy";
    return "Low accuracy — move near a window or outdoors for a clearer signal";
  }

  function stopLocationWatch() {
    if (state.watchId !== null && navigator.geolocation) {
      try { navigator.geolocation.clearWatch(state.watchId); } catch (_) {}
      state.watchId = null;
    }
  }

  async function updateNearbyRegisteredBuildings(lat, lon, accuracy) {
    const box = document.getElementById("gps-nearby-registered");
    if (!box) return;
    box.style.display = "block";
    box.innerHTML = `<div class="text-xs text-muted">Checking nearby registered buildings…</div>`;

    const res = await CP.apiFetch("/api/locations/gps", {
      method: "POST",
      body: { latitude: lat, longitude: lon, accuracy },
    });
    if (!res.ok) {
      box.innerHTML = `<div class="text-xs text-muted">Unable to check registered buildings right now.</div>`;
      return;
    }
    const list = (res.data.nearby_buildings || []).filter((b) => !b.is_demo);
    if (!list.length) {
      box.innerHTML = `<div class="text-sm text-muted">No registered building found near your current location.</div>`;
      return;
    }
    box.innerHTML =
      `<div class="text-xs" style="font-weight:700;color:var(--navy);margin-bottom:6px;">Nearby Registered Buildings (tap to select)</div>` +
      list.slice(0, 4).map((b) => `
        <button type="button" class="search-item" data-reg-bid="${b.building_id}" style="border-radius:8px;margin-bottom:4px;border:1px solid var(--border);">
          <div>
            <strong>${CP.escapeHtml(b.name)}</strong>
            <small>${CP.escapeHtml(b.category)} · ${CP.escapeHtml(formatDist(b.distance_m))}</small>
          </div>
          <span class="badge ${b.within_campus_radius ? "badge-teal" : "badge-grey"}">Select</span>
        </button>
      `).join("");
    box.querySelectorAll("[data-reg-bid]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const bid = btn.dataset.regBid;
        window.location.href = `/navigation?building_id=${encodeURIComponent(bid)}`;
      });
    });
  }

  async function applyFreshGpsPosition(pos) {
    const { latitude, longitude, accuracy } = pos.coords;
    const accM = Math.round(accuracy || 0);
    state.current = {
      lat: Number(latitude.toFixed(6)),
      lon: Number(longitude.toFixed(6)),
      accuracy: accM,
      label: "Location detected",
      country: "",
      state: "",
      district: "",
      city: "",
      source: "GPS",
    };

    const accNote = accuracyLabel(accM);
    setGpsBadge(accM > 150 ? "Low Accuracy" : "Location Detected", accM > 150 ? "badge-amber" : "badge-teal");
    document.getElementById("auto-loc-source").textContent = "Live Location";
    document.getElementById("auto-loc-display").textContent = "Location detected";
    document.getElementById("auto-loc-details").textContent = accNote;
    updateMapMarkers();
    if (state.map) state.map.setView([state.current.lat, state.current.lon], 15);

    // Reverse geocode actual GPS coordinates (preserve campus / university / place name when available!)
    const rev = await CP.apiFetch(`/api/geo/reverse?lat=${latitude}&lon=${longitude}`);
    if (rev.ok && rev.data && rev.data.external_status !== "unavailable") {
      const d = rev.data;
      const rawName = (d.name || "").trim();
      const looksLikeRoad = rawName && rawName.toLowerCase() === (d.street || "").toLowerCase();
      const campusOrPlace = (!looksLikeRoad && rawName) ? rawName : "";
      const locality = d.village || d.town_or_city || d.suburb || "";
      const districtPart = d.district_note ? "" : d.district;
      const parts = [...new Set([campusOrPlace, locality, districtPart, d.state].filter(Boolean))];
      if (parts.length) {
        state.current.label = parts.join(", ");
      }
      state.current.country = d.country || "";
      state.current.state = d.state || "";
      state.current.district = d.district || "";
      state.current.city = locality;
      document.getElementById("auto-loc-display").textContent = state.current.label;
      document.getElementById("auto-loc-details").textContent = accNote;
      updateMapMarkers();
    } else {
      // Never invent a university or building name when reverse geocoding fails!
      state.current.label = "Location detected";
      document.getElementById("auto-loc-display").textContent = "Location detected";
      document.getElementById("auto-loc-details").textContent = accNote || "Area name is currently unavailable.";
    }

    // Check genuine administrator-registered buildings near this live GPS fix (never auto-select!)
    updateNearbyRegisteredBuildings(state.current.lat, state.current.lon, accM);

    if (state.destination) calculateRoute();
  }

  /* ---------------- 1. Automatic Current Location Detection ---------------- */
  function detectCurrentLocation() {
    const display = document.getElementById("auto-loc-display");
    const details = document.getElementById("auto-loc-details");
    const btn = document.getElementById("btn-refresh-gps");
    showLocError("");
    stopLocationWatch();
    // Never pretend a previously stored location is a live GPS result
    state.current = null;

    if (!navigator.geolocation) {
      setGpsBadge("Unavailable", "badge-danger");
      display.textContent = "Unable to detect your location. Try again or enter your location manually.";
      details.textContent = "";
      showLocError("Location services are not supported in this browser. Tap Enter Manually.");
      return;
    }

    setGpsBadge("Finding…", "badge-amber");
    display.textContent = "Finding your current location…";
    details.textContent = "Please allow location access when asked.";
    btn.disabled = true;
    btn.textContent = "Finding…";

  function haversineMeters(lat1, lon1, lat2, lon2) {
    const R = 6371000;
    const toRad = (d) => (d * Math.PI) / 180;
    const dLat = toRad(lat2 - lat1);
    const dLon = toRad(lon2 - lon1);
    const a =
      Math.sin(dLat / 2) ** 2 +
      Math.cos(toRad(lat1)) * Math.cos(toRad(lat2)) * Math.sin(dLon / 2) ** 2;
    return 2 * R * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
  }

  function minDistanceToRouteMeters(lat, lon, coords) {
    if (!Array.isArray(coords) || !coords.length) return 0;
    let best = Infinity;
    for (let i = 0; i < coords.length; i++) {
      const d = haversineMeters(lat, lon, coords[i][0], coords[i][1]);
      if (d < best) best = d;
    }
    return best;
  }

  navigator.geolocation.getCurrentPosition(
      async (pos) => {
        btn.disabled = false;
        btn.textContent = "DETECT MY CURRENT LOCATION";
        await applyFreshGpsPosition(pos);
        // Keep watching gently for better accuracy OR outdoor deviation recalculation while navigating
        try {
          state.watchId = navigator.geolocation.watchPosition(
            (nextPos) => {
              const outdoorPanel = document.getElementById("outdoor-mode-panel");
              if (!outdoorPanel || outdoorPanel.style.display === "none") return;
              if (!state.current) return;
              const movedM = haversineMeters(
                state.current.lat,
                state.current.lon,
                nextPos.coords.latitude,
                nextPos.coords.longitude
              );
              const prevAcc = state.current.accuracy || 9999;
              const improved = nextPos.coords.accuracy && nextPos.coords.accuracy < prevAcc - 30;
              if (state.navigating && state.route && state.route.coordinates && movedM >= 30) {
                const offRouteM = minDistanceToRouteMeters(
                  nextPos.coords.latitude,
                  nextPos.coords.longitude,
                  state.route.coordinates
                );
                if (offRouteM >= 85) {
                  applyFreshGpsPosition(nextPos);
                  speakText("Route updated from your new location.", { force: true });
                  return;
                }
              }
              if (improved) {
                applyFreshGpsPosition(nextPos);
              }
            },
            () => {},
            { enableHighAccuracy: true, timeout: 15000, maximumAge: 5000 }
          );
        } catch (_) {}
      },
      (err) => {
        btn.disabled = false;
        btn.textContent = "Retry Location";
        let badge = "Unavailable";
        let msg = "Unable to detect your location. Try again or enter your location manually.";
        if (err.code === err.PERMISSION_DENIED) {
          badge = "Permission Needed";
          msg = "Location permission is turned off. Please enable location permission in your browser settings, then tap Retry Location.";
        } else if (err.code === err.POSITION_UNAVAILABLE) {
          badge = "Unavailable";
          msg = "Unable to detect your location. Try again or enter your location manually.";
        } else if (err.code === err.TIMEOUT) {
          badge = "Timed Out";
          msg = "Taking too long to find your location. Move near a window or tap Enter Manually.";
        }
        setGpsBadge(badge, "badge-danger");
        display.textContent = "Your location has not been identified yet";
        details.textContent = "";
        showLocError(msg);
      },
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 0 }
    );
  }

  /* ---------------- Manual Starting Location Fallback ---------------- */
  async function searchManualStart() {
    const q = document.getElementById("manual-start-input").value.trim();
    const box = document.getElementById("manual-start-suggestions");
    if (q.length < 2) { box.style.display = "none"; return; }
    box.style.display = "block";
    box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs text-muted">Searching places…</span></div>`;
    const res = await CP.apiFetch(`/api/geo/search?q=${encodeURIComponent(q)}&limit=8`);
    if (!res.ok || !(res.data.results || []).length) {
      box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs text-muted">${CP.escapeHtml((res.data && res.data.message) || "No matching locations found.")}</span></div>`;
      return;
    }
    state.startSuggestions = res.data.results;
    box.innerHTML = state.startSuggestions.map((s, idx) => `
      <button type="button" class="search-item" data-ms-idx="${idx}">
        <div>
          <strong>${CP.escapeHtml(s.name)}</strong>
          <small>${CP.escapeHtml(s.location_type)} · ${CP.escapeHtml(s.display_name)}</small>
        </div>
        <span class="badge badge-amber" style="font-size:0.68rem;">Use Start</span>
      </button>
    `).join("");
    box.querySelectorAll("[data-ms-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const chosen = state.startSuggestions[Number(btn.dataset.msIdx)];
        if (chosen.lat === null || chosen.lon === null) {
          CP.toast("This location has no coordinates available.", "warn");
          return;
        }
        state.current = {
          lat: chosen.lat,
          lon: chosen.lon,
          accuracy: null,
          label: chosen.display_name || chosen.name,
          country: chosen.country || "",
          state: chosen.state || "",
          district: chosen.district || "",
          city: chosen.name,
          source: "Manually Selected Fallback",
        };
        setGpsBadge("Manual Fallback", "badge-amber");
        document.getElementById("auto-loc-source").textContent = "Manually selected fallback (unable to detect location)";
        document.getElementById("auto-loc-display").textContent = state.current.label;
        document.getElementById("auto-loc-details").textContent = `Coordinates: ${chosen.lat}, ${chosen.lon} · ${chosen.source}`;
        box.style.display = "none";
        showLocError("");
        updateMapMarkers();
        if (state.destination) calculateRoute();
      });
    });
  }

  /* ---------------- 2. Manual Destination Search & Autocomplete ---------------- */
  async function searchDestination(openDropdown = true) {
    const q = document.getElementById("auto-dest-input").value.trim();
    const box = document.getElementById("auto-dest-suggestions");
    const errBox = document.getElementById("auto-dest-error");
    const btn = document.getElementById("btn-search-dest");
    errBox.style.display = "none";

    if (q.length < 2) {
      box.style.display = "none";
      if (!openDropdown) {
        errBox.textContent = "Please enter at least 2 characters for your destination.";
        errBox.style.display = "flex";
      }
      return;
    }

    btn.disabled = true;
    btn.textContent = "Searching…";
    box.style.display = "block";
    box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs text-muted">Searching real destinations for "${CP.escapeHtml(q)}"…</span></div>`;

    try {
      const params = new URLSearchParams({ q, limit: "12" });
      if (state.current && state.current.lat !== null && state.current.lon !== null) {
        params.set("lat", String(state.current.lat));
        params.set("lon", String(state.current.lon));
      }
      const res = await CP.apiFetch(`/api/geo/destination-search?${params.toString()}`);
      if (!res.ok) {
        box.style.display = "none";
        errBox.textContent = res.data.error || "Destination search failed. Please check your connection.";
        errBox.style.display = "flex";
        return;
      }

      const list = res.data.results || [];
      state.destSuggestions = list;
      if (!list.length) {
        box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs text-muted">${CP.escapeHtml(res.data.message || `No matching real destinations found for "${q}".`)}</span></div>`;
        return;
      }

      box.innerHTML = list.map((d, idx) => {
        const dist = d.distance_km !== null && d.distance_km !== undefined ? ` · ${d.distance_km} km` : "";
        return `
          <button type="button" class="search-item" role="option" data-dest-idx="${idx}">
            <div>
              <strong>${CP.escapeHtml(d.name)}</strong>
              <small>${CP.escapeHtml(d.category)}${dist} · ${CP.escapeHtml(d.source)}<br/>${CP.escapeHtml(d.address || "")}</small>
            </div>
            <span class="badge ${d.is_registered ? "badge-teal" : "badge-amber"}" style="font-size:0.66rem;">
              ${d.is_registered ? "Indoor Map" : "Outdoor"}
            </span>
          </button>
        `;
      }).join("");

      box.querySelectorAll("[data-dest-idx]").forEach((itemBtn) => {
        itemBtn.addEventListener("click", () => {
          const chosen = state.destSuggestions[Number(itemBtn.dataset.destIdx)];
          selectDestination(chosen);
          box.style.display = "none";
        });
      });
    } finally {
      btn.disabled = false;
      btn.textContent = "Find Route";
    }
  }

  function selectDestination(dest) {
    state.destination = dest;
    document.getElementById("auto-dest-input").value = dest.name;
    document.getElementById("auto-dest-error").style.display = "none";

    const selBox = document.getElementById("auto-dest-selected");
    selBox.style.display = "flex";
    selBox.innerHTML = `
      <div>
        <strong>Selected Destination:</strong> ${CP.escapeHtml(dest.name)} (${CP.escapeHtml(dest.category)})
        <div class="text-xs text-muted">${CP.escapeHtml(dest.address || "")}</div>
      </div>
      <button type="button" class="btn btn-ghost btn-sm" id="clear-auto-dest">Change</button>
    `;
    document.getElementById("clear-auto-dest").addEventListener("click", () => {
      cancelNavigation();
      state.destination = null;
      selBox.style.display = "none";
      document.getElementById("auto-dest-input").value = "";
      document.getElementById("btn-start-outdoor-nav").disabled = true;
      if (state.map) state.map.removeMarker("user:dest");
    });

    updateMapMarkers();
    // Automatically calculate route once BOTH current location and manual destination are known!
    if (state.current && dest.lat !== null && dest.lon !== null) {
      calculateRoute();
    } else if (!state.current) {
      document.getElementById("auto-dest-error").textContent = "Please allow location access or tap Enter Manually to set your current area first.";
      document.getElementById("auto-dest-error").style.display = "flex";
    }
  }

  /* ---------------- 3. Automatic Real Route Calculation ---------------- */
  async function calculateRoute() {
    if (!state.current || !state.destination) return;
    if (state.destination.lat === null || state.destination.lon === null) {
      document.getElementById("auto-dest-error").textContent = "Selected destination has no location coordinates available for outdoor routing.";
      document.getElementById("auto-dest-error").style.display = "flex";
      return;
    }

    const panel = document.getElementById("outdoor-route-panel");
    const summary = document.getElementById("outdoor-route-summary");
    const meta = document.getElementById("outdoor-route-meta");
    const badge = document.getElementById("outdoor-route-badge");
    const stepsEl = document.getElementById("outdoor-steps-list");
    const handoff = document.getElementById("outdoor-handoff-box");
    panel.style.display = "block";
    summary.textContent = "Calculating route…";
    badge.textContent = "Routing…";

    const modeSel = document.getElementById("outdoor-travel-mode");
    const travelMode = modeSel ? modeSel.value : "auto";
    const res = await CP.apiFetch("/api/geo/route", {
      method: "POST",
      body: {
        start_lat: state.current.lat,
        start_lon: state.current.lon,
        end_lat: state.destination.lat,
        end_lon: state.destination.lon,
        destination_name: state.destination.name,
        mode: travelMode,
      },
    });

    if (!res.ok) {
      summary.textContent = "Route calculation failed";
      meta.textContent = res.data.error || "Unable to calculate route.";
      badge.className = "badge badge-danger";
      badge.textContent = "Error";
      return;
    }

    function renderOutdoorStepsAndLine(rtObj, isEstimateFlag, profileName) {
      summary.textContent = `${formatDist(rtObj.distance_m)} · ~${CP.formatDuration(rtObj.duration_s)} (${profileName === "foot" ? "Walking" : "Driving"})`;
      stepsEl.innerHTML = (rtObj.steps || []).map((st, idx) => `
        <div class="step-item" data-ostep="${idx}">
          <span class="step-badge-num">${idx + 1}</span>
          <div>${CP.escapeHtml(st.instruction)}</div>
          <span class="text-xs mono text-muted">${st.distance_m > 0 ? formatDist(st.distance_m) : ""}</span>
        </div>
      `).join("");
      if (state.map && rtObj.coordinates && rtObj.coordinates.length >= 2) {
        state.map.setPolyline("route", rtObj.coordinates, {
          color: isEstimateFlag ? "#E9A36B" : "#1F756D",
          weight: 5,
          dashed: isEstimateFlag,
        });
        state.hasRoute = true;
      }
    }

    state.route = res.data;
    const isEstimate = res.data.route_type === "outdoor_estimate";
    meta.textContent = `${res.data.source} · ${res.data.note}`;
    badge.className = `badge ${isEstimate ? "badge-amber" : "badge-teal"}`;
    badge.textContent = isEstimate ? "Direct Estimate" : "Route Ready";
    renderOutdoorStepsAndLine(res.data, isEstimate, res.data.profile);

    // Alternative routes selector + Smart Route Recommendation
    const altWrap = document.getElementById("outdoor-alt-routes");
    const alts = Array.isArray(res.data.alternatives) ? res.data.alternatives : [];
    if (altWrap) {
      if (alts.length) {
        const allOpts = [
          { label: "Recommended", distance_m: res.data.distance_m, duration_s: res.data.duration_s, coordinates: res.data.coordinates, steps: res.data.steps },
          ...alts.map((a, i) => ({ label: `Alternative ${i + 1}`, ...a })),
        ];
        const shortest = allOpts.slice().sort((a, b) => Number(a.distance_m) - Number(b.distance_m))[0];
        const diffM = Math.round(Number(allOpts[1].distance_m) - Number(allOpts[0].distance_m));
        const turnDiff = ((allOpts[1].steps || []).length) - ((allOpts[0].steps || []).length);
        const recReason = diffM > 20
          ? `Recommended route is ${formatDist(diffM)} shorter${turnDiff > 0 ? ` with ${turnDiff} fewer turn(s)` : ""}.`
          : `Comparing ${allOpts.length} routes from live routing data. Shortest: ${formatDist(shortest.distance_m)}.`;
        meta.textContent = `${res.data.source} · ${recReason} ${res.data.note || ""}`;
        altWrap.style.display = "flex";
        altWrap.className = "flex flex-wrap gap-2 mb-2";
        altWrap.innerHTML = allOpts.map((opt, idx) => `
          <button type="button" class="btn ${idx === 0 ? "btn-primary" : "btn-outline"} btn-sm" data-oalt="${idx}">
            ${CP.escapeHtml(opt.label)} · ${CP.escapeHtml(formatDist(opt.distance_m))} (${CP.escapeHtml(CP.formatDuration(opt.duration_s))}, ${(opt.steps || []).length} steps)
          </button>
        `).join("");
        altWrap.querySelectorAll("[data-oalt]").forEach((b) => {
          b.addEventListener("click", () => {
            const picked = allOpts[Number(b.dataset.oalt)];
            state.route = { ...res.data, ...picked };
            publishJourneyContext();
            altWrap.querySelectorAll("[data-oalt]").forEach((x) => {
              x.className = `btn ${x === b ? "btn-primary" : "btn-outline"} btn-sm`;
            });
            renderOutdoorStepsAndLine(picked, isEstimate, res.data.profile);
          });
        });
      } else {
        altWrap.style.display = "none";
        altWrap.innerHTML = "";
      }
    }
    publishJourneyContext();

    if (state.destination.is_registered && state.destination.building_id) {
      handoff.style.display = "block";
      handoff.innerHTML = `<a class="btn btn-primary btn-sm" href="/navigation?building_id=${state.destination.building_id}">🏢 Open Verified Indoor Floor Map for ${CP.escapeHtml(state.destination.name)} →</a>`;
    } else {
      const ob = new URLSearchParams({
        name: state.destination.name,
        city: state.destination.city || "",
        state: state.destination.state || "",
        country: state.destination.country || "",
        category: state.destination.category || "",
      });
      handoff.style.display = "block";
      handoff.innerHTML = `<div class="text-xs text-muted">No indoor floor map registered yet for this venue. <a href="/onboard?${ob.toString()}" style="font-weight:700;">Request indoor navigation →</a></div>`;
    }

    document.getElementById("btn-start-outdoor-nav").disabled = false;
    document.getElementById("btn-cancel-outdoor-nav").disabled = false;
  }

  async function handleLiveNavFix(pos) {
    if (!state.navigating || !state.route || !state.destination) return;
    const { latitude, longitude, accuracy } = pos.coords;
    const accM = Math.round(accuracy || 0);
    state.current = { ...(state.current || {}), lat: Number(latitude.toFixed(6)), lon: Number(longitude.toFixed(6)), accuracy: accM };
    updateMapMarkers();

    const badge = document.getElementById("outdoor-route-badge");
    const summary = document.getElementById("outdoor-route-summary");
    if (accM > 120) {
      if (badge) { badge.className = "badge badge-amber"; badge.textContent = `Low Signal (±${accM}m)`; }
      return;
    }

    const directDestM = haversineM(latitude, longitude, state.destination.lat, state.destination.lon);
    const prog = computePolylineProgress(latitude, longitude, state.route.coordinates);
    const remM = prog ? prog.remainingM : directDestM;
    const avgSpeed = state.route.profile === "foot" ? 1.3 : 7.5;
    const etaS = Math.max(0, Math.round(remM / avgSpeed));
    if (summary) summary.textContent = `${formatDist(remM)} left · ~${CP.formatDuration(etaS)} (${state.route.profile === "foot" ? "Walking" : "Driving"})`;
    publishJourneyContext({ remainingDistM: remM, etaSeconds: etaS });

    // Confirmed arrival detection (strict proximity + reliable accuracy)
    if (directDestM <= 30 && accM <= 50) {
      state.navigating = false;
      stopLocationWatch();
      if (badge) { badge.className = "badge badge-teal"; badge.textContent = "Destination Reached!"; }
      if (summary) summary.textContent = `Destination Reached! — ${state.destination.name}`;
      publishJourneyContext({ remainingDistM: 0, etaSeconds: 0, reached: true });
      announceKey("arrived", { dest: state.destination.name, fallback: `You have reached your destination, ${state.destination.name}.` });
      CP.toast(`Destination Reached: ${state.destination.name}`);
      return;
    }

    // Distance-based spoken milestones (each announced at most once per route)
    const totalRouteM = Number(state.route.distance_m) || 0;
    for (const th of [500, 200, 50]) {
      if (totalRouteM > th * 1.15 && remM <= th && !spokenMilestones.has(th)) {
        spokenMilestones.add(th);
        announceKey("milestone", { distance: formatDist(th), dest: state.destination.name, fallback: `Approximately ${formatDist(th)} remaining.` });
        break;
      }
    }

    // Route deviation detection & automatic recalculation (debounced, reliable GPS only)
    if (prog && prog.offRouteM > 65 && accM <= 60) {
      offRouteFixes += 1;
      const now = Date.now();
      if (offRouteFixes >= 2 && now - lastRerouteAt > 15000) {
        offRouteFixes = 0;
        lastRerouteAt = now;
        if (badge) { badge.className = "badge badge-amber"; badge.textContent = "Recalculating…"; }
        announceKey("off_route", { dest: state.destination.name, fallback: `Recalculating route to ${state.destination.name}.` });
        await calculateRoute();
        if (state.route && state.navigating) {
          spokenMilestones = new Set();
          if (badge) { badge.className = "badge badge-teal"; badge.textContent = "Navigating"; }
          announceKey("rerouted", {
            dest: state.destination.name,
            distance: formatDist(state.route.distance_m),
            duration: CP.formatDuration(state.route.duration_s),
            fallback: `Route updated: ${formatDist(state.route.distance_m)}.`,
          });
        }
      }
    } else {
      offRouteFixes = 0;
    }
  }

  function startNavigation() {
    if (!state.route || !state.current || !state.destination) {
      CP.toast("Select a destination first to calculate a route.", "warn");
      return;
    }
    state.navigating = true;
    spokenMilestones = new Set();
    offRouteFixes = 0;
    const badge = document.getElementById("outdoor-route-badge");
    badge.className = "badge badge-teal";
    badge.textContent = "Navigating";
    const first = (state.route.steps || [])[0];
    announceKey("journey_start", {
      origin: state.current.label || "your current location",
      dest: state.destination.name,
      distance: formatDist(state.route.distance_m),
      duration: CP.formatDuration(state.route.duration_s),
      first: first ? first.instruction : "",
      fallback: `Starting navigation from ${state.current.label} to ${state.destination.name}. Total distance ${formatDist(state.route.distance_m)}.`,
    });
    publishJourneyContext();
    CP.toast(`Navigation started to ${state.destination.name}.`);

    stopLocationWatch();
    if (navigator.geolocation) {
      try {
        state.watchId = navigator.geolocation.watchPosition(
          handleLiveNavFix,
          () => {
            announceKey("gps_lost", { fallback: "Location signal unavailable." });
            if (badge) { badge.className = "badge badge-amber"; badge.textContent = "Signal Lost"; }
          },
          { enableHighAccuracy: true, maximumAge: 3000, timeout: 10000 }
        );
      } catch (_) {}
    }
  }

  function cancelNavigation() {
    state.navigating = false;
    state.route = null;
    spokenMilestones = new Set();
    stopLocationWatch();
    cancelVoice();
    window.CP_ACTIVE_JOURNEY = null;
    if (state.map) state.map.removePolyline("route");
    state.hasRoute = false;
    document.getElementById("outdoor-route-panel").style.display = "none";
    document.getElementById("btn-start-outdoor-nav").disabled = true;
    document.getElementById("btn-cancel-outdoor-nav").disabled = true;
  }

  /* ---------------- 4. Nearby Hospitals & Public Buildings ---------------- */
  function clearNearbyMarkers() {
    if (!state.map) return;
    state.map.clearPrefix("nb:");
    state.map.removeCircle("nearby:radius");
    state.hasRadius = false;
  }

  async function searchNearby(overrideCategory = null, opts = {}) {
    const refresh = Boolean(opts && opts.refresh);
    const catSel = document.getElementById("nearby-cat-select");
    const radSel = document.getElementById("nearby-radius-select");
    const statusEl = document.getElementById("nearby-status-msg");
    const badge = document.getElementById("nearby-source-badge");
    const grid = document.getElementById("nearby-results-grid");
    const btn = document.getElementById("btn-find-nearby");
    const refreshBtn = document.getElementById("btn-refresh-nearby");

    if (overrideCategory) catSel.value = overrideCategory;
    if (!state.current || state.current.lat === null || state.current.lon === null) {
      statusEl.style.display = "block";
      statusEl.textContent = "Detect your current location (or choose a manual starting fallback) first to search nearby places.";
      CP.toast("Current location required for nearby search.", "warn");
      return;
    }

    const category = catSel.value;
    const radiusM = Number(radSel.value || 5000);
    btn.disabled = true;
    btn.textContent = "Searching…";
    if (refreshBtn) refreshBtn.disabled = true;
    badge.className = "badge badge-amber";
    badge.textContent = "Searching…";
    statusEl.style.display = "block";
    statusEl.textContent = `Searching nearby ${category} within ${radiusM / 1000} km…`;
    grid.innerHTML = "";
    clearNearbyMarkers();

    try {
      const params = new URLSearchParams({
        lat: String(state.current.lat),
        lon: String(state.current.lon),
        category,
        radius_m: String(radiusM),
        limit: "30",
      });
      if (refresh) params.set("refresh", "1");
      const res = await CP.apiFetch(`/api/geo/nearby?${params.toString()}`);
      if (!res.ok) {
        badge.className = "badge badge-danger";
        badge.textContent = "Search Error";
        statusEl.textContent = res.data.error || "Unable to load nearby places right now.";
        return;
      }

      const regList = (res.data.registered_buildings || []).filter((p) => Number(p.distance_m) <= radiusM);
      const extList = (res.data.nearby_places || []).filter((p) => Number(p.distance_m) <= radiusM);
      const extStatus = res.data.external_status || "";
      const isProviderErr = extStatus === "unavailable" || extStatus === "rate_limited";
      const allPlaces = [...regList, ...extList].sort((a, b) => Number(a.distance_m) - Number(b.distance_m));

      // Draw exact search radius circle around current GPS on the map
      if (state.map) {
        state.map.setCircle("nearby:radius", {
          lat: state.current.lat,
          lon: state.current.lon,
          radiusM,
          color: "#24364B",
          dashed: true,
          fillColor: "#1F756D",
          fillOpacity: 0.04,
        });
        state.hasRadius = true;
      }

      badge.className = isProviderErr ? "badge badge-danger" : (allPlaces.length ? "badge badge-teal" : "badge badge-grey");
      badge.textContent = isProviderErr ? "Unavailable" : (res.data.external_status === "cached" ? "Saved" : "Live");
      statusEl.textContent =
        `Found ${allPlaces.length} nearby place(s) within ${radiusM / 1000} km (nearest first).` +
        (res.data.message ? ` ${res.data.message}` : "");
      if (allPlaces.length) {
        announceKey("nearby", {
          count: allPlaces.length,
          category,
          name: allPlaces[0].name,
          distance: formatDist(allPlaces[0].distance_m),
          fallback: `Found ${allPlaces.length} nearby ${category}. Nearest is ${allPlaces[0].name}.`,
        });
      }

      if (!allPlaces.length) {
        if (isProviderErr) {
          grid.innerHTML = `<div class="card card-compact" style="grid-column:1/-1;text-align:center;"><strong style="color:var(--danger);">Place search temporarily unavailable</strong><p class="text-sm text-muted" style="margin:4px 0 0;">${CP.escapeHtml(res.data.message || "Please click Refresh to try again.")}</p></div>`;
        } else {
          const emptyTitle = category === "Hospitals and Clinics"
            ? "No Nearby Hospitals Found"
            : `No Nearby ${category} Found`;
          grid.innerHTML = `<div class="card card-compact" style="grid-column:1/-1;text-align:center;"><strong style="color:var(--navy);">${CP.escapeHtml(emptyTitle)}</strong><p class="text-sm text-muted" style="margin:4px 0 0;">No nearby results found within ${radiusM / 1000} km. Try a wider distance or click Refresh.</p></div>`;
        }
        if (state.map && state.hasRadius) {
          state.map.fitCircle("nearby:radius", 30);
        }
        return;
      }

      const bounds = [[state.current.lat, state.current.lon]];
      const markerByIdx = [];
      grid.innerHTML = allPlaces.map((p, idx) => {
        const isReg = Boolean(p.is_registered);
        const locMeta = [p.city, p.district, p.state].filter(Boolean).join(", ");
        const obParams = new URLSearchParams({
          name: p.name || "",
          city: p.city || "",
          state: p.state || "",
          country: p.country || "",
          category: p.category || "",
        });
        return `
          <article class="feature-card" data-nb-card="${idx}" style="padding:16px;display:flex;flex-direction:column;justify-content:space-between;gap:10px;cursor:pointer;">
            <div>
              <div class="flex flex-wrap items-center justify-between gap-2 mb-1">
                <span class="badge ${isReg ? "badge-teal" : "badge-amber"}" style="font-size:0.68rem;">${CP.escapeHtml(isReg ? "Indoor navigation available" : "Nearby place · No indoor map")}</span>
                <span class="badge badge-navy" style="font-size:0.68rem;">${CP.escapeHtml(formatDist(p.distance_m))}</span>
              </div>
              <h4 style="margin:4px 0;font-size:0.96rem;font-weight:700;color:var(--navy);">${CP.escapeHtml(p.name)}</h4>
              <div class="text-xs text-muted">${CP.escapeHtml(p.category)}${p.osm_type ? " · " + CP.escapeHtml(p.osm_type) : ""}</div>
              ${locMeta ? `<div class="text-xs" style="color:var(--teal-dark);font-weight:600;margin-top:2px;">${CP.escapeHtml(locMeta)}</div>` : ""}
              ${p.boundary_note ? `<div class="text-xs" style="color:var(--amber-dark);margin-top:2px;">⚠ ${CP.escapeHtml(p.boundary_note)}</div>` : ""}
              <div class="text-xs text-muted mt-1">${CP.escapeHtml(p.address || [p.city, p.district, p.state, p.country].filter(Boolean).join(", ") || "Address unavailable")}</div>
              ${p.address_note ? `<div class="text-xs text-muted" style="font-style:italic;margin-top:2px;">${CP.escapeHtml(p.address_note)}</div>` : ""}
              ${!isReg ? `<div class="text-xs" style="color:var(--amber-dark);margin-top:5px;">Indoor navigation is not available for this building yet.</div>` : ""}
            </div>
            <div class="flex flex-wrap gap-2">
              <button type="button" class="btn btn-primary btn-sm" style="flex:1;" data-nb-dir="${idx}">Get Directions →</button>
              ${isReg && p.building_id
                ? `<a class="btn btn-outline btn-sm" href="/navigation?building_id=${p.building_id}">Indoor Map</a>`
                : `<a class="btn btn-outline btn-sm" href="/onboard?${obParams.toString()}">Request Indoor Registration</a>`}
            </div>
          </article>
        `;
      }).join("");

      grid.querySelectorAll("[data-nb-dir]").forEach((dirBtn) => {
        dirBtn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          const chosen = allPlaces[Number(dirBtn.dataset.nbDir)];
          selectDestination({
            name: chosen.name,
            category: chosen.category,
            address: chosen.address,
            city: chosen.city || "",
            state: chosen.state || "",
            country: chosen.country || "",
            lat: chosen.lat,
            lon: chosen.lon,
            is_registered: Boolean(chosen.is_registered),
            building_id: chosen.building_id || null,
            source: chosen.source,
          });
          document.getElementById("gps-nav-card").scrollIntoView({ behavior: "smooth" });
        });
      });

      // Add individual markers onto the active outdoor map (strictly inside radius)
      if (state.map) {
        const keyByIdx = [];
        allPlaces.forEach((p, idx) => {
          if (p.lat === null || p.lon === null) return;
          bounds.push([p.lat, p.lon]);
          const popupDiv = document.createElement("div");
          popupDiv.style.fontSize = "12px";
          popupDiv.innerHTML =
            `<strong>${CP.escapeHtml(p.name)}</strong><br/>` +
            `<span>${CP.escapeHtml(p.category)} · <strong>${CP.escapeHtml(formatDist(p.distance_m))}</strong></span><br/>` +
            `<small>${CP.escapeHtml((p.address || "").slice(0, 140))}</small><br/>` +
            `<small class="mono">${CP.escapeHtml(String(p.lat))}, ${CP.escapeHtml(String(p.lon))}</small><br/>` +
            (p.boundary_note ? `<small style="color:#8A4B1A;">${CP.escapeHtml(p.boundary_note)}</small><br/>` : "") +
            `<span style="color:${p.is_registered ? "#165953" : "#8A4B1A"};font-weight:700;">${CP.escapeHtml(p.is_registered ? "Indoor navigation available" : "Indoor navigation is not available for this building yet.")}</span><br/>` +
            `<button type="button" class="btn btn-primary btn-sm" style="margin-top:6px;padding:4px 10px;font-size:11px;">Get Directions →</button>`;
          popupDiv.querySelector("button").addEventListener("click", () => {
            selectDestination({
              name: p.name,
              category: p.category,
              address: p.address,
              city: p.city || "",
              state: p.state || "",
              country: p.country || "",
              lat: p.lat,
              lon: p.lon,
              is_registered: Boolean(p.is_registered),
              building_id: p.building_id || null,
              source: p.source,
            });
          });
          const key = `nb:${idx}`;
          state.map.setMarker(key, {
            lat: p.lat,
            lon: p.lon,
            radius: 7,
            color: p.is_registered ? "#1F756D" : "#C27439",
            title: p.name,
            popupNode: popupDiv,
          });
          keyByIdx[idx] = key;
        });
        grid.querySelectorAll("[data-nb-card]").forEach((card) => {
          card.addEventListener("click", () => {
            const mkKey = keyByIdx[Number(card.dataset.nbCard)];
            if (mkKey && state.map) state.map.openPopup(mkKey);
          });
        });
        if (state.hasRadius) state.map.fitCircle("nearby:radius", 30);
        else if (bounds.length >= 2) state.map.fitBounds(bounds, 40);
      }
    } finally {
      btn.disabled = false;
      btn.textContent = "Search Nearby";
      if (refreshBtn) refreshBtn.disabled = false;
    }
  }

  function setMode(mode, opts = {}) {
    const outBtn = document.getElementById("tab-outdoor-mode");
    const inBtn = document.getElementById("tab-indoor-mode");
    const outPanel = document.getElementById("outdoor-mode-panel");
    const inPanel = document.getElementById("indoor-mode-panel");
    if (!outBtn || !inBtn || !outPanel || !inPanel) return;

    const isIndoor = mode === "indoor";
    outPanel.style.display = isIndoor ? "none" : "block";
    inPanel.style.display = isIndoor ? "block" : "none";
    outBtn.setAttribute("aria-selected", String(!isIndoor));
    inBtn.setAttribute("aria-selected", String(isIndoor));
    outBtn.className = `btn ${!isIndoor ? "btn-primary" : "btn-outline"} btn-lg nav-mode-btn`;
    inBtn.className = `btn ${isIndoor ? "btn-primary" : "btn-outline"} btn-lg nav-mode-btn`;

    // Always sync ?mode=indoor or ?mode=outdoor in the URL so refresh & back/forward preserve the selected tab!
    if (opts.updateUrl !== false) {
      try {
        const url = new URL(window.location.href);
        const targetMode = isIndoor ? "indoor" : "outdoor";
        if (url.searchParams.get("mode") !== targetMode) {
          url.searchParams.set("mode", targetMode);
          // Clear one-shot outdoor handoff params when switching back to Indoor
          if (isIndoor) {
            ["role", "start_name", "start_category", "start_address", "start_lat", "start_lon", "start_city", "start_state", "start_country", "dest_name", "dest_category", "dest_address", "dest_lat", "dest_lon", "dest_city", "dest_state", "dest_country"].forEach((k) => {
              url.searchParams.delete(k);
            });
          }
          if (opts.pushHistory) {
            window.history.pushState({ cpMode: targetMode }, "", url.toString());
          } else {
            window.history.replaceState({ cpMode: targetMode }, "", url.toString());
          }
        }
      } catch (_) {}
    }

    window.CP_ACTIVE_NAV_MODE = isIndoor ? "indoor" : "outdoor";
    try {
      sessionStorage.setItem("cp_nav_mode", window.CP_ACTIVE_NAV_MODE);
    } catch (_) {}

    if (isIndoor) {
      // Stop outdoor GPS watch cleanly so outdoor and indoor modes never mix!
      stopLocationWatch();
    } else {
      initMap();
      setTimeout(() => state.map && state.map.invalidateSize(), 120);
      if (!state.current) detectCurrentLocation();
    }

    if (typeof window.CP_ON_MODE_CHANGE === "function") {
      try { window.CP_ON_MODE_CHANGE(window.CP_ACTIVE_NAV_MODE); } catch (_) {}
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    const outTab = document.getElementById("tab-outdoor-mode");
    const inTab = document.getElementById("tab-indoor-mode");
    if (outTab && inTab) {
      outTab.addEventListener("click", () => setMode("outdoor", { pushHistory: true }));
      inTab.addEventListener("click", () => setMode("indoor", { pushHistory: true }));
    }

    window.addEventListener("popstate", () => {
      const sp = new URLSearchParams(window.location.search);
      const m = sp.get("mode") === "outdoor" ? "outdoor" : "indoor";
      setMode(m, { updateUrl: false });
    });

    initMap();

    document.getElementById("btn-refresh-gps").addEventListener("click", detectCurrentLocation);
    document.getElementById("btn-find-nearby").addEventListener("click", () => searchNearby());
    const refreshNearbyBtn = document.getElementById("btn-refresh-nearby");
    if (refreshNearbyBtn) {
      refreshNearbyBtn.addEventListener("click", () => searchNearby(null, { refresh: true }));
    }
    document.getElementById("nearby-radius-select").addEventListener("change", () => {
      if (state.current && state.current.lat !== null) searchNearby();
    });
    document.getElementById("nearby-cat-select").addEventListener("change", () => {
      if (state.current && state.current.lat !== null) searchNearby();
    });
    document.querySelectorAll(".nearby-chip").forEach((chip) => {
      chip.addEventListener("click", () => searchNearby(chip.dataset.cat));
    });
    document.getElementById("btn-toggle-manual-start").addEventListener("click", () => {
      const box = document.getElementById("manual-start-fallback");
      box.style.display = box.style.display === "none" ? "block" : "none";
    });
    document.getElementById("manual-start-input").addEventListener("input", () => {
      clearTimeout(startTimer);
      startTimer = setTimeout(searchManualStart, 300);
    });

    document.getElementById("auto-dest-form").addEventListener("submit", (e) => {
      e.preventDefault();
      searchDestination(false);
    });
    document.getElementById("auto-dest-input").addEventListener("input", () => {
      clearTimeout(destTimer);
      destTimer = setTimeout(() => searchDestination(true), 300);
    });
    document.getElementById("btn-start-outdoor-nav").addEventListener("click", startNavigation);
    const travelModeEl = document.getElementById("outdoor-travel-mode");
    if (travelModeEl) {
      travelModeEl.addEventListener("change", () => {
        if (state.current && state.destination) calculateRoute();
      });
    }
    document.getElementById("btn-cancel-outdoor-nav").addEventListener("click", () => {
      cancelNavigation();
      CP.toast("Navigation cancelled.", "warn");
    });

    // Click outside closes suggestions cleanly
    document.addEventListener("click", (e) => {
      if (!e.target.closest("#auto-dest-form")) {
        document.getElementById("auto-dest-suggestions").style.display = "none";
      }
      if (!e.target.closest("#manual-start-fallback")) {
        document.getElementById("manual-start-suggestions").style.display = "none";
      }
    });

    window.addEventListener("pagehide", stopLocationWatch);

    // Check if user confirmed a Starting Location OR Destination on /buildings (URL params or fresh sessionStorage handoff)
    const qp = new URLSearchParams(window.location.search);
    let preselectedStart = null;
    let preselectedDest = null;

    if (qp.get("start_lat") && qp.get("start_lon") && qp.get("start_name")) {
      preselectedStart = {
        name: qp.get("start_name"),
        category: qp.get("start_category") || "Place",
        address: qp.get("start_address") || "",
        city: qp.get("start_city") || "",
        state: qp.get("start_state") || "",
        country: qp.get("start_country") || "",
        lat: Number(qp.get("start_lat")),
        lon: Number(qp.get("start_lon")),
        source: "Selected Starting Location",
      };
      try { sessionStorage.removeItem("cp_selected_location"); } catch (_) {}
    }
    if (qp.get("dest_lat") && qp.get("dest_lon") && qp.get("dest_name")) {
      preselectedDest = {
        name: qp.get("dest_name"),
        category: qp.get("dest_category") || "Place",
        address: qp.get("dest_address") || "",
        city: qp.get("dest_city") || "",
        state: qp.get("dest_state") || "",
        country: qp.get("dest_country") || "",
        lat: Number(qp.get("dest_lat")),
        lon: Number(qp.get("dest_lon")),
        is_registered: Boolean(qp.get("building_id")),
        building_id: qp.get("building_id") ? Number(qp.get("building_id")) : null,
        source: "Selected Destination",
      };
      try {
        sessionStorage.removeItem("cp_selected_location");
        sessionStorage.removeItem("cp_selected_destination");
      } catch (_) {}
    }
    if (!preselectedStart && !preselectedDest) {
      try {
        const raw = sessionStorage.getItem("cp_selected_location") || sessionStorage.getItem("cp_selected_destination");
        if (raw) {
          const parsed = JSON.parse(raw);
          const fresh = !parsed.timestamp || (Date.now() - Number(parsed.timestamp)) < 30 * 60 * 1000;
          if (parsed.confirmed && fresh && parsed.lat !== null && parsed.lon !== null && parsed.name) {
            if (parsed.role === "start") preselectedStart = parsed;
            else preselectedDest = parsed;
          }
          sessionStorage.removeItem("cp_selected_location");
          sessionStorage.removeItem("cp_selected_destination");
        }
      } catch (_) {}
    }

    // Indoor Navigation is now the primary default mode!
    // Open Outdoor only when explicitly requested via ?mode=outdoor or a confirmed /buildings location handoff.
    const navInit = window.CP_NAV_INIT || {};
    const forceOutdoor = Boolean(preselectedStart || preselectedDest || qp.get("mode") === "outdoor");
    if (!forceOutdoor) {
      setMode("indoor");
    } else if (preselectedStart) {
      // Set confirmed Starting Location without triggering auto-GPS overwrite
      state.current = {
        lat: Number(preselectedStart.lat),
        lon: Number(preselectedStart.lon),
        accuracy: null,
        label: preselectedStart.address ? `${preselectedStart.name} — ${preselectedStart.address}` : preselectedStart.name,
        country: preselectedStart.country || "",
        state: preselectedStart.state || "",
        district: preselectedStart.district || "",
        city: preselectedStart.city || preselectedStart.name,
        source: "Selected Starting Location",
      };
      setMode("outdoor");
      setGpsBadge("Starting Location Set", "badge-teal");
      document.getElementById("auto-loc-source").textContent = "Selected from Locations page";
      document.getElementById("auto-loc-display").textContent = preselectedStart.name;
      document.getElementById("auto-loc-details").textContent =
        [preselectedStart.address, `Coordinates: ${preselectedStart.lat}, ${preselectedStart.lon}`].filter(Boolean).join(" · ");
      showLocError("");
      updateMapMarkers();
      if (state.map) state.map.invalidateSize();
      CP.toast(`Starting Location ready: ${preselectedStart.name}`);
    } else {
      setMode("outdoor");
    }
    void navInit;
    if (preselectedDest) {
      selectDestination(preselectedDest);
      const destInput = document.getElementById("auto-dest-input");
      if (destInput) destInput.value = preselectedDest.name;
      CP.toast(`Destination ready: ${preselectedDest.name}`);
    }
  });
})();
