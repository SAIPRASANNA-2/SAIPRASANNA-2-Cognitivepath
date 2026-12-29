/* CognitivePath Global Location Autocomplete & Separated Building Discovery */
(function () {
  const initParams = new URLSearchParams(window.location.search);
  const requestedRole = ["start", "destination"].includes((initParams.get("role") || "").toLowerCase())
    ? initParams.get("role").toLowerCase()
    : "";
  const returnToDashboard = initParams.get("return_to") === "dashboard";

  const state = {
    lat: null,
    lon: null,
    selectedLocation: null, // { name, location_type, district, state, country, lat, lon, source }
    selectedPlace: null,    // { name, category, address, city, district, state, country, lat, lon, ... }
    selectedRole: "",       // "" | "start" | "destination" (explicit user choice required)
    geoPage: 1,
    geoResults: [],
    distResults: [],
    bldgSuggestions: [],
    searching: false,
    map: null,
    mapReadyPromise: null,
    centerMarker: null,
    radiusCircle: null,
    resultMarkers: [],
  };

  async function ensureMap() {
    const sec = document.getElementById("dir-map-section");
    const el = document.getElementById("dir-map");
    if (!sec || !el || !window.CP_MAP) return null;
    sec.style.display = "block";
    if (!state.map) {
      if (!state.mapReadyPromise) {
        state.mapReadyPromise = window.CP_MAP.create("dir-map", { center: [20.5937, 78.9629], zoom: 5 });
      }
      state.map = await state.mapReadyPromise;
    }
    if (state.map) state.map.invalidateSize();
    return state.map;
  }

  function clearMapResults() {
    if (!state.map) return;
    state.map.clearPrefix("center:");
    state.map.clearPrefix("reg:");
    state.map.clearPrefix("ext:");
    state.map.removeCircle("radius");
    state.resultMarkers = [];
    state.centerMarker = null;
    state.radiusCircle = null;
  }

  let distTimer = null;
  let locTimer = null;
  let bldgTimer = null;

  function formatDist(m) {
    if (m === null || m === undefined) return "No coordinates";
    return m >= 1000 ? `${(m / 1000).toFixed(2)} km away` : `${m} m away`;
  }

  function showError(msg) {
    const el = document.getElementById("dir-error-banner");
    if (!el) return;
    if (msg) {
      el.textContent = msg;
      el.style.display = "flex";
    } else {
      el.style.display = "none";
      el.textContent = "";
    }
  }

  function closeAllDropdowns(exceptId = "") {
    ["district-suggestions", "geo-suggestions", "bldg-suggestions"].forEach((id) => {
      if (id === exceptId) return;
      const el = document.getElementById(id);
      if (el) el.style.display = "none";
    });
  }

  async function loadCountriesAndCategories() {
    const [cRes, catRes] = await Promise.all([
      CP.apiFetch("/api/locations/countries"),
      CP.apiFetch("/api/categories"),
    ]);

    if (cRes.ok) {
      document.getElementById("dir-country").innerHTML = `<option value="">All Countries</option>` +
        (cRes.data.countries || []).map(
          (c) => `<option value="${CP.escapeHtml(c.name)}">${CP.escapeHtml(c.name)}</option>`
        ).join("");
    } else {
      showError(cRes.data.error || "Unable to load countries from the server.");
    }

    if (catRes.ok) {
      document.getElementById("dir-category").innerHTML = `<option value="">All Building Categories</option>` +
        (catRes.data.categories || []).map(
          (bc) => `<option value="${CP.escapeHtml(bc.name)}">${CP.escapeHtml(bc.name)}${bc.building_count ? " (" + bc.building_count + ")" : ""}</option>`
        ).join("");
    }
    await loadStatesForCountry("");
  }

  async function loadStatesForCountry(country) {
    const qs = country ? `?country=${encodeURIComponent(country)}` : "";
    const res = await CP.apiFetch(`/api/locations/states${qs}`);
    if (!res.ok) return;
    document.getElementById("dir-state").innerHTML = `<option value="">All States &amp; Regions</option>` +
      (res.data.states || []).map(
        (s) => `<option value="${CP.escapeHtml(s.name)}">${CP.escapeHtml(s.name)}${country ? "" : " (" + CP.escapeHtml(s.country_name) + ")"}</option>`
      ).join("");
  }

  /* ---------------- District Autocomplete ("Viru" -> Virudhunagar) ---------------- */
  async function searchDistricts() {
    const q = document.getElementById("dir-district").value.trim();
    const box = document.getElementById("district-suggestions");
    if (q.length < 2) {
      box.style.display = "none";
      return;
    }

    closeAllDropdowns("district-suggestions");
    box.style.display = "block";
    box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs text-muted">Searching districts matching "${CP.escapeHtml(q)}"…</span></div>`;

    const params = new URLSearchParams({ q, type: "District", limit: "10" });
    const country = document.getElementById("dir-country").value;
    const st = document.getElementById("dir-state").value;
    if (country) params.set("country", country);
    if (st) params.set("state", st);

    const res = await CP.apiFetch(`/api/geo/search?${params.toString()}`);
    if (!res.ok) {
      box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs" style="color:var(--danger);">${CP.escapeHtml(res.data.error || "District search failed.")}</span></div>`;
      return;
    }

    state.distResults = res.data.results || [];
    if (!state.distResults.length) {
      const msg = res.data.message || `No district suggestions found for "${q}".`;
      box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs text-muted">${CP.escapeHtml(msg)}</span></div>`;
      return;
    }

    box.innerHTML = state.distResults.map((d, idx) => {
      const parent = [d.state, d.country].filter((p) => p && p.toLowerCase() !== (d.name || "").toLowerCase()).join(", ");
    return `
      <button type="button" class="search-item" role="option" data-dist-idx="${idx}">
        <div>
          <strong>${CP.escapeHtml(d.name)}</strong>
          <span class="badge badge-grey" style="margin-left:6px;padding:2px 8px;font-size:0.68rem;">${CP.escapeHtml(d.location_type)}</span>
          <small>${CP.escapeHtml(parent || d.display_name)}</small>
        </div>
        <span class="badge badge-navy" style="font-size:0.68rem;">Select</span>
      </button>
    `;
    }).join("");

    box.querySelectorAll("[data-dist-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const chosen = state.distResults[Number(btn.dataset.distIdx)];
        document.getElementById("dir-district").value = chosen.name;
        if (chosen.country) {
          const cSel = document.getElementById("dir-country");
          if ([...cSel.options].some((o) => o.value.toLowerCase() === chosen.country.toLowerCase())) {
            cSel.value = [...cSel.options].find((o) => o.value.toLowerCase() === chosen.country.toLowerCase()).value;
          }
        }
        if (chosen.state) {
          const sSel = document.getElementById("dir-state");
          const matchOpt = [...sSel.options].find((o) => o.value.toLowerCase() === chosen.state.toLowerCase());
          if (matchOpt) sSel.value = matchOpt.value;
        }
        box.style.display = "none";
        CP.toast(`District selected: ${chosen.name}`);
      });
    });
  }

  /* ---------------- Village / Town / City Autocomplete ("Krish" -> Krishnankoil) ---------------- */
  async function searchLocations(page = 1, append = false) {
    const q = document.getElementById("dir-city").value.trim();
    const box = document.getElementById("geo-suggestions");
    const meta = document.getElementById("geo-meta-msg");
    const btn = document.getElementById("geo-search-btn");
    if (q.length < 2) {
      box.style.display = "none";
      meta.style.display = "none";
      return;
    }

    state.geoPage = page;
    closeAllDropdowns("geo-suggestions");
    if (!append) {
      box.style.display = "block";
      box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs text-muted">Searching locations matching "${CP.escapeHtml(q)}"…</span></div>`;
    }
    btn.disabled = true;
    btn.textContent = "Searching…";

    try {
      const params = new URLSearchParams({ q, page: String(page), limit: "12" });
      const country = document.getElementById("dir-country").value;
      const st = document.getElementById("dir-state").value;
      const district = document.getElementById("dir-district").value.trim();
      const lt = document.getElementById("dir-loc-type").value;
      if (country) params.set("country", country);
      if (st) params.set("state", st);
      if (district) params.set("district", district);
      if (lt) params.set("type", lt);

      const res = await CP.apiFetch(`/api/geo/search?${params.toString()}`);
      if (!res.ok) {
        box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs" style="color:var(--danger);">${CP.escapeHtml(res.data.error || "Location search failed.")}</span></div>`;
        meta.style.display = "block";
        meta.textContent = res.data.error || "Unable to reach location search API.";
        return;
      }

      const items = res.data.results || [];
      state.geoResults = append ? state.geoResults.concat(items) : items;

      meta.style.display = "block";
      const statusDesc =
        res.data.external_status === "ok" ? "Live results" :
        res.data.external_status === "cached" ? "Saved results" :
        res.data.external_status === "rate_limited" ? "Service busy — showing saved locations" :
        res.data.external_status === "unavailable" ? "Live lookup unavailable — showing saved locations" :
        "Saved locations";
      meta.textContent =
        `Found ${res.data.total_found || state.geoResults.length} location match(es) · ${statusDesc}` +
        (res.data.message ? ` · ${res.data.message}` : "");

      if (!state.geoResults.length) {
        box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs text-muted">No matching locations for "${CP.escapeHtml(q)}". You can still click "Search Buildings".</span></div>`;
        return;
      }

      let html = state.geoResults.map((loc, idx) => {
        const parent = [loc.district, loc.state, loc.country]
          .filter((p) => p && p.toLowerCase() !== (loc.name || "").toLowerCase())
          .join(", ");
        return `
          <button type="button" class="search-item" role="option" data-geo-idx="${idx}">
            <div>
              <strong>${CP.escapeHtml(loc.name)}</strong>
              <span class="badge badge-grey" style="margin-left:6px;padding:2px 8px;font-size:0.68rem;">${CP.escapeHtml(loc.location_type)}</span>
              <small>${CP.escapeHtml(parent || loc.display_name)}</small>
            </div>
            <span class="badge badge-navy" style="font-size:0.68rem;">Select</span>
          </button>
        `;
      }).join("");

      if (res.data.has_more) {
        html += `<button type="button" class="search-item" id="geo-load-more" style="justify-content:center;font-weight:700;color:var(--teal);">Load more locations…</button>`;
      }
      box.innerHTML = html;

      box.querySelectorAll("[data-geo-idx]").forEach((itemBtn) => {
        itemBtn.addEventListener("click", () => {
          const chosen = state.geoResults[Number(itemBtn.dataset.geoIdx)];
          selectLocation(chosen);
          box.style.display = "none";
        });
      });
      const moreBtn = document.getElementById("geo-load-more");
      if (moreBtn) {
        moreBtn.addEventListener("click", (e) => {
          e.stopPropagation();
          searchLocations(state.geoPage + 1, true);
        });
      }
    } finally {
      btn.disabled = false;
      btn.textContent = "Find Location";
    }
  }

  function selectLocation(loc) {
    state.selectedLocation = loc;
    document.getElementById("dir-city").value = loc.name;
    if (loc.district && !document.getElementById("dir-district").value.trim()) {
      document.getElementById("dir-district").value = loc.district;
    }
    const card = document.getElementById("selected-loc-card");
    const parent = [loc.district, loc.state, loc.country].filter(Boolean).join(", ");
    const coords = loc.lat !== null && loc.lon !== null ? ` · (${loc.lat}, ${loc.lon})` : "";
    card.style.display = "flex";
    card.innerHTML = `
      <div>
        <span class="badge badge-navy" style="margin-right:6px;">Selected</span>
        <strong>${CP.escapeHtml(loc.name)}</strong> (${CP.escapeHtml(loc.location_type)})${parent ? " · " + CP.escapeHtml(parent) : ""}${coords}
      </div>
      <button type="button" class="btn btn-ghost btn-sm" id="clear-selected-loc">Clear</button>
    `;
    document.getElementById("clear-selected-loc").addEventListener("click", () => {
      state.selectedLocation = null;
      card.style.display = "none";
      document.getElementById("dir-city").value = "";
      loadBuildings();
    });
    loadBuildings();
  }

  /* ---------------- Building Name Autocomplete ("Kalasalingam") ---------------- */
  async function suggestBuildings() {
    const q = document.getElementById("dir-search").value.trim();
    const box = document.getElementById("bldg-suggestions");
    if (q.length < 3) {
      box.style.display = "none";
      return;
    }

    closeAllDropdowns("bldg-suggestions");
    box.style.display = "block";
    box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs text-muted">Searching real buildings matching "${CP.escapeHtml(q)}"…</span></div>`;

    const sel = state.selectedLocation;
    const params = new URLSearchParams({ q });
    const city = sel ? sel.name : document.getElementById("dir-city").value.trim();
    const district = (sel && sel.district) || document.getElementById("dir-district").value.trim();
    const st = (sel && sel.state) || document.getElementById("dir-state").value;
    const country = (sel && sel.country) || document.getElementById("dir-country").value;
    const category = document.getElementById("dir-category").value;
    if (city) params.set("city", city);
    if (district) params.set("district", district);
    if (st) params.set("state", st);
    if (country) params.set("country", country);
    if (category) params.set("category", category);
    if (sel && sel.lat !== null && sel.lon !== null) {
      params.set("lat", String(sel.lat));
      params.set("lon", String(sel.lon));
    }

    const res = await CP.apiFetch(`/api/geo/buildings/suggest?${params.toString()}`);
    if (!res.ok) {
      box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs" style="color:var(--danger);">${CP.escapeHtml(res.data.error || "Building autocomplete failed.")}</span></div>`;
      return;
    }

    const list = res.data.suggestions || [];
    state.bldgSuggestions = list;
    if (!list.length) {
      const msg = res.data.external_message || `No quick suggestions found for "${q}". Click "Search Buildings" to search all sources.`;
      box.innerHTML = `<div class="search-item" style="cursor:default;"><span class="text-xs text-muted">${CP.escapeHtml(msg)}</span></div>`;
      return;
    }

    box.innerHTML = list.map((s, idx) => `
      <button type="button" class="search-item" data-bsug-idx="${idx}" role="option">
        <div>
          <strong>${CP.escapeHtml(s.name)}</strong>
          <small>${CP.escapeHtml(s.category)}${s.address ? " · " + CP.escapeHtml(s.address.slice(0, 75)) : ""}</small>
        </div>
        <span class="badge badge-navy" style="font-size:0.68rem;">Select</span>
      </button>
    `).join("");
    box.querySelectorAll("[data-bsug-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const chosen = state.bldgSuggestions[Number(btn.dataset.bsugIdx)];
        document.getElementById("dir-search").value = chosen.name;
        box.style.display = "none";
        loadBuildings();
      });
    });
  }

  /* ---------------- Nearby Places Search (Outdoor Page) ---------------- */
  async function loadBuildings(opts = {}) {
    const refresh = Boolean(opts && opts.refresh);
    closeAllDropdowns();
    showError("");
    const searchBtn = document.getElementById("dir-discover-btn");
    const refreshBtn = document.getElementById("dir-refresh-btn");
    const summary = document.getElementById("dir-summary");
    const extSection = document.getElementById("ext-section");
    const extGrid = document.getElementById("ext-grid");
    const extNote = document.getElementById("ext-note");

    const q = document.getElementById("dir-search").value.trim();
    const countryEl = document.getElementById("dir-country").value;
    const stateEl = document.getElementById("dir-state").value;
    const districtEl = document.getElementById("dir-district").value.trim();
    const cityText = document.getElementById("dir-city").value.trim();
    const category = document.getElementById("dir-category").value;

    const sel = state.selectedLocation;
    const city = sel ? sel.name : cityText;
    const district = (sel && sel.district) || districtEl;
    const st = (sel && sel.state) || stateEl;
    const country = (sel && sel.country) || countryEl;
    const lat = (sel && sel.lat !== null) ? sel.lat : state.lat;
    const lon = (sel && sel.lon !== null) ? sel.lon : state.lon;

    const radiusRaw = Number(document.getElementById("dir-radius").value || 10000);
    const effectiveRadiusM = radiusRaw <= 0 ? 20000 : radiusRaw;
    const radiusLabel = radiusRaw <= 0 ? "entire locality (~20 km)" : `${radiusRaw / 1000} km`;

    if (!(sel || q || city || district || category || (lat !== null && lon !== null))) {
      extSection.style.display = "none";
      if (summary) summary.textContent = "";
      return;
    }

    searchBtn.disabled = true;
    searchBtn.textContent = "Searching…";
    if (refreshBtn) refreshBtn.disabled = true;
    extSection.style.display = "block";
    extNote.style.display = "none";
    if (summary) summary.textContent = "Searching…";
    extGrid.innerHTML = `<p class="text-sm text-muted" style="grid-column:1/-1;">Searching for ${CP.escapeHtml(category || "nearby places")} (${CP.escapeHtml(radiusLabel)})…</p>`;

    try {
      const extParams = new URLSearchParams();
      if (q) extParams.set("q", q);
      if (city) extParams.set("city", city);
      if (district) extParams.set("district", district);
      if (st) extParams.set("state", st);
      if (country) extParams.set("country", country);
      if (category) extParams.set("category", category);
      extParams.set("radius_m", String(radiusRaw));
      if (refresh) extParams.set("refresh", "1");
      if (lat !== null && lon !== null) {
        extParams.set("lat", String(lat));
        extParams.set("lon", String(lon));
      }

      const extRes = await CP.apiFetch(`/api/geo/buildings?${extParams.toString()}`);
      if (!extRes.ok) {
        if (summary) summary.textContent = "Search failed";
        extNote.style.display = "flex";
        extNote.className = "alert alert-error text-xs mb-3";
        extNote.textContent = "Unable to search nearby places right now. Please try again.";
        extGrid.innerHTML = "";
        return;
      }

      const dList = extRes.data.discovered_buildings || [];
      const extStatus = extRes.data.external_status || "";
      const isProviderErr = extStatus === "unavailable" || extStatus === "rate_limited";
      const rc = extRes.data.resolved_coords || (lat !== null && lon !== null ? { lat, lon } : null);
      if (summary) {
        summary.textContent = isProviderErr
          ? "Temporarily unavailable"
          : `${dList.length} place${dList.length === 1 ? "" : "s"} found`;
      }
      if (extRes.data.external_message) {
        extNote.style.display = "flex";
        extNote.className = `alert ${isProviderErr ? "alert-error" : "alert-warn"} text-xs mb-3`;
        extNote.textContent = extRes.data.external_message;
      } else {
        extNote.style.display = "none";
      }

      // Keep interactive map centered and populated with matching place markers
      const map = (rc || dList.length) ? await ensureMap() : null;
      state._lastPlaces = dList;
      state._lastCity = city;
      state._lastDistrict = district;
      if (map) {
        clearMapResults();
        const bounds = [];
        if (rc && rc.lat !== null && rc.lon !== null) {
          bounds.push([Number(rc.lat), Number(rc.lon)]);
          map.setMarker("center:gps", {
            lat: rc.lat,
            lon: rc.lon,
            radius: 8,
            color: "#24364B",
            strokeColor: "#FFFFFF",
            strokeWeight: 3,
            fillOpacity: 1,
            title: "Search Centre",
            popupHtml: `<strong>Search Centre</strong><br/>${CP.escapeHtml(city || district || "Current Location")}<br/><small>${rc.lat}, ${rc.lon}</small>`,
          });
          state.centerMarker = "center:gps";
          map.setCircle("radius", {
            lat: rc.lat,
            lon: rc.lon,
            radiusM: effectiveRadiusM,
            color: "#24364B",
            dashed: true,
            fillColor: "#1F756D",
            fillOpacity: 0.04,
          });
          state.radiusCircle = "radius";
        }
        const extKeys = [];
        dList.forEach((d, idx) => {
          if (d.lat === null || d.lon === null || d.lat === undefined) return;
          bounds.push([Number(d.lat), Number(d.lon)]);
          const distStr = d.distance_km !== null && d.distance_km !== undefined ? `${d.distance_km} km` : "N/A";
          const key = `ext:${idx}`;
          const popupEl = document.createElement("div");
          popupEl.style.fontSize = "12px";
          popupEl.innerHTML =
            `<strong>${CP.escapeHtml(d.name)}</strong><br/>` +
            `<span>${CP.escapeHtml(d.category)} · <strong>${CP.escapeHtml(distStr)}</strong></span><br/>` +
            `<small>${CP.escapeHtml(d.address || [d.city, d.district, d.state].filter(Boolean).join(", "))}</small><br/>` +
            `<button type="button" class="btn btn-primary btn-sm" style="margin-top:6px;padding:4px 10px;font-size:11px;">SELECT</button>`;
          popupEl.querySelector("button").addEventListener("click", () => selectPlace(idx));
          map.setMarker(key, {
            lat: d.lat,
            lon: d.lon,
            radius: 7,
            color: "#C27439",
            title: d.name,
            popupNode: popupEl,
          });
          extKeys[idx] = key;
          state.resultMarkers.push(key);
        });
        if (state.radiusCircle) map.fitCircle("radius", 25);
        else if (bounds.length) map.fitBounds(bounds, 35);

        const legendEl = document.getElementById("dir-map-legend");
        if (legendEl) {
          legendEl.textContent = "Navy: Search Centre · Amber: Nearby Place";
        }
        state._lastExtMarkers = extKeys;
      }

      if (!dList.length) {
        extGrid.innerHTML = isProviderErr
          ? `<p class="text-sm" style="grid-column:1/-1;color:var(--danger);">Live place search is temporarily unavailable. Please click Refresh to try again.</p>`
          : `<p class="text-sm text-muted" style="grid-column:1/-1;">No matching ${CP.escapeHtml(category || "places")} found within ${CP.escapeHtml(radiusLabel)}. Try expanding the radius or clicking Refresh.</p>`;
      } else {
        extGrid.innerHTML = dList.map((d, idx) => {
          const aliasText = (d.aliases && d.aliases.length) ? `Also known as: ${d.aliases.join(", ")}` : "";
          const distText = d.distance_m !== null && d.distance_m !== undefined
            ? (d.distance_m >= 1000 ? `${(d.distance_m / 1000).toFixed(2)} km` : `${Math.round(d.distance_m)} m`)
            : (d.distance_km !== null && d.distance_km !== undefined ? `${d.distance_km} km` : "—");
          const coordStr = (d.lat !== null && d.lon !== null && d.lat !== undefined) ? `${d.lat}, ${d.lon}` : "Unavailable";
          const isSelected = Boolean(
            state.selectedPlace &&
            state.selectedPlace.name === d.name &&
            String(state.selectedPlace.lat) === String(d.lat) &&
            String(state.selectedPlace.lon) === String(d.lon)
          );
          return `
            <article class="feature-card${isSelected ? " selected-place-card" : ""}" data-ext-card="${idx}" style="display:flex;flex-direction:column;justify-content:space-between;gap:12px;cursor:pointer;${isSelected ? "border:2px solid var(--pink);box-shadow:0 0 0 3px rgba(213,43,117,0.22);" : ""}">
              <div>
                <div class="flex flex-wrap items-center justify-between gap-2 mb-2">
                  <span class="badge badge-teal">${CP.escapeHtml(d.osm_type || d.category || "Place")}</span>
                  <span class="badge badge-navy">${CP.escapeHtml(distText)}</span>
                </div>
                <h3 style="margin:0 0 4px;font-size:1.02rem;font-weight:700;color:var(--navy);">${CP.escapeHtml(d.name)}</h3>
                <div class="text-xs" style="color:var(--teal-dark);font-weight:600;">${CP.escapeHtml(d.category)}</div>
                ${aliasText ? `<div class="text-xs" style="color:var(--teal-dark);margin-top:2px;">${CP.escapeHtml(aliasText)}</div>` : ""}
                <div class="text-xs text-muted mt-1"><strong>Address:</strong> ${CP.escapeHtml(d.address || [d.city, d.district, d.state, d.country].filter(Boolean).join(", ") || "Address details not listed")}</div>
                ${d.address_note ? `<div class="text-xs text-muted" style="font-style:italic;">${CP.escapeHtml(d.address_note)}</div>` : ""}
                <div class="text-xs text-muted mt-1"><strong>Locality:</strong> ${CP.escapeHtml(d.city || city || "—")} · <strong>District:</strong> ${CP.escapeHtml(d.district || district || "—")}</div>
                <div class="text-xs mono text-muted mt-1"><strong>Coords:</strong> ${CP.escapeHtml(coordStr)}</div>
              </div>
              <div class="flex flex-wrap gap-2">
                <button type="button" class="btn ${isSelected ? "btn-navy" : "btn-primary"} btn-sm" style="flex:1;" data-select-place="${idx}" aria-pressed="${isSelected ? "true" : "false"}">${isSelected ? "✓ SELECTED" : "SELECT"}</button>
                <button type="button" class="btn btn-outline btn-sm" data-view-map="${idx}">Show on Map</button>
              </div>
            </article>
          `;
        }).join("");
        extGrid.querySelectorAll("[data-select-place]").forEach((btn) => {
          btn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            selectPlace(Number(btn.dataset.selectPlace));
          });
        });
        extGrid.querySelectorAll("[data-view-map]").forEach((btn) => {
          btn.addEventListener("click", (ev) => {
            ev.stopPropagation();
            const mkKey = (state._lastExtMarkers || [])[Number(btn.dataset.viewMap)];
            if (mkKey && state.map) {
              document.getElementById("dir-map-section").scrollIntoView({ behavior: "smooth", block: "center" });
              state.map.openPopup(mkKey);
            }
          });
        });
        extGrid.querySelectorAll("[data-ext-card]").forEach((card) => {
          card.addEventListener("click", () => {
            selectPlace(Number(card.dataset.extCard));
          });
        });
      }
    } finally {
      searchBtn.disabled = false;
      searchBtn.textContent = "Search Places";
      if (refreshBtn) refreshBtn.disabled = false;
    }
  }

  function selectPlace(idx) {
    const list = state._lastPlaces || [];
    const p = list[idx];
    if (!p) return;
    const lat = p.lat !== null && p.lat !== undefined ? Number(p.lat) : null;
    const lon = p.lon !== null && p.lon !== undefined ? Number(p.lon) : null;
    const addr = p.address || [p.city || state._lastCity, p.district || state._lastDistrict, p.state, p.country].filter(Boolean).join(", ") || "Address details not listed";

    state.selectedPlace = {
      name: p.name || "Selected Location",
      category: p.category || "Place",
      address: addr,
      city: p.city || state._lastCity || "",
      district: p.district || state._lastDistrict || "",
      state: p.state || "",
      country: p.country || "",
      lat,
      lon,
      distance_m: p.distance_m ?? null,
      is_registered: Boolean(p.is_registered),
      building_id: p.building_id || null,
      source: p.source || "External Place",
      timestamp: Date.now(),
    };

    try {
      sessionStorage.setItem("cp_selected_location", JSON.stringify({ ...state.selectedPlace, role: "", confirmed: false }));
    } catch (_) {}

    // Pre-select requested role when opened from Dashboard Starting Location / Destination card
    state.selectedRole = requestedRole || "";
    updateRoleButtons();

    // Highlight selected card and update button labels cleanly
    const grid = document.getElementById("ext-grid");
    grid.querySelectorAll("[data-ext-card]").forEach((card) => {
      const cIdx = Number(card.dataset.extCard);
      const active = cIdx === idx;
      card.style.border = active ? "2px solid var(--pink)" : "";
      card.style.boxShadow = active ? "0 0 0 3px rgba(213,43,117,0.22)" : "";
      const selBtn = card.querySelector("[data-select-place]");
      if (selBtn) {
        selBtn.className = `btn ${active ? "btn-navy" : "btn-primary"} btn-sm`;
        selBtn.textContent = active ? "✓ SELECTED" : "SELECT";
        selBtn.setAttribute("aria-pressed", active ? "true" : "false");
      }
    });

    // Show confirmation panel with full details
    const panel = document.getElementById("selected-place-panel");
    document.getElementById("selected-place-category").textContent = state.selectedPlace.category;
    document.getElementById("selected-place-title").textContent = state.selectedPlace.name;
    document.getElementById("selected-place-address").textContent = state.selectedPlace.address;
    const distPart = p.distance_m !== null && p.distance_m !== undefined
      ? (p.distance_m >= 1000 ? `${(p.distance_m / 1000).toFixed(2)} km away` : `${Math.round(p.distance_m)} m away`)
      : "";
    const metaParts = [
      state.selectedPlace.city ? `Locality: ${state.selectedPlace.city}` : "",
      state.selectedPlace.district ? `District: ${state.selectedPlace.district}` : "",
      distPart,
    ].filter(Boolean);
    document.getElementById("selected-place-meta").textContent = metaParts.join(" · ");
    document.getElementById("selected-place-coords").textContent =
      lat !== null && lon !== null ? `Coordinates: ${lat}, ${lon}` : "Coordinates: Unavailable";
    updateConfirmButtonState();
    panel.style.display = "block";
    panel.scrollIntoView({ behavior: "smooth", block: "nearest" });
    CP.toast(`Selected: ${state.selectedPlace.name}. Choose Starting Location or Destination.`);
  }

  function updateRoleButtons() {
    const startBtn = document.getElementById("role-start-btn");
    const destBtn = document.getElementById("role-dest-btn");
    const hint = document.getElementById("selected-role-hint");
    if (startBtn) {
      const active = state.selectedRole === "start";
      startBtn.className = `btn ${active ? "btn-primary" : "btn-outline"} btn-sm`;
      startBtn.setAttribute("aria-pressed", active ? "true" : "false");
    }
    if (destBtn) {
      const active = state.selectedRole === "destination";
      destBtn.className = `btn ${active ? "btn-primary" : "btn-outline"} btn-sm`;
      destBtn.setAttribute("aria-pressed", active ? "true" : "false");
    }
    if (hint) {
      if (state.selectedRole === "start") {
        hint.textContent = "This location will be set as your Starting Location when you confirm.";
      } else if (state.selectedRole === "destination") {
        hint.textContent = "This location will be set as your Destination when you confirm.";
      } else {
        hint.textContent = "Choose Starting Location or Destination to continue.";
      }
    }
    updateConfirmButtonState();
  }

  function updateConfirmButtonState() {
    const confirmBtn = document.getElementById("confirm-place-btn");
    if (!confirmBtn) return;
    const hasCoords = Boolean(state.selectedPlace && state.selectedPlace.lat !== null && state.selectedPlace.lon !== null);
    confirmBtn.disabled = !(hasCoords && (state.selectedRole === "start" || state.selectedRole === "destination"));
  }

  function clearSelectedPlace() {
    state.selectedPlace = null;
    state.selectedRole = "";
    try {
      sessionStorage.removeItem("cp_selected_location");
      sessionStorage.removeItem("cp_selected_destination");
    } catch (_) {}
    updateRoleButtons();
    const panel = document.getElementById("selected-place-panel");
    if (panel) panel.style.display = "none";
    document.getElementById("ext-grid").querySelectorAll("[data-ext-card]").forEach((card) => {
      card.style.border = "";
      card.style.boxShadow = "";
      const selBtn = card.querySelector("[data-select-place]");
      if (selBtn) {
        selBtn.className = "btn btn-primary btn-sm";
        selBtn.textContent = "SELECT";
        selBtn.setAttribute("aria-pressed", "false");
      }
    });
  }

  function confirmSelectedPlace() {
    const p = state.selectedPlace;
    if (!p || p.lat === null || p.lon === null) {
      CP.toast("Please select a location with valid coordinates first.", "warn");
      return;
    }
    if (state.selectedRole !== "start" && state.selectedRole !== "destination") {
      CP.toast("Please choose Starting Location or Destination first.", "warn");
      return;
    }
    const role = state.selectedRole;
    try {
      const savedPayload = JSON.stringify({ ...p, role, confirmed: true, timestamp: Date.now() });
      sessionStorage.setItem("cp_selected_location", savedPayload);
      if (role === "start") sessionStorage.setItem("cp_selected_start", savedPayload);
      else sessionStorage.setItem("cp_selected_dest", savedPayload);
      sessionStorage.removeItem("cp_selected_destination");
    } catch (_) {}

    if (returnToDashboard) {
      window.location.href = "/dashboard?mode=outdoor";
      return;
    }

    const params = new URLSearchParams({ mode: "outdoor", role });
    const prefix = role === "start" ? "start" : "dest";
    params.set(`${prefix}_name`, p.name);
    params.set(`${prefix}_category`, p.category || "");
    params.set(`${prefix}_address`, p.address || "");
    params.set(`${prefix}_lat`, String(p.lat));
    params.set(`${prefix}_lon`, String(p.lon));
    if (p.city) params.set(`${prefix}_city`, p.city);
    if (p.state) params.set(`${prefix}_state`, p.state);
    if (p.country) params.set(`${prefix}_country`, p.country);
    if (p.is_registered && p.building_id) params.set("building_id", String(p.building_id));
    window.location.href = `/navigation?${params.toString()}`;
  }

  function detectNearbyGPS() {
    const statusBox = document.getElementById("dir-gps-status");
    const btn = document.getElementById("dir-gps-btn");
    statusBox.style.display = "flex";

    if (!navigator.geolocation) {
      statusBox.className = "alert alert-error text-xs mt-3";
      statusBox.textContent = "Browser Geolocation API is unavailable. Search any country, state, district, city, town, or village manually.";
      return;
    }

    btn.disabled = true;
    btn.textContent = "Locating…";
    statusBox.className = "alert alert-navy text-xs mt-3";
    statusBox.textContent = "Requesting browser location permission for outdoor distance ranking…";

    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        btn.disabled = false;
        btn.textContent = "Find Nearby with My Location";
        state.lat = Number(pos.coords.latitude.toFixed(6));
        state.lon = Number(pos.coords.longitude.toFixed(6));
        // Clear stale manual location filters so search centers strictly on user's actual GPS!
        state.selectedLocation = null;
        document.getElementById("selected-loc-card").style.display = "none";
        document.getElementById("dir-country").value = "";
        document.getElementById("dir-state").value = "";
        document.getElementById("dir-district").value = "";
        document.getElementById("dir-city").value = "";
        const acc = Math.round(pos.coords.accuracy || 0);
        statusBox.className = "alert alert-info text-xs mt-3";
        statusBox.textContent = `Current Location Detected (Outdoor only): ${state.lat}, ${state.lon} (±${acc} m). Resolving village/town, district & state…`;
        const rev = await CP.apiFetch(`/api/geo/reverse?lat=${state.lat}&lon=${state.lon}`);
        if (rev.ok && rev.data) {
          const d = rev.data;
          const placeParts = [
            d.village || d.town_or_city || d.suburb || "",
            d.district_note ? (d.subdistrict ? `${d.subdistrict} (county)` : "") : (d.district || ""),
            d.state || "",
            d.country || "",
          ].filter(Boolean);
          statusBox.textContent =
            `Current Location Detected (Outdoor only): ${placeParts.join(", ") || d.display_name} · (${state.lat}, ${state.lon}, ±${acc} m). ` +
            `Indoor location is NOT determined by Location Services.`;
        }
        loadBuildings();
      },
      (err) => {
        btn.disabled = false;
        btn.textContent = "Find Nearby with My Location";
        statusBox.className = "alert alert-warn text-xs mt-3";
        statusBox.textContent = `Unable to detect location (${err.message}). Search any country, state, district, city, town, or village manually.`;
      },
      { enableHighAccuracy: true, timeout: 12000, maximumAge: 0 }
    );
  }

  document.addEventListener("DOMContentLoaded", async () => {
    // Form submit handles BOTH clicking Search Buildings AND pressing Enter without page reload!
    document.getElementById("dir-search-form").addEventListener("submit", (e) => {
      e.preventDefault();
      loadBuildings();
    });

    document.getElementById("dir-country").addEventListener("change", async (e) => {
      state.selectedLocation = null;
      document.getElementById("selected-loc-card").style.display = "none";
      await loadStatesForCountry(e.target.value);
      loadBuildings();
    });
    document.getElementById("dir-state").addEventListener("change", () => {
      state.selectedLocation = null;
      document.getElementById("selected-loc-card").style.display = "none";
      loadBuildings();
    });
    document.getElementById("dir-loc-type").addEventListener("change", () => {
      if (document.getElementById("dir-city").value.trim().length >= 2) searchLocations(1, false);
    });

    document.getElementById("dir-district").addEventListener("input", () => {
      clearTimeout(distTimer);
      distTimer = setTimeout(searchDistricts, 280);
    });
    document.getElementById("dir-district").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        searchDistricts();
      }
    });

    document.getElementById("dir-city").addEventListener("input", () => {
      state.selectedLocation = null;
      clearTimeout(locTimer);
      locTimer = setTimeout(() => searchLocations(1, false), 280);
    });
    document.getElementById("dir-city").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        searchLocations(1, false);
      }
    });
    document.getElementById("geo-search-btn").addEventListener("click", () => searchLocations(1, false));

    document.getElementById("dir-search").addEventListener("input", () => {
      clearTimeout(bldgTimer);
      bldgTimer = setTimeout(suggestBuildings, 380);
    });
    document.getElementById("dir-search").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        closeAllDropdowns();
        loadBuildings();
      }
    });
    document.getElementById("dir-category").addEventListener("change", () => loadBuildings());
    document.getElementById("dir-radius").addEventListener("change", () => loadBuildings());
    const refreshBtnEl = document.getElementById("dir-refresh-btn");
    if (refreshBtnEl) {
      refreshBtnEl.addEventListener("click", () => loadBuildings({ refresh: true }));
    }
    const confirmPlaceBtn = document.getElementById("confirm-place-btn");
    if (confirmPlaceBtn) confirmPlaceBtn.addEventListener("click", confirmSelectedPlace);
    const clearPlaceBtn = document.getElementById("clear-place-btn");
    if (clearPlaceBtn) clearPlaceBtn.addEventListener("click", clearSelectedPlace);
    document.querySelectorAll("[data-loc-role]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.selectedRole = btn.dataset.locRole;
        updateRoleButtons();
      });
    });

    document.getElementById("dir-clear-btn").addEventListener("click", async () => {
      state.selectedLocation = null;
      showError("");
      closeAllDropdowns();
      document.getElementById("selected-loc-card").style.display = "none";
      document.getElementById("geo-meta-msg").style.display = "none";
      document.getElementById("dir-country").value = "";
      document.getElementById("dir-district").value = "";
      document.getElementById("dir-loc-type").value = "";
      document.getElementById("dir-city").value = "";
      document.getElementById("dir-category").value = "";
      document.getElementById("dir-search").value = "";
      await loadStatesForCountry("");
      loadBuildings();
    });
    document.getElementById("dir-gps-btn").addEventListener("click", detectNearbyGPS);

    // Close autocomplete dropdowns when clicking outside inputs
    document.addEventListener("click", (e) => {
      if (!e.target.closest(".form-group")) {
        closeAllDropdowns();
      }
    });

    await loadCountriesAndCategories();
    loadBuildings();
    if (new URLSearchParams(window.location.search).get("gps") === "1") {
      detectNearbyGPS();
    }
  });
})();
