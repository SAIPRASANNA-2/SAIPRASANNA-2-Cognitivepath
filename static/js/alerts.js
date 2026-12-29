/* CognitivePath Smart Memory & Safety Alerts Engine
 * - Scheduled Reminders (multiple schedules, selected days, snooze, dismiss, open navigation)
 * - Inactivity Reminders (respectful gentle check-in with cooldown; never assumes patient is lost)
 * - Verified Indoor Route Deviation Alerts (strictly from verified indoor landmarks, never GPS)
 * - Three-Tone Electronic Chime (Web Audio API) + Mother-Tongue Web Speech (Tamil, Telugu, Hindi, English & installed voices)
 * - PWA Notification support (honestly notes closed browsers cannot guarantee sound without OS push/alarm)
 */
window.CP_ALERTS = (function () {
  const DEFAULT_SETTINGS = {
    scheduled_enabled: true,
    inactivity_enabled: true,
    deviation_enabled: true,
    inactivity_minutes: 5,
    inactivity_cooldown_minutes: 5,
    buzzer_enabled: true,
    buzzer_volume: 0.85,
    preferred_language: "en",
    preferred_voice_key: "",
    voice_rate: 0.95,
    voice_volume: 1.0,
    emergency_contact_name: "",
    emergency_contact_phone: "",
    emergency_contact_relation: "",
  };

  const MOTHER_TONGUE_TEXT = {
    en: {
      label: "English",
      test: "CognitivePath voice guidance is ready. Everything sounds calm and clear.",
      scheduledPrefix: "Gentle reminder:",
      inactivity: "Take your time. Everything is okay. Tap Resume Navigation when you are ready, or tap I Need Help if you would like support.",
      deviation: "No worries — let's find your way gently. You stepped a little off your path. Tap Guide Me Back and I will help you step by step.",
      unknown: "It is okay — I am not sure of your exact spot yet. You can scan a wall marker, choose your spot manually, or tap I Need Help.",
    },
    ta: {
      label: "Tamil (தமிழ்)",
      test: "காக்னிட்டிவ்பாத் குரல் வழிகாட்டுதல் தயாராக உள்ளது. அமைதியாகவும் தெளிவாகவும் கேட்கிறது.",
      scheduledPrefix: "மென்மையான நினைவூட்டல்:",
      inactivity: "அவசரப்பட வேண்டாம். எல்லாம் நன்றாக உள்ளது. தயாரானதும் தொடரவும், அல்லது உதவிக்கு 'எனக்கு உதவி தேவை' என்பதை அழுத்தவும்.",
      deviation: "கவலை வேண்டாம் — மென்மையாகப் பாதையைக் கண்டுபிடிப்போம். சிறிது மாறிவிட்டீர்கள். 'என்னைத் திருப்பி வழிநடத்து' என்பதை அழுத்தவும்.",
      unknown: "பரவாயில்லை — உங்கள் சரியான இடம் இன்னும் தெரியவில்லை. அடையாளத்தை ஸ்கேன் செய்யலாம் அல்லது உதவி கேட்கலாம்.",
    },
    te: {
      label: "Telugu (తెలుగు)",
      test: "కాగ్నిటివ్‌పాత్ వాయిస్ గైడెన్స్ సిద్ధంగా ఉంది. స్పష్టంగా మరియు ప్రశాంతంగా ఉంది.",
      scheduledPrefix: "సున్నితమైన రిమైండర్:",
      inactivity: "నిదానంగా ఉండండి. అంతా బాగానే ఉంది. సిద్ధంగా ఉన్నప్పుడు కొనసాగండి లేదా సహాయం కోసం 'నాకు సహాయం కావాలి' నొక్కండి.",
      deviation: "కంగారు పడకండి — ప్రశాంతంగా దారి తెలుసుకుందాం. మీరు కొంచెం పక్కకు వెళ్లారు. 'నన్ను వెనక్కి నడిపించు' నొక్కండి.",
      unknown: "పర్వాలేదు — మీ ఖచ్చితమైన స్థలం ఇంకా తెలియదు. గుర్తును స్కాన్ చేయవచ్చు లేదా సహాయం అడగవచ్చు.",
    },
    hi: {
      label: "Hindi (हिन्दी)",
      test: "कॉग्निटिवपाथ वॉयस गाइडेंस तैयार है। आवाज़ शांत और स्पष्ट है।",
      scheduledPrefix: "सौम्य रिमाइंडर:",
      inactivity: "आराम से समय लें। सब ठीक है। तैयार होने पर फिर से शुरू करें, या सहायता के लिए 'मुझे मदद चाहिए' दबाएं।",
      deviation: "चिंता न करें — आराम से सही रास्ता ढूंढते हैं। आप थोड़ा अलग रास्ते पर हैं। 'गाइड मी बैक' दबाएं।",
      unknown: "कोई बात नहीं — आपकी सटीक जगह अभी पता नहीं है। आप साइन स्कैन कर सकते हैं या मदद ले सकते हैं।",
    },
  };

  const state = {
    settings: { ...DEFAULT_SETTINGS },
    reminders: [],
    loaded: false,
    audioCtx: null,
    lastActivityAt: Date.now(),
    lastInactivityAlertAt: 0,
    lastDeviationAlertAt: 0,
    lastBuzzerStartAt: 0,
    buzzerPlaying: false,
    buzzerEndTimer: null,
    activeBuzzerNodes: [],
    activeBuzzerSource: null,
    activeModal: null,
    activeModalType: null,
    speechTimer: null,
    pendingSpeakTimer: null,
    alertSeq: 0,
  };

  let tickTimer = null;
  let syncTimer = null;

  function baseLang(tag) {
    return String(tag || "").toLowerCase().replace("_", "-").split("-")[0] || "en";
  }

  function makeVoiceKey(v) {
    return `${v.voiceURI || ""}||${v.name || ""}||${v.lang || ""}`;
  }

  function getVoices() {
    if (window.CPVoice) return window.CPVoice.getVoices();
    if (!("speechSynthesis" in window)) return [];
    return window.speechSynthesis.getVoices() || [];
  }

  function getLanguageLabel(code) {
    if (window.CPVoice) return window.CPVoice.getLanguageLabel(code);
    const c = baseLang(code);
    if (MOTHER_TONGUE_TEXT[c]) return MOTHER_TONGUE_TEXT[c].label;
    try {
      if (typeof Intl !== "undefined" && Intl.DisplayNames) {
        return new Intl.DisplayNames(["en"], { type: "language" }).of(c) || c.toUpperCase();
      }
    } catch (_) {}
    return c.toUpperCase();
  }

  function getVoiceStatus(langCode = null, voiceKey = null) {
    if (window.CPVoice) {
      return window.CPVoice.resolveVoice(
        langCode || state.settings.preferred_language || "en",
        voiceKey !== null ? voiceKey : state.settings.preferred_voice_key
      );
    }
    const supported = "speechSynthesis" in window && "SpeechSynthesisUtterance" in window;
    if (!supported) {
      return { supported: false, available: false, voice: null, message: "Web Speech API is not supported in this browser." };
    }
    const lang = baseLang(langCode || state.settings.preferred_language || "en");
    const key = voiceKey !== null ? voiceKey : state.settings.preferred_voice_key;
    const all = getVoices();
    const matches = all.filter((v) => baseLang(v.lang) === lang);
    if (!matches.length) {
      return {
        supported: true,
        available: false,
        voice: null,
        matches: [],
        message: `No browser voice installed for ${getLanguageLabel(lang)}. CognitivePath will NOT silently switch to another language.`,
      };
    }
    const chosen = (key && matches.find((v) => makeVoiceKey(v) === key)) || matches.find((v) => v.default) || matches[0];
    return { supported: true, available: true, voice: chosen, matches, message: "" };
  }

  /* ---------------- Three-Tone Electronic Chime (Web Audio API) ---------------- */
  const DEFAULT_BUZZER_VOLUME = 0.85;
  const AUTO_BUZZER_MIN_GAP_MS = 1500;
  const DEVIATION_REPEAT_GUARD_MS = 10000;
  const POST_BUZZER_SPEECH_GAP_MS = 180;

  function ensureAudioContext() {
    const AudioCtx = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtx) return null;
    if (!state.audioCtx) {
      try {
        state.audioCtx = new AudioCtx();
      } catch (_) {
        return null;
      }
    }
    if (state.audioCtx.state === "suspended") {
      state.audioCtx.resume().catch(() => {});
    }
    return state.audioCtx;
  }

  function cleanupBuzzerNodes() {
    if (state.buzzerEndTimer) {
      clearTimeout(state.buzzerEndTimer);
      state.buzzerEndTimer = null;
    }
    state.activeBuzzerNodes.forEach((node) => {
      try {
        if (typeof node.stop === "function") node.stop();
      } catch (_) {}
      try {
        node.disconnect();
      } catch (_) {}
    });
    state.activeBuzzerNodes = [];
    state.buzzerPlaying = false;
    state.activeBuzzerSource = null;
  }

  function getBuzzerPattern(urgent = false) {
    // Pleasant but firm three-tone electronic chimes in the clear 523–880 Hz speaker sweet spot
    if (urgent) {
      // Route deviation: firm attention contour (G5 → E5 → G5)
      return [
        { freq: 783.99, start: 0.0, dur: 0.24 },
        { freq: 659.25, start: 0.26, dur: 0.24 },
        { freq: 783.99, start: 0.52, dur: 0.42 },
      ];
    }
    // Scheduled reminders, inactivity alerts & preview: rising triad chime (C5 → E5 → G5)
    return [
      { freq: 523.25, start: 0.0, dur: 0.26 },
      { freq: 659.25, start: 0.24, dur: 0.28 },
      { freq: 783.99, start: 0.48, dur: 0.44 },
    ];
  }

  function normalizeVolume(raw, fallback = DEFAULT_BUZZER_VOLUME) {
    if (raw === undefined || raw === null || raw === "") return fallback;
    const n = Number(raw);
    if (Number.isNaN(n)) return fallback;
    return Math.max(0, Math.min(1, n));
  }

  function playBuzzer(opts = {}) {
    const force = Boolean(opts.force);
    const enabled = force || Boolean(state.settings.buzzer_enabled);
    if (!enabled) {
      return { ok: false, reason: "muted", durationMs: 0, done: Promise.resolve(false) };
    }
    const rawVol = opts.volume !== undefined ? opts.volume : state.settings.buzzer_volume;
    const vol = normalizeVolume(rawVol, DEFAULT_BUZZER_VOLUME);
    if (vol <= 0.001) {
      return { ok: false, reason: "zero_volume", durationMs: 0, done: Promise.resolve(false) };
    }
    if (state.buzzerPlaying) {
      return { ok: false, reason: "already_playing", skipped: true, durationMs: 0, done: Promise.resolve(false) };
    }
    const nowMs = Date.now();
    if (!force && state.lastBuzzerStartAt && nowMs - state.lastBuzzerStartAt < AUTO_BUZZER_MIN_GAP_MS) {
      return { ok: false, reason: "cooldown", skipped: true, durationMs: 0, done: Promise.resolve(false) };
    }

    const ctx = ensureAudioContext();
    if (!ctx) {
      return { ok: false, reason: "Web Audio API unavailable in this browser.", durationMs: 0, done: Promise.resolve(false) };
    }

    try {
      const pattern = getBuzzerPattern(Boolean(opts.urgent));
      const now = ctx.currentTime;
      const totalSec = Math.max(...pattern.map((t) => t.start + t.dur)) + 0.04;
      const durationMs = Math.ceil(totalSec * 1000);

      // Gentle low-pass filter + soft limiter BEFORE masterGain so the slider scales volume accurately with zero harsh clipping
      const filter = ctx.createBiquadFilter();
      filter.type = "lowpass";
      filter.frequency.setValueAtTime(2600, now);
      filter.Q.setValueAtTime(0.7, now);

      const compressor = ctx.createDynamicsCompressor();
      compressor.threshold.setValueAtTime(-6, now);
      compressor.knee.setValueAtTime(12, now);
      compressor.ratio.setValueAtTime(4, now);
      compressor.attack.setValueAtTime(0.005, now);
      compressor.release.setValueAtTime(0.12, now);

      const masterGain = ctx.createGain();
      // Moderately stronger clear gain curve (0% = silent, 85% default ≈ 0.72, 100% = 0.85)
      const masterLevel = vol * 0.85;
      masterGain.gain.setValueAtTime(masterLevel, now);

      filter.connect(compressor);
      compressor.connect(masterGain);
      masterGain.connect(ctx.destination);

      const nodes = [filter, compressor, masterGain];
      pattern.forEach((tone) => {
        // Warm triangle fundamental projects clearly on laptop and mobile speakers
        const fundOsc = ctx.createOscillator();
        const fundGain = ctx.createGain();
        fundOsc.type = "triangle";
        fundOsc.frequency.setValueAtTime(tone.freq, now + tone.start);

        // Soft sine 2nd harmonic adds crisp electronic chime definition without harshness
        const overOsc = ctx.createOscillator();
        const overGain = ctx.createGain();
        overOsc.type = "sine";
        overOsc.frequency.setValueAtTime(tone.freq * 2, now + tone.start);

        const t0 = now + tone.start;
        const attackEnd = t0 + 0.015;
        const holdEnd = t0 + Math.min(0.08, tone.dur * 0.35);
        const end = t0 + tone.dur;

        fundGain.gain.setValueAtTime(0.0001, t0);
        fundGain.gain.exponentialRampToValueAtTime(0.58, attackEnd);
        fundGain.gain.setValueAtTime(0.52, holdEnd);
        fundGain.gain.exponentialRampToValueAtTime(0.0001, end);

        overGain.gain.setValueAtTime(0.0001, t0);
        overGain.gain.exponentialRampToValueAtTime(0.13, attackEnd);
        overGain.gain.setValueAtTime(0.10, holdEnd);
        overGain.gain.exponentialRampToValueAtTime(0.0001, end);

        fundOsc.connect(fundGain);
        fundGain.connect(filter);
        overOsc.connect(overGain);
        overGain.connect(filter);

        fundOsc.start(t0);
        fundOsc.stop(end + 0.02);
        overOsc.start(t0);
        overOsc.stop(end + 0.02);

        nodes.push(fundOsc, fundGain, overOsc, overGain);
      });

      state.buzzerPlaying = true;
      state.lastBuzzerStartAt = nowMs;
      state.activeBuzzerNodes = nodes;
      state.activeBuzzerSource = opts.source || (force ? "test" : "alert");

      const done = new Promise((resolve) => {
        state.buzzerEndTimer = setTimeout(() => {
          cleanupBuzzerNodes();
          resolve(true);
        }, durationMs);
      });

      return {
        ok: true,
        state: ctx.state,
        volume: vol,
        masterLevel,
        durationMs,
        tones: pattern.length,
        done,
      };
    } catch (err) {
      cleanupBuzzerNodes();
      return {
        ok: false,
        reason: err && err.message ? err.message : "Audio playback blocked.",
        durationMs: 0,
        done: Promise.resolve(false),
      };
    }
  }

  function playBuzzerThenSpeak(spokenText, buzzerOpts = {}, speechOpts = {}) {
    const seq = ++state.alertSeq;
    clearTimeout(state.pendingSpeakTimer);
    state.pendingSpeakTimer = null;

    const lang = baseLang(speechOpts.language || state.settings.preferred_language || "en");
    const key = speechOpts.voiceKey !== undefined ? speechOpts.voiceKey : state.settings.preferred_voice_key;
    const status = getVoiceStatus(lang, key);
    const voiceNote = status.supported && status.available && status.voice ? "" : status.message || "Selected language voice is unavailable.";

    const buzzerRes = playBuzzer({ ...buzzerOpts, source: "modal" });
    if (voiceNote) {
      return { ok: false, reason: voiceNote, buzzer: buzzerRes };
    }

    const startSpeech = () => {
      if (state.alertSeq !== seq) return;
      speakMotherTongue(spokenText, speechOpts);
    };

    if (buzzerRes.ok && buzzerRes.state === "running" && buzzerRes.durationMs > 0) {
      state.pendingSpeakTimer = setTimeout(startSpeech, buzzerRes.durationMs + POST_BUZZER_SPEECH_GAP_MS);
    } else {
      // Muted, zero volume, unavailable, or browser suspended autoplay — speak without stalling
      startSpeech();
    }
    return { ok: true, voice: status.voice.name, lang: status.voice.lang, buzzer: buzzerRes };
  }

  /* ---------------- Mother-Tongue Speech ---------------- */
  function speakMotherTongue(text, opts = {}) {
    const lang = baseLang(opts.language || state.settings.preferred_language || "en");
    const key = opts.voiceKey !== undefined ? opts.voiceKey : state.settings.preferred_voice_key;
    const rate = Math.max(0.6, Math.min(1.5, Number(opts.rate ?? state.settings.voice_rate ?? 0.95)));
    const volume = Math.max(0, Math.min(1, Number(opts.volume ?? state.settings.voice_volume ?? 1.0)));

    if (window.CPVoice) {
      const status = window.CPVoice.resolveVoice(lang, key);
      if (!status.supported || !status.available || !status.voice) {
        return { ok: false, reason: status.message || "Selected language voice is unavailable." };
      }
      // Returns promise in .promise while preserving synchronous status object for legacy callers
      const promise = window.CPVoice.speak(String(text || ""), {
        language: lang,
        voiceKey: key,
        rate,
        volume,
        ignoreMute: Boolean(opts.ignoreMute),
        onStart: opts.onStart,
        onEnd: opts.onEnd,
        onError: opts.onError,
      });
      return { ok: true, pending: true, voice: status.voice.name, lang: status.voice.lang, usedFallback: status.usedFallback, promise };
    }

    const status = getVoiceStatus(lang, key);
    if (!status.supported || !status.available || !status.voice) {
      return { ok: false, reason: status.message || "Selected language voice is unavailable." };
    }
    try {
      clearTimeout(state.speechTimer);
      window.speechSynthesis.cancel();
      state.speechTimer = setTimeout(() => {
        const utt = new SpeechSynthesisUtterance(String(text || ""));
        utt.voice = status.voice;
        utt.lang = status.voice.lang;
        utt.rate = rate;
        utt.volume = volume;
        window.speechSynthesis.speak(utt);
      }, 60);
      return { ok: true, voice: status.voice.name, lang: status.voice.lang };
    } catch (err) {
      return { ok: false, reason: err && err.message ? err.message : "Speech synthesis failed." };
    }
  }

  /* ---------------- PWA Notifications (only when granted) ---------------- */
  async function requestNotificationPermission() {
    if (!("Notification" in window)) return "unsupported";
    if (Notification.permission === "granted") return "granted";
    try {
      return await Notification.requestPermission();
    } catch (_) {
      return Notification.permission || "denied";
    }
  }

  function showBrowserNotification(title, body, targetUrl = "/navigation") {
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    if (navigator.serviceWorker && navigator.serviceWorker.ready) {
      navigator.serviceWorker.ready
        .then((reg) => {
          reg.showNotification(title, {
            body,
            icon: "/static/images/icon.svg",
            badge: "/static/images/icon.svg",
            data: { url: targetUrl },
            tag: `cp-alert-${title}`,
          });
        })
        .catch(() => {});
    } else {
      try {
        new Notification(title, { body, icon: "/static/images/icon.svg" });
      } catch (_) {}
    }
  }

  /* ---------------- Accessible Alert Modal ---------------- */
  function closeAlertModal() {
    state.alertSeq++;
    if (state.pendingSpeakTimer) {
      clearTimeout(state.pendingSpeakTimer);
      state.pendingSpeakTimer = null;
    }
    if (state.activeBuzzerSource === "modal") {
      cleanupBuzzerNodes();
    }
    const existing = document.getElementById("cp-alert-modal");
    if (existing) existing.remove();
    state.activeModal = null;
    state.activeModalType = null;
  }

  function openAlertModal({ badge, title, message, voiceNote = "", buttons = [], emergencyContact = null, modalType = "generic" }) {
    const existing = document.getElementById("cp-alert-modal");
    if (existing) existing.remove();
    state.activeModalType = modalType;
    const wrap = document.createElement("div");
    wrap.id = "cp-alert-modal";
    wrap.className = "modal-backdrop open";
    wrap.setAttribute("role", "alertdialog");
    wrap.setAttribute("aria-modal", "true");
    wrap.setAttribute("aria-labelledby", "cp-alert-modal-title");

    const ecHtml = emergencyContact && emergencyContact.phone
      ? `<div class="text-xs text-muted mt-3" style="padding-top:10px;border-top:1px solid var(--border);">Emergency contact: <strong>${CP.escapeHtml(emergencyContact.name || "Family Support")}</strong>${emergencyContact.relation ? ` (${CP.escapeHtml(emergencyContact.relation)})` : ""} · <a href="tel:${CP.escapeHtml(emergencyContact.phone)}" style="font-weight:700;">Call ${CP.escapeHtml(emergencyContact.phone)}</a></div>`
      : "";

    wrap.innerHTML = `
      <div class="modal-card" style="max-width:480px;">
        <div class="flex items-center justify-between gap-2 mb-2">
          <span class="badge ${badge.cls || "badge-amber"}"><span class="badge-dot"></span>${CP.escapeHtml(badge.text)}</span>
          <button type="button" class="btn btn-ghost btn-sm" id="cp-alert-close-x" aria-label="Close alert">✕</button>
        </div>
        <h2 id="cp-alert-modal-title" style="margin:0 0 8px;font-size:1.25rem;color:var(--navy);">${CP.escapeHtml(title)}</h2>
        <p class="text-sm" style="margin:0 0 12px;line-height:1.55;">${CP.escapeHtml(message)}</p>
        ${voiceNote ? `<div class="alert alert-warn text-xs mb-3">${CP.escapeHtml(voiceNote)}</div>` : ""}
        <div class="flex flex-wrap gap-2 mt-3" id="cp-alert-btn-row"></div>
        ${ecHtml}
      </div>
    `;
    document.body.appendChild(wrap);
    document.getElementById("cp-alert-close-x").addEventListener("click", closeAlertModal);

    const row = document.getElementById("cp-alert-btn-row");
    buttons.forEach((b) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = `btn ${b.cls || "btn-outline"} btn-sm`;
      btn.textContent = b.label;
      btn.addEventListener("click", async () => {
        if (typeof b.onClick === "function") await b.onClick();
        if (b.close !== false) closeAlertModal();
      });
      row.appendChild(btn);
    });
    state.activeModal = wrap;
  }

  /* ---------------- A. Scheduled Reminders ---------------- */
  function pad2(n) {
    return String(n).padStart(2, "0");
  }

  function currentStamp(d = new Date()) {
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }

  function jsDayToMonZero(d = new Date()) {
    return (d.getDay() + 6) % 7; // JS Sun=0..Sat=6 -> Mon=0..Sun=6
  }

  async function checkScheduledReminders() {
    if (!state.loaded || !state.settings.scheduled_enabled) return;
    if (state.activeModal) return;

    const now = new Date();
    const stamp = currentStamp(now);
    const hhmm = `${pad2(now.getHours())}:${pad2(now.getMinutes())}`;
    const todayIdx = jsDayToMonZero(now);

    for (const r of state.reminders) {
      if (!r.is_enabled) continue;
      if (r.last_triggered_on === stamp) continue;
      const snoozeDue = r.snooze_until && r.snooze_until <= stamp;
      const scheduleDue = r.reminder_time === hhmm && (r.days || []).includes(todayIdx);
      if (!snoozeDue && !scheduleDue) continue;

      // Atomically claim via SQLite so duplicate tabs don't double-fire
      const claim = await CP.apiFetch(`/api/alerts/reminders/${r.id}/trigger`, {
        method: "POST",
        body: { trigger_stamp: stamp },
      });
      if (!claim.ok || !claim.data.claimed) {
        r.last_triggered_on = stamp;
        continue;
      }
      r.last_triggered_on = stamp;
      r.snooze_until = null;
      const evId = claim.data.event && claim.data.event.id;
      fireScheduledReminderUI(r, evId);
      break;
    }
  }

  function fireScheduledReminderUI(r, eventId = null) {
    const lang = baseLang(state.settings.preferred_language || "en");
    const pack = MOTHER_TONGUE_TEXT[lang] || MOTHER_TONGUE_TEXT.en;
    const body = r.message || `It is ${r.reminder_time}. Time for your scheduled reminder.`;
    const spoken = `${pack.scheduledPrefix} ${r.title}. ${body}`;

    const speechRes = playBuzzerThenSpeak(spoken);
    const navUrl = r.target_building_id
      ? `/navigation?building_id=${r.target_building_id}${r.target_node_id ? `&end_node_id=${r.target_node_id}` : ""}`
      : "/navigation";
    showBrowserNotification(`Reminder: ${r.title}`, body, navUrl);

    openAlertModal({
      modalType: "scheduled",
      badge: { text: `Scheduled Reminder · ${r.reminder_time}`, cls: "badge-teal" },
      title: r.title,
      message: body,
      voiceNote: speechRes.ok ? "" : speechRes.reason,
      emergencyContact: {
        name: state.settings.emergency_contact_name,
        relation: state.settings.emergency_contact_relation,
        phone: state.settings.emergency_contact_phone,
      },
      buttons: [
        {
          label: "Open Navigation",
          cls: "btn-primary",
          onClick: () => {
            if (eventId) CP.apiFetch(`/api/alerts/events/${eventId}`, { method: "PATCH", body: { status: "resumed" } });
            window.location.href = navUrl;
          },
        },
        {
          label: "Snooze (5 min)",
          cls: "btn-amber",
          onClick: async () => {
            const res = await CP.apiFetch(`/api/alerts/reminders/${r.id}/snooze`, {
              method: "POST",
              body: { minutes: 5 },
            });
            if (res.ok && res.data.reminder) {
              const idx = state.reminders.findIndex((x) => x.id === r.id);
              if (idx >= 0) state.reminders[idx] = res.data.reminder;
              CP.toast(`Reminder snoozed for 5 minutes.`);
            }
          },
        },
        {
          label: "Dismiss",
          cls: "btn-outline",
          onClick: async () => {
            await CP.apiFetch(`/api/alerts/reminders/${r.id}/dismiss`, {
              method: "POST",
              body: { event_id: eventId },
            });
            CP.toast("Reminder dismissed.");
          },
        },
      ],
    });
  }

  /* ---------------- B. Inactivity Reminders ---------------- */
  function recordActivity() {
    state.lastActivityAt = Date.now();
  }

  async function checkInactivity() {
    if (!state.loaded || !state.settings.inactivity_enabled) return;
    if (document.hidden || state.activeModal) return;

    const now = Date.now();
    const limitMs = Math.max(1, Number(state.settings.inactivity_minutes || 5)) * 60000;
    const cooldownMs = Math.max(1, Number(state.settings.inactivity_cooldown_minutes || 5)) * 60000;
    if (now - state.lastActivityAt < limitMs) return;
    if (state.lastInactivityAlertAt && now - state.lastInactivityAlertAt < cooldownMs) return;

    state.lastInactivityAlertAt = now;
    const lang = baseLang(state.settings.preferred_language || "en");
    const pack = MOTHER_TONGUE_TEXT[lang] || MOTHER_TONGUE_TEXT.en;
    const mins = Math.max(1, Number(state.settings.inactivity_minutes || 5));
    const msg = `No interaction has been detected for ${mins} minute(s). Everything is okay—you can tap Resume Navigation whenever you are ready.`;

    const evRes = await CP.apiFetch("/api/alerts/events", {
      method: "POST",
      body: {
        alert_type: "inactivity",
        title: "Gentle Inactivity Check-In",
        message: msg,
        status: "triggered",
        metadata: { inactivity_minutes: mins },
      },
    });
    const evId = evRes.ok && evRes.data.event ? evRes.data.event.id : null;

    const speechRes = playBuzzerThenSpeak(pack.inactivity);
    showBrowserNotification("CognitivePath Gentle Check-In", msg, "/navigation");

    openAlertModal({
      modalType: "inactivity",
      badge: { text: "Inactivity Reminder", cls: "badge-navy" },
      title: "Need a hand continuing?",
      message: msg,
      voiceNote: speechRes.ok ? "" : speechRes.reason,
      emergencyContact: {
        name: state.settings.emergency_contact_name,
        relation: state.settings.emergency_contact_relation,
        phone: state.settings.emergency_contact_phone,
      },
      buttons: [
        {
          label: "Resume Navigation",
          cls: "btn-primary",
          onClick: async () => {
            recordActivity();
            if (evId) await CP.apiFetch(`/api/alerts/events/${evId}`, { method: "PATCH", body: { status: "resumed" } });
            if (window.location.pathname !== "/navigation") window.location.href = "/navigation";
          },
        },
        {
          label: "Dismiss",
          cls: "btn-outline",
          onClick: async () => {
            recordActivity();
            if (evId) await CP.apiFetch(`/api/alerts/events/${evId}`, { method: "PATCH", body: { status: "dismissed" } });
          },
        },
      ],
    });
  }

  /* ---------------- C. Verified Indoor Route Deviation Alert ---------------- */
  async function triggerDeviationAlert({ landmark, buildingId = null, onGuideBack = null, onRecalculate = null }) {
    if (!state.loaded) await reload();
    if (!state.settings.deviation_enabled) return { shown: false, reason: "disabled" };
    if (state.activeModal && state.activeModalType === "deviation") {
      return { shown: false, reason: "already_active" };
    }
    const nowMs = Date.now();
    if (state.lastDeviationAlertAt && nowMs - state.lastDeviationAlertAt < DEVIATION_REPEAT_GUARD_MS) {
      return { shown: false, reason: "cooldown" };
    }
    state.lastDeviationAlertAt = nowMs;

    const lang = baseLang(state.settings.preferred_language || "en");
    const pack = MOTHER_TONGUE_TEXT[lang] || MOTHER_TONGUE_TEXT.en;
    const lmName = (landmark && landmark.name) || "a verified landmark";
    const floorLabel = (landmark && landmark.floor_label) || "";
    const msg = `Verified landmark detected at ${lmName}${floorLabel ? ` (${floorLabel})` : ""}, which is off your planned indoor route. Choose Guide Me Back to return safely or recalculate your route.`;

    const evRes = await CP.apiFetch("/api/alerts/events", {
      method: "POST",
      body: {
        alert_type: "deviation",
        title: `Route Deviation at ${lmName}`,
        message: msg,
        status: "triggered",
        building_id: buildingId || (landmark && landmark.building_id) || null,
        node_id: (landmark && landmark.node_id) || null,
        metadata: { source: "Camera Landmark Identified" },
      },
    });
    const evId = evRes.ok && evRes.data.event ? evRes.data.event.id : null;

    const speechRes = playBuzzerThenSpeak(pack.deviation, { urgent: true });
    showBrowserNotification("Route Deviation Detected", msg, "/navigation");

    openAlertModal({
      modalType: "deviation",
      badge: { text: "Route Deviation Alert", cls: "badge-danger" },
      title: "Off Planned Indoor Route",
      message: msg,
      voiceNote: speechRes.ok ? "" : speechRes.reason,
      emergencyContact: {
        name: state.settings.emergency_contact_name,
        relation: state.settings.emergency_contact_relation,
        phone: state.settings.emergency_contact_phone,
      },
      buttons: [
        {
          label: "↩ Guide Me Back",
          cls: "btn-primary",
          onClick: async () => {
            if (evId) await CP.apiFetch(`/api/alerts/events/${evId}`, { method: "PATCH", body: { status: "guide_back" } });
            if (typeof onGuideBack === "function") await onGuideBack();
          },
        },
        {
          label: "Recalculate Route",
          cls: "btn-amber",
          onClick: async () => {
            if (evId) await CP.apiFetch(`/api/alerts/events/${evId}`, { method: "PATCH", body: { status: "rerouted" } });
            if (typeof onRecalculate === "function") await onRecalculate();
          },
        },
        {
          label: "Dismiss",
          cls: "btn-outline",
          onClick: async () => {
            if (evId) await CP.apiFetch(`/api/alerts/events/${evId}`, { method: "PATCH", body: { status: "dismissed" } });
          },
        },
      ],
    });
    return { shown: true, eventId: evId };
  }

  async function reload() {
    const res = await CP.apiFetch("/api/alerts/bundle");
    if (!res.ok) return false;
    state.settings = { ...DEFAULT_SETTINGS, ...(res.data.settings || {}) };
    state.reminders = res.data.reminders || [];
    state.loaded = true;
    return true;
  }

  function startMonitors() {
    if (tickTimer) clearInterval(tickTimer);
    if (syncTimer) clearInterval(syncTimer);
    tickTimer = setInterval(() => {
      checkScheduledReminders();
      checkInactivity();
    }, 15000);
    // Periodically refresh SQLite settings/reminders so caregiver edits apply quickly
    syncTimer = setInterval(reload, 60000);
  }

  document.addEventListener("DOMContentLoaded", async () => {
    ["mousemove", "keydown", "touchstart", "click", "scroll"].forEach((ev) => {
      document.addEventListener(ev, recordActivity, { passive: true });
    });
    // Unlock Web Audio cleanly on first user interaction
    document.addEventListener("pointerdown", () => ensureAudioContext(), { once: true, passive: true });
    if ("speechSynthesis" in window) {
      window.speechSynthesis.getVoices();
    }
    await reload();
    startMonitors();
    checkScheduledReminders();
  });

  return {
    MOTHER_TONGUE_TEXT,
    getSettings: () => ({ ...state.settings }),
    reload,
    recordActivity,
    playBuzzer,
    playBuzzerThenSpeak,
    getBuzzerPattern,
    speakMotherTongue,
    getVoiceStatus,
    getLanguageLabel,
    makeVoiceKey,
    baseLang,
    requestNotificationPermission,
    triggerDeviationAlert,
    openAlertModal,
    closeAlertModal,
  };
})();
