/* CognitivePath Caregiver Dashboard Controller */
(function () {
  const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  const PRIORITY_LANGS = [
    { code: "en", label: "English" },
    { code: "ta", label: "Tamil (தமிழ்)" },
    { code: "te", label: "Telugu (తెలుగు)" },
    { code: "hi", label: "Hindi (हिन्दी)" },
  ];

  const state = {
    settings: null,
    reminders: [],
    buildings: [],
  };

  function el(id) {
    return document.getElementById(id);
  }

  function populateLanguages(selectedLang = "en") {
    const installed = new Set();
    const list = window.CPVoice ? window.CPVoice.getVoices() : ("speechSynthesis" in window ? (window.speechSynthesis.getVoices() || []) : []);
    list.forEach((v) => {
      if (v.lang) installed.add(window.CP_ALERTS.baseLang(v.lang));
    });
    const opts = PRIORITY_LANGS.map((l) => ({
      code: l.code,
      label: `${l.label}${installed.size && !installed.has(l.code) ? " — no voice installed" : ""}`,
    }));
    installed.forEach((code) => {
      if (!PRIORITY_LANGS.some((p) => p.code === code)) {
        opts.push({ code, label: window.CP_ALERTS.getLanguageLabel(code) });
      }
    });
    el("cg-lang").innerHTML = opts.map(
      (o) => `<option value="${CP.escapeHtml(o.code)}" ${o.code === selectedLang ? "selected" : ""}>${CP.escapeHtml(o.label)}</option>`
    ).join("");
  }

  function updateMuteButton() {
    const btn = el("cg-voice-mute");
    if (!btn || !window.CPVoice) return;
    const muted = window.CPVoice.getPrefs().muted;
    btn.textContent = muted ? "🔇 Unmute" : "🔊 Mute";
    btn.setAttribute("aria-pressed", String(muted));
  }

  function renderVoiceDiagnostics(selectedLang) {
    const box = el("cg-voice-diag");
    if (!box || !window.CPVoice) return;
    const diag = window.CPVoice.getDiagnostics(selectedLang);
    if (!diag.supported) {
      box.innerHTML = `<div style="color:var(--danger);">${CP.escapeHtml(diag.guidance)}</div>`;
      return;
    }
    const teList = diag.teluguVoices.length
      ? diag.teluguVoices.map((v) => `${CP.escapeHtml(v.name)} (<code>${CP.escapeHtml(v.lang)}</code> · ${v.localService ? "Local" : "Online"}${v.isDefault ? " · default" : ""})`).join("<br/>")
      : `<span style="color:#FCD34D;">None detected (0 Telugu voices)</span>`;
    const sampleLangs = diag.languages.slice(0, 14).join(", ") + (diag.languages.length > 14 ? ` … (+${diag.languages.length - 14} more)` : "");
    box.innerHTML =
      `<div><strong>Total browser voices:</strong> ${diag.totalVoices}</div>` +
      `<div style="margin-top:4px;"><strong>Telugu (te / te-IN) voices:</strong><br/>${teList}</div>` +
      `<div style="margin-top:4px;"><strong>Detected language tags:</strong> ${CP.escapeHtml(sampleLangs || "None yet")}</div>` +
      `<div style="margin-top:6px;">${CP.escapeHtml(diag.guidance)}</div>`;
  }

  function populateVoices(selectedLang, selectedVoiceKey = "") {
    const st = window.CPVoice
      ? window.CPVoice.resolveVoice(selectedLang, selectedVoiceKey)
      : window.CP_ALERTS.getVoiceStatus(selectedLang, selectedVoiceKey);
    const warn = el("cg-voice-warn");
    const active = el("cg-voice-active");
    const sel = el("cg-voice");
    const testBtn = el("cg-test-voice");

    renderVoiceDiagnostics(selectedLang);

    if (!st.supported) {
      sel.innerHTML = `<option value="">Browser speech unsupported</option>`;
      sel.disabled = true;
      testBtn.disabled = true;
      warn.style.display = "flex";
      warn.textContent = st.message;
      active.textContent = "Speech synthesis unavailable in this browser.";
      return;
    }

    if (!st.available) {
      sel.innerHTML = `<option value="">No voice installed for ${CP.escapeHtml(window.CP_ALERTS.getLanguageLabel(selectedLang))}</option>`;
      sel.disabled = true;
      testBtn.disabled = false; // Allow Test Voice to wait for async voices & report honestly
      warn.style.display = "flex";
      warn.textContent = st.message;
      active.textContent = "Unavailable — will NOT silently switch to English.";
      // Clear stale saved voiceKey when no matching voice exists
      if (st.staleKey && window.CPVoice) window.CPVoice.savePrefs({ voiceKey: "" });
      return;
    }

    sel.disabled = false;
    testBtn.disabled = false;
    const chosenKey = window.CP_ALERTS.makeVoiceKey(st.voice);
    // Cleanly replace stale/unavailable voice selection with actual live match
    if (selectedVoiceKey && st.usedFallback && window.CPVoice) {
      window.CPVoice.savePrefs({ language: selectedLang, voiceKey: chosenKey });
    }
    sel.innerHTML = st.matches.map((v) => {
      const k = window.CP_ALERTS.makeVoiceKey(v);
      const tag = v.localService ? "Local" : "Online";
      return `<option value="${CP.escapeHtml(k)}" ${k === chosenKey ? "selected" : ""}>${CP.escapeHtml(v.name)} (${CP.escapeHtml(v.lang)} · ${tag})</option>`;
    }).join("");

    if (st.usedFallback && st.fallbackReason) {
      warn.style.display = "flex";
      warn.textContent = st.fallbackReason;
    } else {
      warn.style.display = "none";
    }

    // Never display a voice as "Active" unless playback has actually started & been verified!
    const lastV = window.CPVoice ? window.CPVoice.getLastVerified() : null;
    if (lastV && lastV.voiceKey === chosenKey && lastV.ok) {
      active.textContent = `Verified & ready: ${st.voice.name} (${st.voice.lang})`;
    } else if (lastV && lastV.voiceKey === chosenKey && !lastV.ok) {
      active.textContent = `Last test failed (${lastV.error || "error"}). Try another voice or Test Voice again.`;
    } else {
      active.textContent = `Available (not tested yet): ${st.voice.name} (${st.voice.lang})`;
    }
    updateMuteButton();
  }

  function applySettingsToForm(s) {
    state.settings = s;
    el("cg-scheduled-enabled").checked = Boolean(s.scheduled_enabled);
    el("cg-inactivity-enabled").checked = Boolean(s.inactivity_enabled);
    el("cg-deviation-enabled").checked = Boolean(s.deviation_enabled);
    el("cg-buzzer-enabled").checked = Boolean(s.buzzer_enabled);
    el("cg-inactivity-mins").value = String(s.inactivity_minutes || 5);
    el("cg-cooldown-mins").value = String(s.inactivity_cooldown_minutes || 5);
    const bVol = s.buzzer_volume === undefined || s.buzzer_volume === null ? 0.85 : Number(s.buzzer_volume);
    el("cg-buzzer-vol").value = String(bVol);
    el("cg-buzzer-vol-val").textContent = `${Math.round(bVol * 100)}%`;
    el("cg-voice-rate").value = String(s.voice_rate ?? 0.95);
    el("cg-voice-rate-val").textContent = `${Number(s.voice_rate ?? 0.95).toFixed(2)}×`;
    el("cg-voice-vol").value = String(s.voice_volume ?? 1.0);
    el("cg-voice-vol-val").textContent = `${Math.round((s.voice_volume ?? 1.0) * 100)}%`;
    el("cg-ec-name").value = s.emergency_contact_name || "";
    el("cg-ec-relation").value = s.emergency_contact_relation || "";
    el("cg-ec-phone").value = s.emergency_contact_phone || "";
    populateLanguages(s.preferred_language || "en");
    populateVoices(s.preferred_language || "en", s.preferred_voice_key || "");
  }

  async function saveSettings(e) {
    if (e) e.preventDefault();
    const payload = {
      scheduled_enabled: el("cg-scheduled-enabled").checked,
      inactivity_enabled: el("cg-inactivity-enabled").checked,
      deviation_enabled: el("cg-deviation-enabled").checked,
      buzzer_enabled: el("cg-buzzer-enabled").checked,
      inactivity_minutes: Number(el("cg-inactivity-mins").value || 5),
      inactivity_cooldown_minutes: Number(el("cg-cooldown-mins").value || 5),
      buzzer_volume: el("cg-buzzer-vol").value === "" ? 0.85 : Number(el("cg-buzzer-vol").value),
      preferred_language: el("cg-lang").value || "en",
      preferred_voice_key: el("cg-voice").disabled ? "" : el("cg-voice").value,
      voice_rate: Number(el("cg-voice-rate").value || 0.95),
      voice_volume: Number(el("cg-voice-vol").value || 1.0),
      emergency_contact_name: el("cg-ec-name").value.trim(),
      emergency_contact_relation: el("cg-ec-relation").value.trim(),
      emergency_contact_phone: el("cg-ec-phone").value.trim(),
    };
    const res = await CP.apiFetch("/api/alerts/settings", { method: "PUT", body: payload });
    if (res.ok) {
      applySettingsToForm(res.data.settings);
      // Sync voice prefs into navigation.js localStorage as well so both pages share the exact mother-tongue voice!
    if (window.CPVoice) {
      window.CPVoice.savePrefs({
        language: payload.preferred_language,
        voiceKey: payload.preferred_voice_key,
        rate: payload.voice_rate,
        volume: payload.voice_volume,
      });
    } else {
      try {
        const existing = JSON.parse(localStorage.getItem("cp_voice_prefs_v2") || "{}");
        localStorage.setItem(
          "cp_voice_prefs_v2",
          JSON.stringify({
            ...existing,
            language: payload.preferred_language,
            voiceKey: payload.preferred_voice_key,
            rate: payload.voice_rate,
            volume: payload.voice_volume,
          })
        );
      } catch (_) {}
    }
      await window.CP_ALERTS.reload();
      el("cg-settings-status").className = "badge badge-teal";
      el("cg-settings-status").textContent = "Saved";
      CP.toast("Family support settings saved.");
    } else {
      CP.toast(res.data.error || "Could not save alert settings.", "error");
    }
  }

  function renderReminders() {
    const listEl = el("cg-reminders-list");
    if (!state.reminders.length) {
      listEl.innerHTML = `<p class="text-sm text-muted" style="text-align:center;padding:10px;margin:0;">No reminders added yet.</p>`;
      return;
    }
    listEl.innerHTML = state.reminders.map((r) => {
      const daysText = (r.days || []).length === 7
        ? "Every day"
        : (r.days || []).map((d) => DAY_NAMES[d] || "").filter(Boolean).join(", ");
      return `
        <div class="card card-compact mb-2" style="background:var(--white);">
          <div class="flex flex-wrap items-center justify-between gap-2 mb-1">
            <div>
              <strong>${CP.escapeHtml(r.title)}</strong>
              <span class="badge badge-navy" style="margin-left:6px;">${CP.escapeHtml(r.reminder_time)}</span>
              <span class="badge ${r.is_enabled ? "badge-teal" : "badge-grey"}">${r.is_enabled ? "Active" : "Paused"}</span>
            </div>
            <div class="flex gap-2">
              <button type="button" class="btn btn-ghost btn-sm" data-rem-toggle="${r.id}">${r.is_enabled ? "Pause" : "Enable"}</button>
              <button type="button" class="btn btn-outline btn-sm" data-rem-edit="${r.id}">Edit</button>
              <button type="button" class="btn btn-danger btn-sm" data-rem-del="${r.id}">Delete</button>
            </div>
          </div>
          <div class="text-xs text-muted">${CP.escapeHtml(r.message || "No custom spoken message.")}</div>
          <div class="text-xs text-muted mt-1">Days: <strong>${CP.escapeHtml(daysText)}</strong>${r.building_name ? ` · Links to: ${CP.escapeHtml(r.building_name)}` : ""}${r.snooze_until ? ` · Snoozed until ${CP.escapeHtml(r.snooze_until)}` : ""}</div>
        </div>
      `;
    }).join("");

    listEl.querySelectorAll("[data-rem-toggle]").forEach((b) => {
      b.addEventListener("click", async () => {
        const rem = state.reminders.find((x) => x.id === Number(b.dataset.remToggle));
        if (!rem) return;
        const res = await CP.apiFetch(`/api/alerts/reminders/${rem.id}`, {
          method: "PATCH",
          body: { is_enabled: !rem.is_enabled },
        });
        if (res.ok) {
          await loadReminders();
          await window.CP_ALERTS.reload();
        }
      });
    });

    listEl.querySelectorAll("[data-rem-edit]").forEach((b) => {
      b.addEventListener("click", () => {
        const rem = state.reminders.find((x) => x.id === Number(b.dataset.remEdit));
        if (!rem) return;
        el("rem-id").value = String(rem.id);
        el("rem-title").value = rem.title;
        el("rem-time").value = rem.reminder_time;
        el("rem-message").value = rem.message || "";
        el("rem-building").value = rem.target_building_id ? String(rem.target_building_id) : "";
        el("rem-days-group").querySelectorAll("input[type=checkbox]").forEach((cb) => {
          cb.checked = (rem.days || []).includes(Number(cb.value));
        });
        el("rem-submit-btn").textContent = "Save Reminder Changes";
        el("rem-cancel-edit").style.display = "inline-flex";
      });
    });

    listEl.querySelectorAll("[data-rem-del]").forEach((b) => {
      b.addEventListener("click", async () => {
        const id = Number(b.dataset.remDel);
        if (!confirm("Delete this scheduled reminder?")) return;
        const res = await CP.apiFetch(`/api/alerts/reminders/${id}`, { method: "DELETE" });
        if (res.ok) {
          await loadReminders();
          await window.CP_ALERTS.reload();
          CP.toast("Reminder deleted.");
        }
      });
    });
  }

  function resetReminderForm() {
    el("rem-id").value = "";
    el("rem-title").value = "";
    el("rem-time").value = "";
    el("rem-message").value = "";
    el("rem-building").value = "";
    el("rem-days-group").querySelectorAll("input[type=checkbox]").forEach((cb) => { cb.checked = true; });
    el("rem-submit-btn").textContent = "Add Reminder";
    el("rem-cancel-edit").style.display = "none";
  }

  async function saveReminder(e) {
    e.preventDefault();
    const id = el("rem-id").value.trim();
    const days = [...el("rem-days-group").querySelectorAll("input[type=checkbox]:checked")].map((cb) => Number(cb.value));
    const payload = {
      title: el("rem-title").value.trim(),
      reminder_time: el("rem-time").value.trim(),
      message: el("rem-message").value.trim(),
      target_building_id: el("rem-building").value ? Number(el("rem-building").value) : null,
      days: days.length ? days : [0, 1, 2, 3, 4, 5, 6],
    };
    const res = id
      ? await CP.apiFetch(`/api/alerts/reminders/${id}`, { method: "PUT", body: payload })
      : await CP.apiFetch("/api/alerts/reminders", { method: "POST", body: payload });
    if (res.ok) {
      resetReminderForm();
      await loadReminders();
      await window.CP_ALERTS.reload();
      CP.toast(id ? "Reminder updated." : "Scheduled reminder added.");
    } else {
      CP.toast(res.data.error || "Could not save reminder.", "error");
    }
  }

  async function loadReminders() {
    const res = await CP.apiFetch("/api/alerts/reminders");
    if (res.ok) {
      state.reminders = res.data.reminders || [];
      renderReminders();
    }
  }

  async function loadHistory() {
    const type = el("cg-history-filter").value;
    const res = await CP.apiFetch(`/api/alerts/history${type ? `?type=${encodeURIComponent(type)}` : ""}`);
    const body = el("cg-history-body");
    if (!res.ok) {
      body.innerHTML = `<tr><td colspan="5" class="text-xs" style="color:var(--danger);">Failed to load alert history.</td></tr>`;
      return;
    }
    const events = res.data.events || [];
    if (!events.length) {
      body.innerHTML = `<tr><td colspan="5" class="text-sm text-muted">No alerts recorded yet.</td></tr>`;
      return;
    }
    body.innerHTML = events.map((ev) => `
      <tr>
        <td class="mono text-xs">${CP.escapeHtml(ev.created_at)}</td>
        <td><span class="badge ${ev.alert_type === "deviation" ? "badge-danger" : ev.alert_type === "inactivity" ? "badge-navy" : "badge-teal"}">${CP.escapeHtml(ev.alert_type)}</span></td>
        <td><strong>${CP.escapeHtml(ev.title)}</strong></td>
        <td class="text-xs">${CP.escapeHtml(ev.message)}</td>
        <td><span class="badge badge-grey">${CP.escapeHtml(ev.status)}</span></td>
      </tr>
    `).join("");
  }

  function updateNotifBtn() {
    const btn = el("cg-enable-notif-btn");
    if (!("Notification" in window)) {
      btn.textContent = "Notifications Unsupported";
      btn.disabled = true;
    } else if (Notification.permission === "granted") {
      btn.textContent = "✓ Browser Notifications Enabled";
      btn.disabled = true;
    } else if (Notification.permission === "denied") {
      btn.textContent = "Notifications Blocked by Browser";
      btn.disabled = true;
    }
  }

  document.addEventListener("DOMContentLoaded", async () => {
    const [bRes, sRes] = await Promise.all([
      CP.apiFetch("/api/buildings?include_demo=0"),
      CP.apiFetch("/api/alerts/settings"),
    ]);
    if (bRes.ok) {
      state.buildings = bRes.data.buildings || [];
      el("rem-building").innerHTML = `<option value="">Select a building</option>` +
        state.buildings.map((b) => `<option value="${b.id}">${CP.escapeHtml(b.name)}</option>`).join("");
    }
    if (sRes.ok) applySettingsToForm(sRes.data.settings);
    await Promise.all([loadReminders(), loadHistory()]);
    updateNotifBtn();

    if (window.CPVoice) {
      window.CPVoice.onVoicesReady(() => {
        const curLang = el("cg-lang").value || (state.settings && state.settings.preferred_language) || "en";
        const curVoice = el("cg-voice").value || (state.settings && state.settings.preferred_voice_key) || "";
        populateLanguages(curLang);
        populateVoices(curLang, curVoice);
      });
    } else if ("speechSynthesis" in window) {
      window.speechSynthesis.addEventListener("voiceschanged", () => {
        const curLang = el("cg-lang").value || (state.settings && state.settings.preferred_language) || "en";
        const curVoice = el("cg-voice").value || (state.settings && state.settings.preferred_voice_key) || "";
        populateLanguages(curLang);
        populateVoices(curLang, curVoice);
      });
    }

    el("cg-settings-form").addEventListener("submit", saveSettings);
    const saveContactBtn = el("cg-save-contact");
    if (saveContactBtn) saveContactBtn.addEventListener("click", saveSettings);
    el("cg-reminder-form").addEventListener("submit", saveReminder);
    el("rem-cancel-edit").addEventListener("click", resetReminderForm);

    el("cg-buzzer-vol").addEventListener("input", (e) => {
      el("cg-buzzer-vol-val").textContent = `${Math.round(Number(e.target.value) * 100)}%`;
    });
    el("cg-voice-rate").addEventListener("input", (e) => {
      const val = Number(e.target.value);
      el("cg-voice-rate-val").textContent = `${val.toFixed(2)}×`;
      if (window.CPVoice) window.CPVoice.savePrefs({ rate: val });
    });
    el("cg-voice-vol").addEventListener("input", (e) => {
      const val = Number(e.target.value);
      el("cg-voice-vol-val").textContent = `${Math.round(val * 100)}%`;
      if (window.CPVoice) window.CPVoice.savePrefs({ volume: val });
    });
    el("cg-lang").addEventListener("change", () => {
      const lang = el("cg-lang").value;
      if (window.CPVoice) window.CPVoice.savePrefs({ language: lang, voiceKey: "" });
      populateVoices(lang, "");
    });
    el("cg-voice").addEventListener("change", () => {
      const vKey = el("cg-voice").value;
      if (window.CPVoice) window.CPVoice.savePrefs({ language: el("cg-lang").value, voiceKey: vKey });
      populateVoices(el("cg-lang").value, vKey);
    });
    el("cg-voice-mute")?.addEventListener("click", () => {
      if (!window.CPVoice) return;
      const muted = window.CPVoice.toggleMute();
      updateMuteButton();
      CP.toast(muted ? "Voice guidance muted." : "Voice guidance unmuted.");
    });
    el("cg-voice-stop")?.addEventListener("click", () => {
      if (window.CPVoice) window.CPVoice.stop();
      CP.toast("Speech stopped.");
    });
    el("cg-voice-repeat")?.addEventListener("click", async () => {
      if (!window.CPVoice) return;
      const r = await window.CPVoice.repeatLast();
      if (!r.started) CP.toast(r.reason || "No previous instruction to repeat.", "warn");
    });
    el("cg-refresh-voices")?.addEventListener("click", async () => {
      const btn = el("cg-refresh-voices");
      const curLang = el("cg-lang").value || "te";
      if (btn) { btn.disabled = true; btn.textContent = "Checking…"; }
      if (window.CPVoice) await window.CPVoice.waitForVoices(3500, curLang);
      populateLanguages(curLang);
      populateVoices(curLang, el("cg-voice").value || "");
      if (btn) { btn.disabled = false; btn.textContent = "Refresh Voices"; }
      const d = window.CPVoice ? window.CPVoice.getDiagnostics(curLang) : null;
      CP.toast(d ? `Found ${d.totalVoices} browser voice(s), ${d.teluguVoices.length} Telugu.` : "Voices refreshed.");
    });
    // Retry discovery after page load for browsers that emit online Natural voices on a second wave
    if (window.CPVoice) {
      const initLang = el("cg-lang").value || (state.settings && state.settings.preferred_language) || "en";
      window.CPVoice.waitForVoices(4500, initLang).then(() => {
        const curLang = el("cg-lang").value || initLang;
        populateLanguages(curLang);
        populateVoices(curLang, el("cg-voice").value || "");
      });
    }
    el("cg-test-buzzer").addEventListener("click", () => {
      const vol = el("cg-buzzer-vol").value === "" ? 0.85 : Number(el("cg-buzzer-vol").value);
      const res = window.CP_ALERTS.playBuzzer({ force: true, volume: vol, source: "test" });
      if (res.ok) CP.toast(`Alert chime played (${Math.round(vol * 100)}% volume).`);
      else if (res.reason === "already_playing") CP.toast("Alert chime is already playing.", "info");
      else if (res.reason === "zero_volume") CP.toast("Buzzer volume is set to 0%. Move the slider up to hear it.", "warn");
      else CP.toast(`Buzzer unavailable: ${res.reason}`, "warn");
    });
    el("cg-test-voice").addEventListener("click", async () => {
      const btn = el("cg-test-voice");
      const active = el("cg-voice-active");
      const warn = el("cg-voice-warn");
      const lang = el("cg-lang").value || "en";
      const voiceKey = el("cg-voice").disabled ? "" : el("cg-voice").value;
      const rate = Number(el("cg-voice-rate").value || 0.95);
      const volume = Number(el("cg-voice-vol").value || 1.0);

      btn.disabled = true;
      btn.textContent = "Testing…";
      active.textContent = "Waiting for browser voices & audio start…";
      warn.style.display = "none";

      let res;
      if (window.CPVoice) {
        window.CPVoice.savePrefs({ language: lang, voiceKey, rate, volume });
        res = await window.CPVoice.testVoice({
          language: lang,
          voiceKey,
          rate,
          volume,
          onStart: (info) => {
            active.textContent = `Speaking: ${info.voice} (${info.lang})${info.usedFallback ? " [fallback]" : ""}`;
          },
          onEnd: (info) => {
            active.textContent = `Verified & ready: ${info.voice} (${info.lang})`;
          },
          onError: (info) => {
            active.textContent = `Playback failed: ${info.error}`;
          },
        });
      } else {
        const pack = window.CP_ALERTS.MOTHER_TONGUE_TEXT[lang] || window.CP_ALERTS.MOTHER_TONGUE_TEXT.en;
        res = window.CP_ALERTS.speakMotherTongue(pack.test, { language: lang, voiceKey, rate, volume, ignoreMute: true });
        res = { started: Boolean(res.ok), ...res };
      }

      btn.disabled = false;
      btn.textContent = "Test Voice";

      if (res && res.started) {
        populateLanguages(lang);
        if (res.usedFallback && res.fallbackReason) {
          warn.style.display = "flex";
          warn.textContent = res.fallbackReason;
          CP.toast(res.fallbackReason, "warn");
        } else {
          CP.toast(`Voice playback confirmed: ${res.voice} (${res.lang}).`);
        }
      } else {
        const msg = (res && res.reason) || "Voice playback did not start.";
        warn.style.display = "flex";
        warn.textContent = msg;
        active.textContent = "Not verified — playback failed or voice unavailable.";
        CP.toast(msg, "error");
      }
    });

    el("cg-enable-notif-btn").addEventListener("click", async () => {
      const perm = await window.CP_ALERTS.requestNotificationPermission();
      updateNotifBtn();
      CP.toast(`Notification permission: ${perm}.`, perm === "granted" ? "info" : "warn");
    });

    el("cg-history-filter").addEventListener("change", loadHistory);
    el("cg-refresh-history").addEventListener("click", loadHistory);
    window.addEventListener("cp:sos-updated", loadHistory);
    el("cg-clear-history").addEventListener("click", async () => {
      if (!confirm("Clear all alert history records?")) return;
      const res = await CP.apiFetch("/api/alerts/history", { method: "DELETE" });
      if (res.ok) {
        await loadHistory();
        CP.toast("Alert history cleared.");
      }
    });
  });
})();
