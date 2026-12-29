/* CognitivePath Live Navigation, Voice Guidance & Camera Landmark Controller */
(function () {
  const init = window.CP_NAV_INIT || {};
  const VOICE_PREFS_KEY = "cp_voice_prefs_v2";
  const INDOOR_STATE_KEY = "cp_indoor_nav_state_v1";
  const INDOOR_CACHE_KEY = "cp_indoor_graph_cache_v1";
  const PRIORITY_LANGS = [
    { code: "en", label: "English" },
    { code: "ta", label: "Tamil (தமிழ்)" },
    { code: "te", label: "Telugu (తెలుగు)" },
    { code: "hi", label: "Hindi (हिन्दी)" },
  ];
  const RECOGNITION_LOCALES = {
    en: "en-IN",
    ta: "ta-IN",
    te: "te-IN",
    hi: "hi-IN",
  };
  const SAMPLE_SENTENCES = {
    en: "Hello. CognitivePath navigation is ready.",
    te: "నమస్కారం. కాగ్నిటివ్ పాత్ నావిగేషన్ సిద్ధంగా ఉంది.",
    hi: "नमस्ते। कॉग्निटिव पाथ नेविगेशन तैयार है।",
    ta: "வணக்கம். காக்னிட்டிவ் பாத் வழிசெலுத்தல் தயாராக உள்ளது.",
    kn: "ಕಾಗ್ನಿಟಿವ್‌ಪಾತ್ ಧ್ವನಿ ಮಾರ್ಗದರ್ಶನ ಸಿದ್ಧವಾಗಿದೆ. ದಯವಿಟ್ಟು ನೇರವಾಗಿ ಮುಂದುವರಿದು ಮುಂದಿನ ಕಾರಿಡಾರ್‌ನಲ್ಲಿ ಎಡಕ್ಕೆ ತಿರುಗಿ.",
    ml: "കോഗ്നിറ്റീവ്പാത്ത് വോയ്സ് ഗൈഡൻസ് തയ്യാറാണ്. ദയവായി നേരെ മുന്നോട്ട് പോയി അടുത്ത ഇടനാഴിയിൽ ഇടത്തോട്ട് തിരിയുക.",
    mr: "कॉग्निटिव्हपाथ व्हॉईस मार्गदर्शन तयार आहे. कृपया सरळ पुढे जा आणि पुढच्या कॉरिडॉरमध्ये डावीकडे वळा.",
    bn: "কগনিটিভপাথ ভয়েস গাইডেন্স প্রস্তুত। অনুগ্রহ করে সোজা এগিয়ে যান এবং পরবর্তী করিডোরে বাম দিকে ঘুরুন।",
    es: "La guía de voz de CognitivePath está lista. Siga recto y gire a la izquierda en el próximo pasillo.",
    fr: "Le guidage vocal CognitivePath est prêt. Continuez tout droit, puis tournez à gauche au prochain couloir.",
    de: "Die CognitivePath-Sprachführung ist bereit. Gehen Sie geradeaus und biegen Sie im nächsten Flur links ab.",
    it: "La guida vocale di CognitivePath è pronta. Proseguite dritto e girate a sinistra al prossimo corridoio.",
    pt: "A orientação por voz do CognitivePath está pronta. Siga em frente e vire à esquerda no próximo corredor.",
    ar: "التوجيه الصوتي من CognitivePath جاهز. تابع السير للأمام ثم انعطف يسارا عند الممر التالي.",
    ja: "コグニティブパスの音声案内が準備できました。まっすぐ進んで、次の廊下を左に曲がってください。",
    zh: "CognitivePath 语音导航已就绪。请直走，然后在下一个走廊向左转。",
    ko: "코그니티브패스 음성 안내가 준비되었습니다. 직진한 다음 다음 복도에서 왼쪽으로 도세요.",
    ru: "Голосовая навигация CognitivePath готова. Идите прямо, затем поверните налево в следующем коридоре.",
  };

  const state = {
    buildings: [],
    indoorStatus: null,
    floors: [],
    rooms: [],
    currentFloorId: null,
    startSource: init.start_source || "Indoor Location Unavailable",
    primaryRoute: null,
    alternatives: [],
    activeRoute: null,
    routeKey: "",
    spokenSteps: new Set(),
    sessionId: null,
    stepIndex: 0,
    navStatus: "idle", // idle | active | paused | completed | stopped
    voiceMuted: init.voice_enabled === 0,
    voiceSupported: typeof window !== "undefined" && "speechSynthesis" in window && "SpeechSynthesisUtterance" in window,
    voices: [],
    selectedLanguage: "",
    selectedVoiceKey: "",
    speechRate: 0.95,
    speechVolume: 1.0,
    cameraStream: null,
    cameraDevices: [],
    cameraIndex: 0,
    facingMode: "environment",
    scanningActive: false,
    scanInFlight: false,
    lastScannedQr: "",
    lastScannedAt: 0,
    currentNodeId: null,
  };

  let map = null;
  let scanTimer = null;
  let voiceLoadTimer = null;
  let speechTimer = null;
  let speechSeq = 0;
  let activeRecognition = null;
  const els = {};

  function cacheEls() {
    state.buildingSearchQuery = "";
    state.destSearchQuery = "";
    state.destCategoryFilter = "all";
    state.destFloorFilter = "all";
    state.demoModeActive = false;

    [
      "nav-building", "nav-building-meta", "nav-start", "nav-end", "nav-accessible",
      "btn-launch-demo-indoor", "demo-mode-banner", "btn-demo-multifloor", "btn-demo-wrong-turn", "btn-exit-demo-indoor",
      "indoor-building-search", "indoor-building-list", "indoor-bldg-count",
      "indoor-start-card", "indoor-manual-fallback", "start-verified-badge",
      "position-confidence-pill", "btn-toggle-live-tracking",
      "indoor-loc-headline", "indoor-loc-method", "cur-bldg-label", "cur-floor-label", "cur-room-label",
      "btn-start-opt-qr", "btn-start-opt-detect",
      "indoor-detect-status", "indoor-dest-search", "indoor-dest-floor-filters", "indoor-dest-filters", "indoor-dest-list",
      "indoor-ext-search", "indoor-ext-cat", "indoor-ext-count", "indoor-ext-status", "indoor-ext-list", "btn-indoor-find-nearby",
      "indoor-nearby-card", "indoor-empty-map-callout", "btn-empty-try-demo", "indoor-floor-map-card", "indoor-discovery-map", "btn-back-to-discovery",
      "btn-need-help-top", "ctrl-need-help", "help-sos-modal", "help-share-location", "help-contact-box",
      "help-alert-result", "btn-help-scan-qr", "btn-help-send-alert", "btn-help-repeat-step", "btn-help-guide-back", "btn-help-close",
      "btn-voice-dest-search", "indoor-voice-search-note", "indoor-fav-wrap", "indoor-fav-list",
      "journey-overview-strip",
      "flow-step-building", "flow-step-start", "flow-step-dest", "flow-step-route",
      "btn-calc-route", "btn-swap", "route-error", "route-options",
      "nav-source-badge", "nav-status-pill", "nav-voice-mute-top",
      "voice-status-badge", "voice-status-note", "btn-voice-toggle",
      "btn-voice-test", "voice-lang-select", "voice-select", "voice-rate", "voice-rate-val",
      "voice-volume", "voice-volume-val", "voice-active-info",
      "floor-tabs", "zoom-in", "zoom-out", "zoom-reset", "zoom-label",
      "room-inspector", "steps-card", "steps-summary", "steps-list",
      "guidance-box", "guidance-step-tag", "guidance-floor-tag", "guidance-dest-floor-tag",
      "guidance-remaining-tag", "guidance-state-tag", "guidance-instruction",
      "guidance-direction-icon", "guidance-next-landmark", "guidance-next-instruction", "ctrl-focus-mode",
      "guidance-progress-fill", "guidance-progressbar",
      "ctrl-start", "ctrl-prev", "ctrl-next", "ctrl-pause", "ctrl-repeat", "ctrl-rescan-qr",
      "ctrl-mute", "ctrl-reroute", "ctrl-save-route", "ctrl-guide-back", "ctrl-arrive", "ctrl-stop", "reroute-banner",
      "block-modal", "block-segment-select", "block-modal-cancel", "block-modal-confirm",
      "camera-video", "camera-placeholder", "camera-reticle", "camera-canvas",
      "camera-status-badge", "camera-device-label", "camera-detected-landmark",
      "btn-cam-start", "btn-cam-scan", "btn-cam-switch", "btn-cam-stop",
      "btn-cam-capture", "btn-cam-describe", "indoor-capabilities-live", "landmark-upload",
      "manual-sign-input", "btn-manual-sign", "camera-result",
    ].forEach((id) => { els[id] = document.getElementById(id); });
  }

  /* ---------------- Voice Guidance (Web Speech API) ---------------- */
  function baseLang(langTag) {
    return String(langTag || "").toLowerCase().replace("_", "-").split("-")[0] || "unknown";
  }

  function makeVoiceKey(v) {
    return `${v.voiceURI || ""}||${v.name || ""}||${v.lang || ""}`;
  }

  function languageDisplayName(code) {
    const preset = PRIORITY_LANGS.find((l) => l.code === code);
    if (preset) return preset.label;
    try {
      if (typeof Intl !== "undefined" && Intl.DisplayNames) {
        const dn = new Intl.DisplayNames(["en"], { type: "language" });
        const label = dn.of(code);
        if (label && label.toLowerCase() !== code.toLowerCase()) return label;
      }
    } catch (_) {}
    return code.toUpperCase();
  }

  function getLiveVoices() {
    if (!state.voiceSupported) return [];
    return window.speechSynthesis.getVoices() || [];
  }

  function loadVoicePrefs() {
    try {
      const saved = JSON.parse(localStorage.getItem(VOICE_PREFS_KEY) || "null");
      if (saved && typeof saved === "object") {
        if (typeof saved.muted === "boolean") state.voiceMuted = saved.muted;
        if (typeof saved.language === "string") state.selectedLanguage = saved.language;
        if (typeof saved.voiceKey === "string") state.selectedVoiceKey = saved.voiceKey;
        if (Number.isFinite(Number(saved.rate))) {
          state.speechRate = Math.max(0.6, Math.min(1.5, Number(saved.rate)));
        }
        if (Number.isFinite(Number(saved.volume))) {
          state.speechVolume = Math.max(0, Math.min(1, Number(saved.volume)));
        }
      }
    } catch (_) {}
    if (els["voice-rate"]) {
      els["voice-rate"].value = String(state.speechRate);
      els["voice-rate-val"].textContent = `${state.speechRate.toFixed(2)}×`;
    }
    if (els["voice-volume"]) {
      els["voice-volume"].value = String(state.speechVolume);
      els["voice-volume-val"].textContent = `${Math.round(state.speechVolume * 100)}%`;
    }
  }

  function saveVoicePrefs() {
    if (window.CPVoice && typeof window.CPVoice.savePrefs === "function") {
      window.CPVoice.savePrefs({
        muted: state.voiceMuted,
        language: state.selectedLanguage,
        voiceKey: state.selectedVoiceKey,
        rate: state.speechRate,
        volume: state.speechVolume,
      });
      return;
    }
    try {
      localStorage.setItem(
        VOICE_PREFS_KEY,
        JSON.stringify({
          muted: state.voiceMuted,
          language: state.selectedLanguage,
          voiceKey: state.selectedVoiceKey,
          rate: state.speechRate,
          volume: state.speechVolume,
        })
      );
    } catch (_) {}
  }

  function setVoiceBadge(text, cls = "badge-teal", noteText = "") {
    if (els["voice-status-badge"]) {
      els["voice-status-badge"].className = `badge ${cls}`;
      els["voice-status-badge"].innerHTML = `<span class="badge-dot"></span>${CP.escapeHtml(text)}`;
    }
    if (els["voice-status-note"]) {
      if (noteText) {
        els["voice-status-note"].textContent = noteText;
        els["voice-status-note"].style.display = "flex";
      } else {
        els["voice-status-note"].style.display = "none";
      }
    }
  }

  function updateActiveVoiceInfo(voice, extra = "") {
    if (!els["voice-active-info"]) return;
    if (!state.voiceSupported) {
      els["voice-active-info"].textContent = "Active voice: Web Speech API not supported in this browser.";
      return;
    }
    if (!voice) {
      const langLabel = state.selectedLanguage ? languageDisplayName(state.selectedLanguage) : "selected language";
      els["voice-active-info"].textContent = `Active voice: None installed for ${langLabel}. Speech will not switch languages silently.`;
      return;
    }
    const mode = voice.localService ? "Local" : "Online";
    els["voice-active-info"].textContent =
      `Active voice: ${voice.name} · lang: ${voice.lang} (${mode})` +
      (extra ? ` · ${extra}` : "");
  }

  function voiceMatchesLang(v, langCode) {
    if (!v || !langCode) return true;
    if (window.CPVoice && typeof window.CPVoice.matchesLanguage === "function") {
      return window.CPVoice.matchesLanguage(v, langCode);
    }
    return baseLang(v.lang) === baseLang(langCode);
  }

  function getVoicesForLanguage(langCode) {
    const live = getLiveVoices();
    if (!langCode) return live;
    return live
      .filter((v) => voiceMatchesLang(v, langCode))
      .sort((a, b) => (a.name || "").localeCompare(b.name || ""));
  }

  // Always returns the LIVE SpeechSynthesisVoice object from speechSynthesis.getVoices()
  function getExactSelectedVoice() {
    const live = getLiveVoices();
    if (!live.length) return null;

    if (state.selectedVoiceKey) {
      const exact = live.find((v) => makeVoiceKey(v) === state.selectedVoiceKey);
      if (exact && (!state.selectedLanguage || voiceMatchesLang(exact, state.selectedLanguage))) {
        return exact;
      }
    }

    // Only pick another voice if it strictly matches the user's selected language (never cross-language fallback!)
    if (state.selectedLanguage) {
      const langMatches = live.filter((v) => voiceMatchesLang(v, state.selectedLanguage));
      if (!langMatches.length) return null;
      return langMatches.find((v) => v.default) || langMatches[0];
    }

    return null;
  }

  function renderVoiceDropdownForLanguage(preserveChoice = true) {
    const langVoices = getVoicesForLanguage(state.selectedLanguage);
    const langLabel = languageDisplayName(state.selectedLanguage || "en");

    if (!langVoices.length) {
      state.selectedVoiceKey = "";
      els["voice-select"].innerHTML = `<option value="">No ${CP.escapeHtml(langLabel)} voice installed</option>`;
      els["voice-select"].disabled = true;
      els["btn-voice-test"].disabled = true;
      updateActiveVoiceInfo(null);
      const osHint = ["ta", "te", "hi"].includes(state.selectedLanguage)
        ? ` On Windows, install the ${langLabel} Text-to-Speech pack in Settings → Time & language → Language & region, or open CognitivePath in Microsoft Edge (built-in online Natural voices).`
        : "";
      setVoiceBadge(
        "Voice Unavailable",
        "badge-amber",
        `No speech voice is exposed by this browser for ${langLabel} (${RECOGNITION_LOCALES[state.selectedLanguage] || state.selectedLanguage}). CognitivePath will NOT silently switch to another language.${osHint}`
      );
      return;
    }

    let chosen = preserveChoice ? getExactSelectedVoice() : null;
    if (!chosen) {
      chosen = langVoices.find((v) => v.default) || langVoices[0];
    }
    state.selectedVoiceKey = makeVoiceKey(chosen);

    els["voice-select"].disabled = false;
    els["btn-voice-test"].disabled = false;
    els["voice-select"].innerHTML = langVoices.map((v) => {
      const key = makeVoiceKey(v);
      const sel = key === state.selectedVoiceKey ? "selected" : "";
      const tag = v.localService ? "Local" : "Online";
      return `<option value="${CP.escapeHtml(key)}" ${sel}>${CP.escapeHtml(v.name)} (${CP.escapeHtml(v.lang)} · ${tag})</option>`;
    }).join("");

    updateActiveVoiceInfo(chosen);
    if (state.voiceMuted) {
      setVoiceBadge("Voice Off", "badge-grey", "");
    } else {
      setVoiceBadge("Ready", "badge-teal", "");
    }
  }

  function populateVoices() {
    if (!state.voiceSupported) {
      els["voice-lang-select"].innerHTML = `<option value="">Speech synthesis not supported</option>`;
      els["voice-lang-select"].disabled = true;
      els["voice-select"].innerHTML = `<option value="">Speech synthesis not supported</option>`;
      els["voice-select"].disabled = true;
      els["btn-voice-test"].disabled = true;
      els["btn-voice-toggle"].disabled = true;
      els["nav-voice-mute-top"].disabled = true;
      els["ctrl-mute"].disabled = true;
      updateActiveVoiceInfo(null);
      setVoiceBadge(
        "Unsupported",
        "badge-danger",
        "Your browser does not support the Web Speech API (speechSynthesis). Visual step-by-step directions remain fully available."
      );
      return;
    }

    state.voices = getLiveVoices();
    if (!state.voices.length) {
      els["voice-lang-select"].innerHTML = `<option value="">No voices returned yet…</option>`;
      els["voice-select"].innerHTML = `<option value="">Waiting for browser voices…</option>`;
      els["btn-voice-test"].disabled = true;
      updateActiveVoiceInfo(null);
      if (state.voiceMuted) {
        setVoiceBadge("Voice Off", "badge-grey", "Voice guidance is muted. Visual directions remain active.");
      } else {
        setVoiceBadge(
          "No Voices Listed",
          "badge-amber",
          "No speech voices have loaded from this browser yet. Please wait a moment or check OS/browser speech settings."
        );
      }
      return;
    }

    // Group installed voices by base language code
    const langCounts = new Map();
    state.voices.forEach((v) => {
      const code = baseLang(v.lang);
      langCounts.set(code, (langCounts.get(code) || 0) + 1);
    });

    // Always list English, Telugu, Hindi first, followed by all other installed languages
    const orderedCodes = [];
    PRIORITY_LANGS.forEach((p) => {
      if (!orderedCodes.includes(p.code)) orderedCodes.push(p.code);
    });
    const extraCodes = [...langCounts.keys()]
      .filter((c) => !orderedCodes.includes(c))
      .sort((a, b) => languageDisplayName(a).localeCompare(languageDisplayName(b)));
    orderedCodes.push(...extraCodes);

    // Choose initial language only if none is saved yet
    if (!state.selectedLanguage) {
      const savedKeyMatch = state.selectedVoiceKey
        ? state.voices.find((v) => makeVoiceKey(v) === state.selectedVoiceKey)
        : null;
      if (savedKeyMatch) {
        state.selectedLanguage = baseLang(savedKeyMatch.lang);
      } else {
        state.selectedLanguage = langCounts.has("en") ? "en" : [...langCounts.keys()][0];
      }
    }

    els["voice-lang-select"].disabled = false;
    els["voice-lang-select"].innerHTML = orderedCodes.map((code) => {
      const count = langCounts.get(code) || 0;
      const label = languageDisplayName(code);
      const sel = code === state.selectedLanguage ? "selected" : "";
      const suffix = count > 0
        ? `${count} voice${count === 1 ? "" : "s"}`
        : "Not installed";
      return `<option value="${CP.escapeHtml(code)}" ${sel}>${CP.escapeHtml(label)} [${CP.escapeHtml(code)}] — ${suffix}</option>`;
    }).join("");

    renderVoiceDropdownForLanguage(true);
  }

  function initVoiceEngine() {
    loadVoicePrefs();
    updateMuteButtons();
    if (!state.voiceSupported) {
      populateVoices();
      return;
    }

    populateVoices();
    if ("addEventListener" in window.speechSynthesis) {
      window.speechSynthesis.addEventListener("voiceschanged", populateVoices);
    } else {
      window.speechSynthesis.onvoiceschanged = populateVoices;
    }
    // Retry briefly for Chromium / mobile Safari async voice loading
    let attempts = 0;
    voiceLoadTimer = setInterval(() => {
      attempts += 1;
      if (getLiveVoices().length > 0 && attempts >= 2) {
        clearInterval(voiceLoadTimer);
        voiceLoadTimer = null;
        return;
      }
      if (attempts >= 8) {
        clearInterval(voiceLoadTimer);
        voiceLoadTimer = null;
        return;
      }
      populateVoices();
    }, 450);

    window.addEventListener("pagehide", cancelSpeech);
    window.addEventListener("beforeunload", cancelSpeech);
  }

  function cancelSpeech() {
    speechSeq += 1;
    if (speechTimer) {
      clearTimeout(speechTimer);
      speechTimer = null;
    }
    if (window.CPVoice) {
      window.CPVoice.stop();
      return;
    }
    if (!state.voiceSupported) return;
    try {
      window.speechSynthesis.cancel();
    } catch (_) {}
  }

  function speak(text, opts = {}) {
    const force = Boolean(opts.force);
    const stepKey = opts.stepKey || null;
    if (!text) return false;
    if (state.voiceMuted && !opts.ignoreMute) return false;
    if (window.CPVoice) {
      if (stepKey && !force && state.spokenSteps.has(stepKey)) return false;
      if (stepKey) state.spokenSteps.add(stepKey);
      const mySeq = ++speechSeq;
      window.CPVoice.speak(String(text), {
        language: state.selectedLanguage || undefined,
        voiceKey: state.selectedVoiceKey || "",
        rate: state.speechRate,
        volume: state.speechVolume,
        ignoreMute: Boolean(opts.ignoreMute),
        onStart: (info) => {
          if (mySeq !== speechSeq) return;
          setVoiceBadge("Speaking…", "badge-amber", info.usedFallback ? info.fallbackReason : "");
          const liveV = getExactSelectedVoice();
          if (liveV) updateActiveVoiceInfo(liveV, `verified · ${info.rate.toFixed(2)}× · ${Math.round(info.volume * 100)}%`);
        },
        onEnd: () => {
          if (mySeq !== speechSeq) return;
          setVoiceBadge(state.voiceMuted ? "Voice Off" : "Ready", state.voiceMuted ? "badge-grey" : "badge-teal", "");
        },
        onError: (info) => {
          if (mySeq !== speechSeq) return;
          if (info.error === "muted" || info.error === "canceled" || info.error === "interrupted") return;
          if (info.error === "not-allowed") {
            setVoiceBadge("Tap to Enable Audio", "badge-amber", info.reason);
          } else {
            setVoiceBadge("Audio Error", "badge-danger", info.reason || "Unable to play speech.");
          }
          if (force) CP.toast(info.reason || "Voice playback failed.", "warn");
        },
      });
      return true;
    }
    if (!state.voiceSupported) {
      if (force) CP.toast("Web Speech API is not supported in this browser.", "warn");
      return false;
    }
    // Speak each navigation instruction only once automatically per route
    if (stepKey && !force && state.spokenSteps.has(stepKey)) {
      return false;
    }

    // Retrieve the EXACT live voice object for the selected language — never silently switch languages!
    const exactVoice = getExactSelectedVoice();
    if (!exactVoice) {
      const langLabel = languageDisplayName(state.selectedLanguage || "");
      updateActiveVoiceInfo(null);
      setVoiceBadge(
        "Language Unavailable",
        "badge-amber",
        `Cannot speak because no ${langLabel} voice is installed in this browser. No fallback language was substituted.`
      );
      if (force) {
        CP.toast(`No voice installed for ${langLabel}.`, "warn");
      }
      return false;
    }

    const mySeq = ++speechSeq;
    if (speechTimer) {
      clearTimeout(speechTimer);
      speechTimer = null;
    }

    if (stepKey) {
      state.spokenSteps.add(stepKey);
    }

    try {
      window.speechSynthesis.cancel();
    } catch (_) {}

    // Small delay after cancel() ensures Microsoft Edge / Chrome online voices actually switch cleanly
    speechTimer = setTimeout(() => {
      if (mySeq !== speechSeq) return;
      try {
        if (window.speechSynthesis.paused) {
          window.speechSynthesis.resume();
        }
        // Re-fetch live voice right before speak() to guarantee fresh browser object identity
        const liveVoice = getExactSelectedVoice();
        if (!liveVoice) {
          updateActiveVoiceInfo(null);
          return;
        }
        const utter = new SpeechSynthesisUtterance(String(text));
        utter.voice = liveVoice;
        utter.lang = liveVoice.lang;
        utter.rate = state.speechRate;
        utter.volume = state.speechVolume;
        utter.pitch = 1.0;

        utter.onstart = () => {
          if (mySeq !== speechSeq) return;
          setVoiceBadge("Speaking…", "badge-amber", "");
          updateActiveVoiceInfo(liveVoice, `rate ${state.speechRate.toFixed(2)}× · vol ${Math.round(state.speechVolume * 100)}%`);
        };
        utter.onend = () => {
          if (mySeq !== speechSeq) return;
          setVoiceBadge(state.voiceMuted ? "Voice Off" : "Ready", state.voiceMuted ? "badge-grey" : "badge-teal", "");
        };
        utter.onerror = (ev) => {
          if (mySeq !== speechSeq) return;
          const err = (ev && ev.error) || "";
          if (err === "canceled" || err === "interrupted") return;
          if (err === "not-allowed") {
            setVoiceBadge(
              "Tap to Enable Audio",
              "badge-amber",
              "Browser autoplay blocked speech output. Tap Test Selected Voice or Start Navigation directly to enable audio."
            );
          } else {
            setVoiceBadge(
              "Audio Error",
              "badge-danger",
              `Voice "${liveVoice.name}" (${liveVoice.lang}) reported error: ${err || "unavailable"}.`
            );
          }
        };

        updateActiveVoiceInfo(liveVoice, `assigned to utterance`);
        window.speechSynthesis.speak(utter);
      } catch (_) {
        setVoiceBadge("Audio Error", "badge-danger", "Unable to start speech synthesis on this device.");
      }
    }, 45);
    return true;
  }

  function updateMuteButtons() {
    const off = state.voiceMuted;
    const topLabel = off ? "🔇 Voice Off" : "🔊 Voice On";
    if (els["nav-voice-mute-top"]) {
      els["nav-voice-mute-top"].textContent = topLabel;
      els["nav-voice-mute-top"].setAttribute("aria-pressed", String(!off));
    }
    if (els["btn-voice-toggle"]) {
      els["btn-voice-toggle"].textContent = topLabel;
      els["btn-voice-toggle"].className = off ? "btn btn-outline btn-sm" : "btn btn-primary btn-sm";
      els["btn-voice-toggle"].setAttribute("aria-pressed", String(!off));
    }
    if (els["ctrl-mute"]) {
      els["ctrl-mute"].textContent = off ? "🔇 Unmute" : "🔊 Mute";
      els["ctrl-mute"].setAttribute("aria-pressed", String(!off));
    }
    if (state.voiceSupported && getExactSelectedVoice()) {
      setVoiceBadge(off ? "Voice Off" : "Ready", off ? "badge-grey" : "badge-teal", "");
    }
  }

  function toggleVoiceEnabled() {
    state.voiceMuted = !state.voiceMuted;
    if (window.CPVoice) window.CPVoice.setMuted(state.voiceMuted);
    if (state.voiceMuted) {
      cancelSpeech();
    }
    saveVoicePrefs();
    updateMuteButtons();
    CP.apiFetch("/api/auth/preferences", {
      method: "PATCH",
      body: { voice_enabled: state.voiceMuted ? 0 : 1 },
    }).catch(() => {});
    CP.toast(state.voiceMuted ? "Voice guidance turned off." : "Voice guidance turned on.");
  }

  function testVoice() {
    if (!state.voiceSupported) {
      CP.toast("Speech synthesis is not supported in this browser.", "warn");
      return;
    }
    const exactVoice = getExactSelectedVoice();
    if (!exactVoice) {
      const langLabel = languageDisplayName(state.selectedLanguage || "");
      setVoiceBadge(
        "Language Unavailable",
        "badge-amber",
        `No speech voice is installed for ${langLabel} (${state.selectedLanguage}). CognitivePath will not switch languages silently.`
      );
      CP.toast(`No voice installed for ${langLabel}.`, "warn");
      return;
    }

    const code = baseLang(exactVoice.lang);
    const sampleText =
      SAMPLE_SENTENCES[code] ||
      `CognitivePath voice test using ${exactVoice.name} in ${languageDisplayName(code)}.`;

    if (state.voiceMuted) {
      setVoiceBadge("Voice Off", "badge-amber", "Voice is currently Off. Testing selected voice directly.");
    }
    speak(sampleText, { force: true, ignoreMute: true });
  }

  function computeRouteKey(route) {
    if (!route || !route.node_ids) return "";
    return `${route.route_id || "r"}:${route.node_ids.join("-")}:${route.total_distance_m}`;
  }

  function setSourceBadge(source) {
    state.startSource = source;
    els["nav-source-badge"].className = `badge ${CP.sourceBadgeClass(source)}`;
    els["nav-source-badge"].innerHTML = `<span class="badge-dot"></span>${CP.escapeHtml(source)}`;
    if (els["start-verified-badge"]) {
      const isDemo = source === "Simulated Demo Position";
      const ok = source === "Camera Landmark Identified" || source === "BLE Beacon Detected" || source === "Wi-Fi Position Detected" || source === "Wi-Fi RTT Detected";
      const manual = source === "Manually Selected";
      els["start-verified-badge"].className = `badge ${isDemo ? "badge-amber" : (ok ? "badge-teal" : (manual ? "badge-amber" : "badge-grey"))}`;
      els["start-verified-badge"].textContent = isDemo
        ? "DEMO · Simulated"
        : (ok ? (source === "Camera Landmark Identified" ? "QR Verified" : "Auto Verified") : (manual ? "Manual Start" : "Not Verified"));
    }
    updateCurrentIndoorSummary();
    updateFlowStrip();
  }

  function setPositionConfidence(level, score = null) {
    state.positionConfidence = level || "unavailable";
    const pill = els["position-confidence-pill"];
    if (!pill) return;
    const pct = score !== null && Number.isFinite(Number(score)) ? ` (${Math.round(Number(score) * 100)}%)` : "";
    if (level === "accurate") {
      pill.className = "badge badge-teal";
      pill.textContent = `Confidence: Accurate${pct}`;
    } else if (level === "approximate") {
      pill.className = "badge badge-amber";
      pill.textContent = `Confidence: Approximate${pct}`;
    } else {
      pill.className = "badge badge-grey";
      pill.textContent = "Confidence: Unavailable";
    }
  }

  function updateCurrentIndoorSummary(headlineOverride = "") {
    const bid = Number(els["nav-building"] && els["nav-building"].value || 0);
    const b = state.buildings.find((x) => x.id === bid);
    const startId = Number(els["nav-start"] && els["nav-start"].value || 0);
    const startRoom = state.rooms.find((r) => r.node_id === startId);
    const curFloor = state.floors.find((f) => f.id === (startRoom ? startRoom.floor_id : state.currentFloorId));

    if (els["cur-bldg-label"]) els["cur-bldg-label"].textContent = b ? b.name : "—";
    if (els["cur-floor-label"]) els["cur-floor-label"].textContent = startRoom ? startRoom.floor_label : (curFloor ? curFloor.label : "—");
    if (els["cur-room-label"]) {
      if (startRoom) {
        els["cur-room-label"].textContent = startRoom.name;
      } else if (state.activeRoute && startId) {
        const n = state.activeRoute.nodes.find((x) => x.id === startId);
        els["cur-room-label"].textContent = n ? n.label : "Identified Node";
      } else {
        els["cur-room-label"].textContent = "Not identified yet";
      }
    }
    if (els["indoor-loc-method"]) {
      els["indoor-loc-method"].textContent = state.startSource === "Indoor Location Unavailable" ? "Waiting" : state.startSource;
    }
    if (els["indoor-loc-headline"]) {
      if (headlineOverride) {
        els["indoor-loc-headline"].textContent = headlineOverride;
      } else if (startRoom && b) {
        els["indoor-loc-headline"].textContent = `${startRoom.name} · ${startRoom.floor_label}`;
      } else if (b) {
        els["indoor-loc-headline"].textContent = `Inside ${b.name} — scan a QR code for your exact position`;
      } else {
        els["indoor-loc-headline"].textContent = "Indoor position not detected yet";
      }
    }
  }

  function renderJourneyOverview() {
    const strip = els["journey-overview-strip"];
    if (!strip) return;
    if (!state.activeRoute || !state.activeRoute.floors_visited || !state.activeRoute.floors_visited.length) {
      strip.style.display = "none";
      strip.innerHTML = "";
      return;
    }
    const route = state.activeRoute;
    const floors = route.floors_visited;
    let html = `<span class="text-xs" style="font-weight:700;color:var(--text-muted);margin-right:4px;">Journey:</span>`;
    floors.forEach((f, idx) => {
      const activeCls = f.floor_id === state.currentFloorId ? " active" : "";
      html += `<button type="button" class="journey-floor-pill${activeCls}" data-journey-floor="${f.floor_id}">${CP.escapeHtml(f.label)}</button>`;
      if (idx < floors.length - 1) {
        const nextF = floors[idx + 1];
        const seg = (route.segments || []).find(
          (s) => s.from_floor_id === f.floor_id && s.to_floor_id === nextF.floor_id
        );
        const via = seg && seg.edge_type === "lift" ? "↕ Elevator" : "↕ Stairs";
        html += `<span class="journey-connector">→ ${via} →</span>`;
      }
    });
    strip.innerHTML = html;
    strip.style.display = "flex";
    strip.querySelectorAll("[data-journey-floor]").forEach((btn) => {
      btn.addEventListener("click", () => loadFloorMap(Number(btn.dataset.journeyFloor)));
    });
  }

  function updateFlowStrip() {
    const hasBldg = Boolean(els["nav-building"] && els["nav-building"].value);
    const hasStart = Boolean(els["nav-start"] && els["nav-start"].value);
    const hasDest = Boolean(els["nav-end"] && els["nav-end"].value);
    const hasRoute = Boolean(state.activeRoute);
    const setStep = (id, status) => {
      const el = els[id];
      if (!el) return;
      el.className = `indoor-flow-step${status ? " " + status : ""}`;
    };
    setStep("flow-step-building", hasBldg ? "done" : "active");
    setStep("flow-step-start", hasStart ? "done" : (hasBldg ? "active" : ""));
    setStep("flow-step-dest", hasDest ? "done" : (hasStart ? "active" : ""));
    setStep("flow-step-route", hasRoute ? "active" : (hasDest ? "active" : ""));
  }

  function formatRoomCategory(roomType) {
    const mapLabels = {
      department: "Department",
      room: "Room",
      facility: "Facility",
      entrance: "Entrance",
      exit: "Exit",
      restroom: "Restroom",
      lab: "Laboratory",
      office: "Office",
      auditorium: "Auditorium",
      library: "Library",
      stairs: "Stairs",
      lift: "Elevator",
      reception: "Reception",
    };
    return mapLabels[String(roomType || "").toLowerCase()] || (roomType || "Room");
  }

  function saveIndoorSelection() {
    try {
      const bid = els["nav-building"] && els["nav-building"].value ? Number(els["nav-building"].value) : null;
      const endId = els["nav-end"] && els["nav-end"].value ? Number(els["nav-end"].value) : null;
      localStorage.setItem(
        INDOOR_STATE_KEY,
        JSON.stringify({
          building_id: bid,
          end_node_id: endId,
          accessible: Boolean(els["nav-accessible"] && els["nav-accessible"].checked),
          demo_mode: Boolean(state.demoModeActive),
          saved_at: Date.now(),
        })
      );
    } catch (_) {}
  }

  function loadIndoorSelection() {
    try {
      const raw = JSON.parse(localStorage.getItem(INDOOR_STATE_KEY) || "null");
      if (!raw || typeof raw !== "object") return null;
      // Forget stale destination selections older than 24 hours
      if (raw.saved_at && Date.now() - Number(raw.saved_at) > 24 * 60 * 60 * 1000) return null;
      return raw;
    } catch (_) {
      return null;
    }
  }

  function clearIndoorSelection() {
    try {
      localStorage.removeItem(INDOOR_STATE_KEY);
    } catch (_) {}
  }

  function cacheIndoorBundle(buildingId, data) {
    try {
      const all = JSON.parse(localStorage.getItem(INDOOR_CACHE_KEY) || "{}");
      all[String(buildingId)] = { ...(all[String(buildingId)] || {}), ...data, cached_at: Date.now() };
      localStorage.setItem(INDOOR_CACHE_KEY, JSON.stringify(all));
    } catch (_) {}
  }

  function getCachedIndoorBundle(buildingId) {
    try {
      const all = JSON.parse(localStorage.getItem(INDOOR_CACHE_KEY) || "{}");
      return all[String(buildingId)] || null;
    } catch (_) {
      return null;
    }
  }

  // Offline Dijkstra shortest-path fallback using the last cached building graph
  function computeOfflineRouteFromCache(buildingId, startNodeId, endNodeId, accessibleOnly) {
    const bundle = getCachedIndoorBundle(buildingId);
    if (!bundle || !Array.isArray(bundle.nodes) || !Array.isArray(bundle.edges)) return null;
    const nodeMap = {};
    bundle.nodes.forEach((n) => { nodeMap[n.id] = n; });
    if (!nodeMap[startNodeId] || !nodeMap[endNodeId]) return null;

    const adj = {};
    bundle.edges.forEach((e) => {
      if (e.is_blocked) return;
      if (accessibleOnly && !e.is_accessible) return;
      const dist = Number(e.distance_m) || 1;
      const pairs = e.bidirectional ? [[e.from_node_id, e.to_node_id], [e.to_node_id, e.from_node_id]] : [[e.from_node_id, e.to_node_id]];
      pairs.forEach(([u, v]) => {
        if (!adj[u]) adj[u] = [];
        adj[u].push({ to: v, dist, edge: e });
      });
    });

    const best = { [startNodeId]: 0 };
    const pq = [{ cost: 0, node: startNodeId, path: [startNodeId], edges: [] }];
    while (pq.length) {
      pq.sort((a, b) => a.cost - b.cost);
      const cur = pq.shift();
      if (cur.node === endNodeId) {
        const nodes = cur.path.map((id) => nodeMap[id]);
        const floorsVisited = [];
        nodes.forEach((n) => {
          if (!floorsVisited.length || floorsVisited[floorsVisited.length - 1].floor_id !== n.floor_id) {
            floorsVisited.push({ floor_id: n.floor_id, floor_number: n.floor_number, floor_label: n.floor_label });
          }
        });
        const segments = cur.edges.map((e, i) => ({
          edge_id: e.id,
          from_node_id: cur.path[i],
          to_node_id: cur.path[i + 1],
          from_floor_id: nodeMap[cur.path[i]].floor_id,
          to_floor_id: nodeMap[cur.path[i + 1]].floor_id,
          x1: nodeMap[cur.path[i]].svg_x,
          y1: nodeMap[cur.path[i]].svg_y,
          x2: nodeMap[cur.path[i + 1]].svg_x,
          y2: nodeMap[cur.path[i + 1]].svg_y,
          distance_m: Number(e.distance_m) || 0,
          edge_type: e.edge_type,
          is_accessible: Boolean(e.is_accessible),
        }));
        const steps = cur.edges.map((e, i) => {
          const a = nodeMap[cur.path[i]];
          const b = nodeMap[cur.path[i + 1]];
          const isFC = a.floor_id !== b.floor_id || e.edge_type === "lift" || e.edge_type === "stairs";
          const dir = b.floor_number > a.floor_number ? "up" : "down";
          const text = isFC
            ? `Take the ${e.edge_type === "lift" ? "lift" : "stairs"} ${dir} to ${b.floor_label}.`
            : `Go towards ${b.label}.`;
          return {
            index: i,
            action: isFC ? "floor_change" : "straight",
            icon: isFC ? e.edge_type : "straight",
            instruction: text,
            simple_instruction: text,
            from_node_id: a.id,
            to_node_id: b.id,
            floor_id: a.floor_id,
            floor_number: a.floor_number,
            floor_label: a.floor_label,
            next_floor_id: b.floor_id,
            distance_m: Number(e.distance_m) || 0,
            is_floor_change: isFC,
            edge_type: e.edge_type,
            is_accessible: Boolean(e.is_accessible),
          };
        });
        const dest = nodes[nodes.length - 1];
        steps.push({
          index: steps.length,
          action: "arrive",
          icon: "destination",
          instruction: `You have reached your destination, ${dest.label} on ${dest.floor_label}.`,
          simple_instruction: `You have arrived at ${dest.label}.`,
          from_node_id: dest.id,
          to_node_id: dest.id,
          floor_id: dest.floor_id,
          floor_number: dest.floor_number,
          floor_label: dest.floor_label,
          next_floor_id: dest.floor_id,
          distance_m: 0,
          is_floor_change: false,
          edge_type: "corridor",
          is_accessible: true,
        });
        return {
          route_id: "offline_cached",
          label: accessibleOnly ? "Offline Accessible Route (Cached Map)" : "Offline Shortest Route (Cached Map)",
          total_distance_m: Math.round(cur.cost * 10) / 10,
          estimated_time_s: Math.ceil(cur.cost / (accessibleOnly ? 0.9 : 1.2)),
          node_ids: cur.path,
          nodes,
          segments,
          steps,
          floors_visited: floorsVisited,
          multi_floor: floorsVisited.length > 1,
          uses_stairs: cur.edges.some((e) => e.edge_type === "stairs"),
          uses_lift: cur.edges.some((e) => e.edge_type === "lift"),
          is_accessible: cur.edges.every((e) => Boolean(e.is_accessible)),
        };
      }
      if (cur.cost > (best[cur.node] ?? Infinity)) continue;
      (adj[cur.node] || []).forEach((nx) => {
        const nc = cur.cost + nx.dist;
        if (nc < (best[nx.to] ?? Infinity)) {
          best[nx.to] = nc;
          pq.push({ cost: nc, node: nx.to, path: cur.path.concat(nx.to), edges: cur.edges.concat(nx.edge) });
        }
      });
    }
    return null;
  }

  /* ---------------- Clearly Labelled DEMO MODE (Real Supabase Sample Graph) ---------------- */
  async function launchDemoIndoorNavigation(opts = {}) {
    state.demoModeActive = true;
    if (els["demo-mode-banner"]) els["demo-mode-banner"].style.display = "flex";
    if (els["indoor-empty-map-callout"]) els["indoor-empty-map-callout"].style.display = "none";
    if (els["btn-launch-demo-indoor"]) {
      els["btn-launch-demo-indoor"].textContent = "Demo Active";
      els["btn-launch-demo-indoor"].className = "btn btn-amber";
    }
    if (els["indoor-detect-status"]) els["indoor-detect-status"].style.display = "none";

    // Fetch real existing sample building & navigation graph from Supabase (explicit include_demo=1 ONLY in Demo Mode)
    const res = await CP.apiFetch("/api/buildings?include_demo=1");
    if (!res.ok) {
      CP.toast("Could not load demo building right now.", "error");
      return;
    }
    const demoBuildings = (res.data.buildings || []).filter((b) => Boolean(b.is_demo));
    if (!demoBuildings.length) {
      CP.toast("No demo building found in database.", "warn");
      return;
    }
    const requestedBid = opts.buildingId ? Number(opts.buildingId) : null;
    const preferred =
      (requestedBid && demoBuildings.find((b) => b.id === requestedBid)) ||
      demoBuildings.find((b) => String(b.code || "").toUpperCase() === "ACAD-DEMO") ||
      demoBuildings[0];
    state.buildings = demoBuildings;
    els["nav-building"].innerHTML =
      `<option value="">Select a demo building</option>` +
      demoBuildings.map((b) => `<option value="${b.id}">${CP.escapeHtml(b.name)} [DEMO]</option>`).join("");
    els["nav-building"].value = String(preferred.id);

    await onBuildingChange({ endNodeId: opts.endNodeId || "" });

    // Pick a sensible simulated starting point (Main Entrance / Reception on Ground Floor)
    const groundFloor = state.floors.find((f) => Number(f.floor_number) === 0) || state.floors[0];
    const startRoom = state.rooms.find(
      (r) => groundFloor && r.floor_id === groundFloor.id && ["entrance", "reception"].includes(String(r.room_type || "").toLowerCase())
    ) || state.rooms.find((r) => groundFloor && r.floor_id === groundFloor.id) || state.rooms[0];

    if (startRoom && startRoom.node_id) {
      els["nav-start"].value = String(startRoom.node_id);
      state.currentNodeId = Number(startRoom.node_id);
      setSourceBadge("Simulated Demo Position");
      setPositionConfidence("approximate", null);
      if (els["position-confidence-pill"]) {
        els["position-confidence-pill"].className = "badge badge-amber";
        els["position-confidence-pill"].textContent = "DEMO DATA · Simulated Start";
      }
      if (els["indoor-floor-map-card"]) els["indoor-floor-map-card"].style.display = "block";
      await loadFloorMap(startRoom.floor_id);
      if (map && map.focusOnNode) map.focusOnNode(startRoom.node_id, 1.15);
      renderDestinationPicker();
      updateCurrentIndoorSummary(`DEMO: ${startRoom.name} · ${startRoom.floor_label}`);
      updateFlowStrip();

      const savedEndId = opts.endNodeId && state.rooms.some((r) => String(r.node_id) === String(opts.endNodeId))
        ? String(opts.endNodeId)
        : "";
      const targetRoom = savedEndId
        ? state.rooms.find((r) => String(r.node_id) === savedEndId)
        : (state.rooms.find(
            (r) => r.node_id && r.node_id !== startRoom.node_id && r.floor_id !== startRoom.floor_id && !["stairs", "lift"].includes(String(r.room_type || "").toLowerCase())
          ) || state.rooms.find((r) => r.node_id && r.node_id !== startRoom.node_id));

      if (targetRoom) {
        if (els["nav-accessible"]) els["nav-accessible"].checked = opts.accessible !== undefined ? Boolean(opts.accessible) : true;
        els["nav-end"].value = String(targetRoom.node_id);
        renderDestinationPicker();
        saveIndoorSelection();
        await calculateRoute();
      }
      saveIndoorSelection();
      if (!opts.silent) {
        const floorCard = els["indoor-floor-map-card"];
        if (floorCard) floorCard.scrollIntoView({ behavior: "smooth", block: "start" });
        CP.toast(`DEMO MODE loaded: ${preferred.name}. Simulated start at ${startRoom.name}.`);
      }
    }
  }

  async function demoRunMultiFloorViaLift() {
    if (!state.demoModeActive) {
      await launchDemoIndoorNavigation();
      return;
    }
    const groundFloor = state.floors.find((f) => Number(f.floor_number) === 0) || state.floors[0];
    const startRoom = state.rooms.find(
      (r) => groundFloor && r.floor_id === groundFloor.id && ["entrance", "reception"].includes(String(r.room_type || "").toLowerCase())
    ) || state.rooms[0];
    const upperRoom = state.rooms.find(
      (r) => groundFloor && r.floor_id !== groundFloor.id && !["stairs", "lift"].includes(String(r.room_type || "").toLowerCase())
    );
    if (!startRoom || !upperRoom) {
      CP.toast("No multi-floor room pair found in demo building.", "warn");
      return;
    }
    els["nav-start"].value = String(startRoom.node_id);
    els["nav-end"].value = String(upperRoom.node_id);
    if (els["nav-accessible"]) els["nav-accessible"].checked = true;
    state.currentNodeId = Number(startRoom.node_id);
    setSourceBadge("Simulated Demo Position");
    await calculateRoute();
    CP.toast(`DEMO multi-floor route via elevator: ${startRoom.name} → ${upperRoom.name} (${upperRoom.floor_label}).`);
    if (state.activeRoute) {
      speak(`Demo route ready via lift from ${startRoom.name} to ${upperRoom.name} on ${upperRoom.floor_label}.`, { force: true });
    }
  }

  async function demoSimulateWrongTurn() {
    if (!state.demoModeActive || !state.activeRoute) {
      CP.toast("Launch Demo Indoor Navigation and calculate a route first.", "warn");
      return;
    }
    const routeSet = new Set(state.activeRoute.node_ids || []);
    const offRouteRoom = state.rooms.find(
      (r) => r.node_id && !routeSet.has(r.node_id) && r.node_id !== Number(els["nav-end"].value)
    ) || state.rooms.find((r) => r.node_id && r.node_id !== state.currentNodeId && r.node_id !== Number(els["nav-end"].value));
    if (!offRouteRoom) {
      CP.toast("No alternate room available to simulate a wrong turn.", "warn");
      return;
    }
    const fakeLm = {
      name: `${offRouteRoom.name} (Simulated)`,
      building_id: Number(els["nav-building"].value),
      building_name: state.buildings.find((b) => b.id === Number(els["nav-building"].value))?.name || "Demo Building",
      floor_id: offRouteRoom.floor_id,
      floor_label: offRouteRoom.floor_label,
      node_id: offRouteRoom.node_id,
    };
    await applyConfirmedLandmark(fakeLm, "Camera Landmark Identified", { skipPersist: true });
    setSourceBadge("Simulated Demo Position");
    if (els["position-confidence-pill"]) {
      els["position-confidence-pill"].className = "badge badge-amber";
      els["position-confidence-pill"].textContent = "DEMO DATA · Wrong-Turn Test";
    }
  }

  async function exitDemoIndoorNavigation() {
    state.demoModeActive = false;
    clearIndoorSelection();
    if (els["demo-mode-banner"]) els["demo-mode-banner"].style.display = "none";
    if (els["btn-launch-demo-indoor"]) {
      els["btn-launch-demo-indoor"].textContent = "▶ Try Demo Indoor Navigation";
      els["btn-launch-demo-indoor"].className = "btn btn-primary";
    }
    cancelSpeech();
    await loadBuildings();
    CP.toast("Exited Demo Mode — back to Real Indoor Navigation.");
  }

  /* ---------------- Cognitive Accessibility: Favourites, Voice Search & Calm Help/SOS ---------------- */
  async function loadFavouriteDestinations() {
    const wrap = els["indoor-fav-wrap"];
    const listEl = els["indoor-fav-list"];
    if (!wrap || !listEl) return;
    const res = await CP.apiFetch("/api/favorites");
    if (!res.ok) return;
    const favs = (res.data && res.data.favorites) || [];
    if (!favs.length) {
      wrap.style.display = "none";
      return;
    }
    wrap.style.display = "block";
    listEl.innerHTML = favs.slice(0, 6).map((f) => `
      <button type="button" class="dest-chip" style="min-height:40px;font-size:0.86rem;padding:6px 14px;"
        data-fav-bid="${f.building_id}" data-fav-node="${f.node_id || ""}" data-fav-name="${CP.escapeHtml(f.name)}">
        ★ ${CP.escapeHtml(f.name)} (${CP.escapeHtml(f.floor_label || "")})
      </button>
    `).join("");
    listEl.querySelectorAll("[data-fav-bid]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const bid = Number(btn.dataset.favBid);
        const nodeId = btn.dataset.favNode;
        if (!nodeId) {
          CP.toast("This favourite is not linked to a navigation node yet.", "warn");
          return;
        }
        if (Number(els["nav-building"].value) !== bid) {
          els["nav-building"].value = String(bid);
          await onBuildingChange({ endNodeId: nodeId });
        } else {
          els["nav-end"].value = String(nodeId);
          renderDestinationPicker();
          if (els["nav-start"].value && els["nav-start"].value !== nodeId) {
            await calculateRoute();
          }
        }
        CP.toast(`Selected favourite: ${btn.dataset.favName}`);
      });
    });
  }

  function startVoiceDestinationSearch() {
    const note = els["indoor-voice-search-note"];
    const btn = els["btn-voice-dest-search"];
    const setNote = (html, isHtml = false, color = "") => {
      if (!note) return;
      note.style.display = "block";
      note.style.color = color || "var(--text-muted)";
      if (isHtml) note.innerHTML = html;
      else note.textContent = html;
    };

    // Toggle stop cleanly if already listening
    if (activeRecognition) {
      try { activeRecognition.stop(); } catch (_) {}
      activeRecognition = null;
      if (btn) { btn.disabled = false; btn.textContent = "🎤 Speak"; }
      setNote("Listening stopped.");
      return;
    }

    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      setNote("Voice recognition is not supported in this browser. Use Google Chrome or Microsoft Edge, or type your destination above.", false, "var(--warning)");
      CP.toast("Voice search is not supported in this browser.", "warn");
      return;
    }

    const langBase = baseLang(state.selectedLanguage || "en");
    const recLocale = RECOGNITION_LOCALES[langBase] || "en-IN";

    try {
      const rec = new SpeechRec();
      activeRecognition = rec;
      rec.lang = recLocale;
      rec.interimResults = true;
      rec.maxAlternatives = 3;
      rec.continuous = false;

      let finalTranscript = "";

      if (btn) { btn.disabled = false; btn.textContent = "■ Stop"; }
      setNote(`Listening (${recLocale})… speak the room, lab, department, or landmark name.`);

      rec.onresult = (ev) => {
        let interim = "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const t = (ev.results[i][0] && ev.results[i][0].transcript) || "";
          if (ev.results[i].isFinal) finalTranscript += t + " ";
          else interim += t;
        }
        const liveText = (finalTranscript || interim).trim();
        if (!liveText) return;
        setNote(`Heard (${recLocale}): "${liveText}"`);

        if (finalTranscript.trim()) {
          const transcript = finalTranscript.trim();
          if (els["indoor-dest-search"]) {
            els["indoor-dest-search"].value = transcript;
            state.destSearchQuery = transcript;
            renderDestinationPicker();
          }

          // Match against actual registered indoor rooms (never silently select an unconfirmed room!)
          const qLow = transcript.toLowerCase();
          const matches = (state.rooms || []).filter((r) =>
            [r.name, r.code, r.room_type, r.keywords, r.block_name, r.floor_label]
              .filter(Boolean)
              .some((v) => String(v).toLowerCase().includes(qLow) || qLow.includes(String(v).toLowerCase()))
          );
          if (!state.rooms.length) {
            setNote(`Heard: "${transcript}". No registered indoor destinations are loaded for this building yet.`, false, "var(--warning)");
          } else if (matches.length) {
            const chips = matches.slice(0, 4).map((m) =>
              `<button type="button" class="dest-chip" data-voice-confirm="${m.node_id}" style="margin:4px 4px 0 0;">Confirm: ${CP.escapeHtml(m.name)}${m.code ? " (" + CP.escapeHtml(m.code) + ")" : ""}</button>`
            ).join("");
            setNote(
              `<div>Heard: <strong>"${CP.escapeHtml(transcript)}"</strong> — tap to confirm destination:</div><div>${chips}</div>`,
              true,
              "var(--text-primary)"
            );
            note.querySelectorAll("[data-voice-confirm]").forEach((chip) => {
              chip.addEventListener("click", async () => {
                els["nav-end"].value = chip.dataset.voiceConfirm;
                saveIndoorSelection();
                renderDestinationPicker();
                updateFlowStrip();
                setNote(`Destination confirmed: ${chip.textContent.replace(/^Confirm:\s*/, "")}`);
                if (els["nav-start"].value && els["nav-start"].value !== chip.dataset.voiceConfirm) {
                  await calculateRoute();
                }
              });
            });
          } else {
            const sample = state.rooms.slice(0, 3).map((r) => CP.escapeHtml(r.name)).join(", ");
            setNote(
              `Heard: "${transcript}" — no exact registered destination matched. Try typing manually or pick from available rooms${sample ? " (e.g. " + sample + ")" : ""}.`,
              false,
              "var(--warning)"
            );
          }
        }
      };

      rec.onerror = (ev) => {
        const code = (ev && ev.error) || "unknown";
        const langName = languageDisplayName(langBase);
        const errorMap = {
          "not-allowed": "Microphone permission denied. Allow microphone access in browser settings or type your destination.",
          "service-not-allowed": "Microphone/speech service blocked by browser policy. Type your destination instead.",
          "audio-capture": "No microphone detected on this device. Connect a microphone or type your destination.",
          "network": "Speech recognition service is unreachable (network error). Check connection or type your destination.",
          "language-not-supported": `Speech recognition for ${langName} (${recLocale}) is not supported in this browser. Switch to English (en-IN) or type your destination.`,
          "no-speech": "No speech was detected. Tap Speak and try again, or type your destination.",
          "aborted": "Listening stopped.",
        };
        const msg = errorMap[code] || `Speech recognition error (${code}). Please try again or type your destination.`;
        setNote(msg, false, code === "aborted" ? "var(--text-muted)" : "var(--danger)");
        if (code !== "aborted") CP.toast(msg, "warn");
      };

      rec.onend = () => {
        activeRecognition = null;
        if (btn) { btn.disabled = false; btn.textContent = "🎤 Speak"; }
      };

      rec.start();
    } catch (err) {
      activeRecognition = null;
      if (btn) { btn.disabled = false; btn.textContent = "🎤 Speak"; }
      setNote("Unable to start microphone recognition. Check browser permissions or type your destination.", false, "var(--danger)");
    }
  }

  async function openHelpModal() {
    const modal = els["help-sos-modal"];
    if (!modal) return;
    modal.classList.add("open");
    if (els["help-alert-result"]) els["help-alert-result"].style.display = "none";
    const cBox = els["help-contact-box"];
    if (cBox) {
      cBox.style.display = "none";
      const res = await CP.apiFetch("/api/alerts/settings");
      if (res.ok && res.data && res.data.settings) {
        const s = res.data.settings;
        const phone = (s.emergency_contact_phone || "").trim();
        const name = (s.emergency_contact_name || "Family Contact").trim();
        const rel = (s.emergency_contact_relation || "").trim();
        cBox.style.display = "flex";
        if (phone) {
          const tel = phone.replace(/[^0-9+]/g, "");
          cBox.innerHTML =
            `<div><strong>Emergency Contact:</strong> ${CP.escapeHtml(name)}${rel ? " (" + CP.escapeHtml(rel) + ")" : ""}</div>` +
            `<a class="btn btn-primary btn-sm" href="tel:${CP.escapeHtml(tel)}">📞 Call ${CP.escapeHtml(name)} (${CP.escapeHtml(phone)})</a>`;
        } else {
          cBox.innerHTML = `<div>No family contact added yet. <a href="/caregiver" style="font-weight:700;">Add a contact in Family Support →</a></div>`;
        }
      }
    }
    speak("Stop here, you are safe. Look for the nearest QR code on the wall or door, or tap Alert Family Support below.", { force: true });
  }

  async function sendHelpAlert() {
    const btn = els["btn-help-send-alert"];
    const out = els["help-alert-result"];
    const shareLoc = Boolean(els["help-share-location"] && els["help-share-location"].checked);
    const bid = Number(els["nav-building"] && els["nav-building"].value || 0) || null;
    const bName = state.buildings.find((b) => b.id === bid)?.name || "";
    const curFloor = state.floors.find((f) => f.id === state.currentFloorId)?.label || "";
    const locLabel = shareLoc ? [bName, curFloor].filter(Boolean).join(" · ") : "";

    if (btn) { btn.disabled = true; btn.textContent = "Sending…"; }
    const res = await CP.apiFetch("/api/alerts/help-request", {
      method: "POST",
      body: {
        share_location: shareLoc,
        building_id: bid,
        node_id: state.currentNodeId,
        location_label: locLabel,
      },
    });
    if (btn) { btn.disabled = false; btn.textContent = "🤝 Send Calm Help Alert"; }
    if (out) {
      out.style.display = "flex";
      if (res.ok) {
        out.className = "alert alert-info text-sm mb-3";
        out.textContent = res.data.reassurance || "Your help request has been recorded safely.";
        speak(out.textContent, { force: true });
        CP.toast("Help request recorded safely.");
      } else {
        out.className = "alert alert-warn text-sm mb-3";
        out.textContent = (res.data && res.data.error) || "Could not record help request right now. Please call your contact directly.";
      }
    }
  }

  function renderBuildingPicker() {
    const listEl = els["indoor-building-list"];
    const countEl = els["indoor-bldg-count"];
    if (!listEl) return;

    const q = (state.buildingSearchQuery || "").trim().toLowerCase();
    const filtered = state.buildings.filter((b) => {
      if (!q) return true;
      return [b.name, b.category, b.address, b.city, b.state, b.country, b.code]
        .filter(Boolean)
        .some((v) => String(v).toLowerCase().includes(q));
    });

    if (countEl) {
      const st = state.indoorStatus || {};
      const draftCount = Number(st.draft_real_count || 0);
      const pendingCount = Number(st.pending_request_count || 0);
      if (filtered.length > 0) {
        countEl.className = "badge badge-teal";
        countEl.textContent = `${filtered.length} building${filtered.length === 1 ? "" : "s"}`;
      } else if (!q && (draftCount > 0 || pendingCount > 0)) {
        const parts = ["0 published"];
        if (draftCount > 0) parts.push(`${draftCount} draft`);
        if (pendingCount > 0) parts.push(`${pendingCount} pending`);
        countEl.className = "badge badge-amber";
        countEl.textContent = parts.join(" · ");
      } else {
        countEl.className = "badge badge-grey";
        countEl.textContent = "0 published";
      }
    }

    if (!filtered.length) {
      const st = state.indoorStatus || {};
      const draftCount = Number(st.draft_real_count || 0);
      const pendingCount = Number(st.pending_request_count || 0);
      if (q) {
        listEl.innerHTML = `<div class="text-sm text-muted" style="padding:10px;">No registered buildings match "${CP.escapeHtml(q)}".</div>`;
      } else if (draftCount > 0 || pendingCount > 0) {
        const summaryBits = [];
        if (draftCount > 0) summaryBits.push(`${draftCount} draft building${draftCount === 1 ? "" : "s"} registered`);
        if (pendingCount > 0) summaryBits.push(`${pendingCount} pending setup request${pendingCount === 1 ? "" : "s"}`);
        const actionHtml = init.is_admin
          ? `<a class="btn btn-primary btn-sm" href="/admin">Open Admin Studio</a>`
          : `<a class="btn btn-outline btn-sm" href="/navigation?mode=outdoor">Use Outdoor Navigation</a>`;
        listEl.innerHTML =
          `<div class="text-sm" style="padding:10px;line-height:1.5;">` +
          `<strong>${CP.escapeHtml(summaryBits.join(" · "))}</strong>` +
          `<div class="text-xs text-muted" style="margin:4px 0 8px;">Floor plans, rooms, navigation paths, and validation must be completed before publishing for indoor navigation.</div>` +
          `${actionHtml}` +
          `</div>`;
      } else {
        listEl.innerHTML = `<div class="text-sm text-muted" style="padding:10px;">No published real buildings yet. Submit a building request or open Admin Studio to register one.</div>`;
      }
      return;
    }

    const selectedId = Number(els["nav-building"].value || 0);
    listEl.innerHTML = filtered.map((b) => {
      const addr = [b.address, b.city, b.state, b.country].filter(Boolean).join(", ");
      const floorChips = (b.floor_labels && b.floor_labels.length
        ? b.floor_labels
        : [`${b.floor_count || 0} floor(s)`]
      ).map((fl) => `<span class="floor-chip">${CP.escapeHtml(fl)}</span>`).join("");
      const selectedCls = b.id === selectedId ? " selected" : "";
      const draftTag = b.status === "draft"
        ? `<span class="badge badge-amber" style="font-size:0.62rem;padding:2px 6px;">Draft</span>`
        : "";
      return `
        <button type="button" class="indoor-picker-item${selectedCls}" data-pick-bldg="${b.id}" role="option" aria-selected="${b.id === selectedId}">
          <div class="indoor-picker-top">
            <strong style="font-size:0.95rem;">${CP.escapeHtml(b.name)}</strong>
            <span class="flex gap-1 items-center">
              ${draftTag}
              <span class="badge badge-navy" style="font-size:0.65rem;padding:2px 7px;">${CP.escapeHtml(b.category || "Building")}</span>
            </span>
          </div>
          ${addr ? `<div class="text-xs text-muted" style="margin-top:3px;">${CP.escapeHtml(addr)}</div>` : ""}
          <div class="indoor-picker-meta">
            ${floorChips}
            <span>${b.room_count || 0} rooms</span>
            <span>${b.landmark_count || 0} landmarks</span>
          </div>
        </button>
      `;
    }).join("");

    listEl.querySelectorAll("[data-pick-bldg]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const bid = btn.dataset.pickBldg;
        els["nav-building"].value = bid;
        onBuildingChange();
      });
    });
  }

  function renderDestinationFilters() {
    const floorFilterEl = els["indoor-dest-floor-filters"];
    if (floorFilterEl) {
      if (!state.floors.length) {
        floorFilterEl.innerHTML = "";
      } else {
        const floorBtns = [{ key: "all", label: "All Floors" }].concat(
          state.floors.map((f) => ({ key: String(f.id), label: f.label }))
        );
        floorFilterEl.innerHTML = floorBtns.map((fb) => `
          <button type="button" class="dest-chip${state.destFloorFilter === fb.key ? " active" : ""}" data-dest-floor-filter="${CP.escapeHtml(fb.key)}">
            ${CP.escapeHtml(fb.label)}
          </button>
        `).join("");
        floorFilterEl.querySelectorAll("[data-dest-floor-filter]").forEach((btn) => {
          btn.addEventListener("click", () => {
            state.destFloorFilter = btn.dataset.destFloorFilter;
            renderDestinationFilters();
            renderDestinationPicker();
          });
        });
      }
    }

    const filterEl = els["indoor-dest-filters"];
    if (!filterEl) return;
    if (!state.rooms.length) {
      filterEl.innerHTML = "";
      return;
    }
    const cats = [...new Set(state.rooms.map((r) => String(r.room_type || "room").toLowerCase()))].sort();
    const buttons = [{ key: "all", label: "All Categories" }].concat(
      cats.map((c) => ({ key: c, label: formatRoomCategory(c) }))
    );
    filterEl.innerHTML = buttons.map((c) => `
      <button type="button" class="dest-chip${state.destCategoryFilter === c.key ? " active" : ""}" data-dest-cat="${CP.escapeHtml(c.key)}">
        ${CP.escapeHtml(c.label)}
      </button>
    `).join("");
    filterEl.querySelectorAll("[data-dest-cat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.destCategoryFilter = btn.dataset.destCat;
        renderDestinationFilters();
        renderDestinationPicker();
      });
    });
  }

  function renderDestinationPicker() {
    const listEl = els["indoor-dest-list"];
    if (!listEl) return;
    if (!els["nav-building"].value) {
      listEl.innerHTML = `<div class="text-sm text-muted" style="padding:10px;">Select a building to view its registered destinations.</div>`;
      return;
    }
    if (!state.rooms.length) {
      listEl.innerHTML = `<div class="text-sm text-muted" style="padding:10px;">No registered destinations with navigation nodes were found for this building.</div>`;
      return;
    }

    const q = (state.destSearchQuery || "").trim().toLowerCase();
    const cat = state.destCategoryFilter || "all";
    const floorFilter = state.destFloorFilter || "all";
    const startNodeId = Number(els["nav-start"].value || 0);
    const endNodeId = Number(els["nav-end"].value || 0);

    const filtered = state.rooms.filter((r) => {
      if (floorFilter !== "all" && String(r.floor_id) !== floorFilter) return false;
      if (cat !== "all" && String(r.room_type || "room").toLowerCase() !== cat) return false;
      if (!q) return true;
      return [r.name, r.code, r.room_type, r.floor_label, r.block_name, r.keywords, r.description]
        .filter(Boolean)
        .some((v) => String(v).toLowerCase().includes(q));
    });

    if (!filtered.length) {
      listEl.innerHTML = `<div class="text-sm text-muted" style="padding:10px;">No destinations match your search or filter.</div>`;
      return;
    }

    listEl.innerHTML = filtered.map((r) => {
      const isSelected = r.node_id === endNodeId;
      const isStart = r.node_id === startNodeId;
      const locBadge = r.block_name ? `${r.block_name} · ${r.floor_label}` : r.floor_label;
      return `
        <button type="button" class="indoor-picker-item${isSelected ? " selected" : ""}" data-pick-dest="${r.node_id}" data-dest-floor="${r.floor_id}" role="option" aria-selected="${isSelected}">
          <div class="indoor-picker-top">
            <strong style="font-size:0.92rem;">${CP.escapeHtml(r.name)}${r.code ? ` <span class="mono text-xs text-muted">(${CP.escapeHtml(r.code)})</span>` : ""}</strong>
            <span class="badge badge-navy" style="font-size:0.65rem;padding:2px 7px;">${CP.escapeHtml(formatRoomCategory(r.room_type))}</span>
          </div>
          <div class="indoor-picker-meta">
            <span class="floor-chip">${CP.escapeHtml(locBadge)}</span>
            ${r.is_accessible ? `<span class="floor-chip">♿ Accessible</span>` : ""}
            ${isStart ? `<span class="badge badge-teal" style="font-size:0.62rem;padding:1px 6px;">Current Start</span>` : ""}
          </div>
        </button>
      `;
    }).join("");

    listEl.querySelectorAll("[data-pick-dest]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const destId = btn.dataset.pickDest;
        els["nav-end"].value = destId;
        saveIndoorSelection();
        renderDestinationPicker();
        updateFlowStrip();
        if (els["nav-start"].value && els["nav-start"].value !== destId) {
          await calculateRoute();
          const box = els["guidance-box"];
          if (box && box.style.display !== "none") {
            box.scrollIntoView({ behavior: "smooth", block: "nearest" });
          }
        } else if (!els["nav-start"].value) {
          CP.toast("Destination selected. Now scan a QR code or select your starting location.", "info");
          if (els["indoor-start-card"]) els["indoor-start-card"].scrollIntoView({ behavior: "smooth", block: "nearest" });
        }
      });
    });
  }

  function focusQrScanner() {
    if (els["btn-start-opt-qr"]) els["btn-start-opt-qr"].classList.add("active");
    if (els["btn-start-opt-detect"]) els["btn-start-opt-detect"].classList.remove("active");
    const camPanel = document.getElementById("camera-panel");
    if (camPanel) camPanel.scrollIntoView({ behavior: "smooth", block: "center" });
    if (!state.cameraStream) {
      startCamera(null);
    }
  }

  async function tryWebBluetoothScan() {
    if (typeof navigator === "undefined" || !navigator.bluetooth) return [];
    const isSecure = window.isSecureContext || location.hostname === "localhost" || location.hostname === "127.0.0.1";
    if (!isSecure) return [];
    // Prefer real passive BLE advertisement scanning where supported (Chromium Android/Desktop)
    if (typeof navigator.bluetooth.requestLEScan === "function") {
      try {
        const seen = new Map();
        const scan = await navigator.bluetooth.requestLEScan({ acceptAllAdvertisements: true });
        await new Promise((resolve) => {
          const onAdv = (ev) => {
            const id = (ev.device && ev.device.id) || ev.name || "";
            if (!id || typeof ev.rssi !== "number") return;
            seen.set(id, { beacon_id: id, rssi: ev.rssi, tx_power: ev.txPower });
            if (ev.device && ev.device.name) {
              seen.set(ev.device.name, { beacon_id: ev.device.name, rssi: ev.rssi, tx_power: ev.txPower });
            }
          };
          navigator.bluetooth.addEventListener("advertisementreceived", onAdv);
          setTimeout(() => {
            navigator.bluetooth.removeEventListener("advertisementreceived", onAdv);
            try { scan.stop(); } catch (_) {}
            resolve();
          }, 2600);
        });
        return [...seen.values()];
      } catch (_) {
        return [];
      }
    }
    return [];
  }

  async function applyLiveIndoorFix(fix, opts = {}) {
    if (!fix || !fix.indoor_identified || !fix.node_id || !fix.building_id) {
      setPositionConfidence(fix ? fix.position_confidence : "unavailable", fix ? fix.confidence_score : null);
      return false;
    }
    const prevFloorId = state.currentFloorId;
    const prevBid = Number(els["nav-building"].value || 0);
    const savedEnd = els["nav-end"].value;
    setPositionConfidence(fix.position_confidence, fix.confidence_score);
    setSourceBadge(fix.source_label || "BLE Beacon Detected");
    state.currentNodeId = Number(fix.node_id);

    if (prevBid !== Number(fix.building_id)) {
      els["nav-building"].value = String(fix.building_id);
      await onBuildingChange({ startNodeId: fix.node_id, floorId: fix.floor_id });
    } else {
      els["nav-start"].value = String(fix.node_id);
      if (fix.floor_id && fix.floor_id !== prevFloorId) {
        await loadFloorMap(fix.floor_id);
      } else {
        syncMapMarkers();
      }
      if (savedEnd) els["nav-end"].value = savedEnd;
    }
    if (map && map.focusOnNode) map.focusOnNode(fix.node_id, 1.3);
    renderDestinationPicker();
    updateCurrentIndoorSummary(`${fix.label} · ${fix.floor_label}`);
    updateFlowStrip();

    const floorChanged = Boolean(fix.floor_changed || (prevFloorId && fix.floor_id !== prevFloorId));
    if (opts.isUpdate && state.activeRoute && savedEnd && Number(savedEnd) !== Number(fix.node_id)) {
      if (fix.off_route) {
        speak(`Route deviation detected on ${fix.floor_label}. Recalculating route from ${fix.label}.`, { force: true });
        CP.toast(`Off-route — recalculating from ${fix.label}.`, "warn");
        await calculateRoute();
      } else if (floorChanged) {
        speak(`Now on ${fix.floor_label}, near ${fix.label}. Updating directions.`, { force: true });
        await calculateRoute();
      }
    }
    return true;
  }

  let liveTrackTimer = null;
  let liveTrackActive = false;
  let liveGpsWatchId = null;

  async function pushIndoorPositionUpdate(signals) {
    const bid = Number(els["nav-building"] && els["nav-building"].value || 0);
    if (!bid || !signals) return;
    const body = {
      building_id: bid,
      previous_floor_id: state.currentFloorId,
      active_route_node_ids: state.activeRoute ? state.activeRoute.node_ids : [],
      ble_beacons: signals.ble_beacons || [],
      wifi_aps: signals.wifi_aps || [],
      wifi_rtt: signals.wifi_rtt || [],
    };
    const res = await CP.apiFetch("/api/locations/indoor-position/update", { method: "POST", body });
    if (res.ok && res.data) {
      await applyLiveIndoorFix(res.data, { isUpdate: true });
    }
  }

  function startContinuousIndoorTracking() {
    if (liveTrackActive) return;
    liveTrackActive = true;
    const btn = els["btn-toggle-live-tracking"];
    if (btn) {
      btn.textContent = "Stop Live Tracking";
      btn.setAttribute("aria-pressed", "true");
      btn.className = "btn btn-primary btn-sm";
    }
    // 1. Listen for real-time RTLS / companion-app / gateway positioning events
    window.addEventListener("cp:indoor-position", handleExternalPositionEvent);

    // 2. Continuously watch GPS proximity to detect entering a registered building & load its floor plans
    if (navigator.geolocation) {
      try {
        liveGpsWatchId = navigator.geolocation.watchPosition(
          async (pos) => {
            if (!liveTrackActive || document.hidden) return;
            const currentBid = Number(els["nav-building"] && els["nav-building"].value || 0) || null;
            if (!currentBid) {
              const res = await CP.apiFetch("/api/locations/indoor-detect", {
                method: "POST",
                body: {
                  latitude: pos.coords.latitude,
                  longitude: pos.coords.longitude,
                  accuracy: pos.coords.accuracy,
                },
              });
              if (res.ok && res.data && res.data.matched_building && res.data.matched_building.building_id) {
                const mb = res.data.matched_building;
                els["nav-building"].value = String(mb.building_id);
                await onBuildingChange();
                updateCurrentIndoorSummary(`Inside ${mb.name} — floor plan loaded`);
                CP.toast(`Detected building: ${mb.name}. Floor plan loaded.`);
              }
            }
          },
          () => {},
          { enableHighAccuracy: true, timeout: 15000, maximumAge: 5000 }
        );
      } catch (_) {}
    }

    // 3. Poll Web Bluetooth passive BLE advertisements gently when supported
    liveTrackTimer = setInterval(async () => {
      if (!liveTrackActive || document.hidden) return;
      const ble = await tryWebBluetoothScan();
      if (ble.length) {
        await pushIndoorPositionUpdate({ ble_beacons: ble });
      }
    }, 6000);
    const hasBuilding = Boolean(els["nav-building"] && els["nav-building"].value);
    CP.toast(
      hasBuilding
        ? "Live tracking active — listening for BLE beacons & positioning bridge events."
        : "Live tracking active — monitoring location updates for nearby registered buildings and beacons."
    );
  }

  function stopContinuousIndoorTracking() {
    liveTrackActive = false;
    window.removeEventListener("cp:indoor-position", handleExternalPositionEvent);
    if (liveGpsWatchId !== null && navigator.geolocation) {
      try { navigator.geolocation.clearWatch(liveGpsWatchId); } catch (_) {}
      liveGpsWatchId = null;
    }
    if (liveTrackTimer) {
      clearInterval(liveTrackTimer);
      liveTrackTimer = null;
    }
    const btn = els["btn-toggle-live-tracking"];
    if (btn) {
      btn.textContent = "Start Live Tracking";
      btn.setAttribute("aria-pressed", "false");
      btn.className = "btn btn-outline btn-sm";
    }
  }

  function handleExternalPositionEvent(ev) {
    if (!ev || !ev.detail) return;
    pushIndoorPositionUpdate(ev.detail);
  }

  let discoveryMap = null;
  let discoveryMapPromise = null;

  async function ensureDiscoveryMap() {
    const el = els["indoor-discovery-map"];
    if (!el || !window.CP_MAP) return null;
    if (discoveryMap) {
      discoveryMap.invalidateSize();
      return discoveryMap;
    }
    if (!discoveryMapPromise) {
      discoveryMapPromise = window.CP_MAP.create("indoor-discovery-map", {
        center: [20.5937, 78.9629],
        zoom: 5,
      });
    }
    discoveryMap = await discoveryMapPromise;
    if (discoveryMap) discoveryMap.invalidateSize();
    return discoveryMap;
  }

  async function discoverNearbyExternalBuildings(opts = {}) {
    const q = (els["indoor-ext-search"]?.value || "").trim();
    const cat = els["indoor-ext-cat"]?.value || "All";
    const statusEl = els["indoor-ext-status"];
    const countEl = els["indoor-ext-count"];
    const listEl = els["indoor-ext-list"];
    const btn = els["btn-indoor-find-nearby"];
    if (!statusEl || !listEl) return;

    if (btn) { btn.disabled = true; btn.textContent = "Searching…"; }
    statusEl.style.display = "block";
    statusEl.textContent = q
      ? `Searching real buildings matching "${q}"…`
      : "Finding real nearby buildings around your current location…";
    listEl.innerHTML = "";

    let coords = opts.coords || state.lastGpsCoords || null;
    if (!coords && navigator.geolocation) {
      coords = await new Promise((resolve) => {
        navigator.geolocation.getCurrentPosition(
          (pos) => resolve({ latitude: pos.coords.latitude, longitude: pos.coords.longitude, accuracy: pos.coords.accuracy }),
          () => resolve(null),
          { enableHighAccuracy: true, timeout: 8000, maximumAge: 15000 }
        );
      });
      if (coords) state.lastGpsCoords = coords;
    }

    let res;
    if (q) {
      const p = new URLSearchParams({ q, limit: "15" });
      if (coords) { p.set("lat", String(coords.latitude)); p.set("lon", String(coords.longitude)); }
      res = await CP.apiFetch(`/api/geo/destination-search?${p.toString()}`);
    } else if (coords) {
      const p = new URLSearchParams({
        lat: String(coords.latitude),
        lon: String(coords.longitude),
        category: cat,
        radius_m: "5000",
        limit: "20",
      });
      res = await CP.apiFetch(`/api/geo/nearby?${p.toString()}`);
    } else {
      if (btn) { btn.disabled = false; btn.textContent = "Find Nearby Buildings"; }
      statusEl.textContent = "Allow browser location access or search any building name/area above.";
      if (countEl) { countEl.className = "badge badge-grey"; countEl.textContent = "Location needed"; }
      return;
    }

    if (btn) { btn.disabled = false; btn.textContent = "Find Nearby Buildings"; }
    if (!res.ok) {
      statusEl.textContent = (res.data && res.data.error) || "Could not search nearby buildings right now.";
      if (countEl) { countEl.className = "badge badge-danger"; countEl.textContent = "Error"; }
      return;
    }

    const items = q
      ? (res.data.results || [])
      : ([...(res.data.registered_buildings || []), ...(res.data.nearby_places || [])]);
    if (countEl) {
      countEl.className = `badge ${items.length ? "badge-teal" : "badge-grey"}`;
      countEl.textContent = `${items.length} real building${items.length === 1 ? "" : "s"}`;
    }
    if (!items.length) {
      statusEl.textContent = (res.data && res.data.message) || "No real buildings found in this area. Try another category or search term.";
      return;
    }
    statusEl.textContent = `Showing ${items.length} real building(s) — buildings with indoor maps and outdoor-only buildings are clearly separated.`;
    const isAdmin = Boolean(init.is_admin);

    // Plot real GPS marker + discovered nearby buildings on interactive discovery map!
    const dmap = await ensureDiscoveryMap();
    if (dmap) {
      dmap.clearPrefix("ind:");
      const bounds = [];
      if (coords) {
        bounds.push([coords.latitude, coords.longitude]);
        dmap.setMarker("ind:me", {
          lat: coords.latitude,
          lon: coords.longitude,
          radius: 9,
          color: "#D52B75",
          strokeColor: "#FFFFFF",
          strokeWeight: 3,
          fillOpacity: 1,
          title: "Your Current Location",
          popupHtml: "<strong>Your Location</strong><br/>Current device location",
        });
      }
      items.forEach((it, idx) => {
        if (it.lat === null || it.lat === undefined || it.lon === null || it.lon === undefined) return;
        const isReg = Boolean(it.is_registered && it.building_id);
        bounds.push([it.lat, it.lon]);
        dmap.setMarker(`ind:${idx}`, {
          lat: it.lat,
          lon: it.lon,
          radius: 7.5,
          color: isReg ? "#1F756D" : "#A72BAE",
          strokeColor: "#FFFFFF",
          strokeWeight: 2,
          fillOpacity: 0.95,
          title: it.name,
          popupHtml: `<strong>${CP.escapeHtml(it.name)}</strong><br/><span>${CP.escapeHtml(it.category || "Building")}</span><br/><small>${isReg ? "Indoor map available" : "No indoor map yet — outdoor directions available"}</small>`,
        });
      });
      if (bounds.length >= 2) dmap.fitBounds(bounds, 35);
      else if (bounds.length === 1) dmap.setView(bounds[0], 15);
    }

    listEl.innerHTML = items.map((it, idx) => {
      const isReg = Boolean(it.is_registered && it.building_id);
      const distTxt = it.distance_m !== null && it.distance_m !== undefined
        ? (it.distance_m >= 1000 ? `${(it.distance_m / 1000).toFixed(2)} km` : `${Math.round(it.distance_m)} m`)
        : (it.distance_km !== null && it.distance_km !== undefined ? `${it.distance_km} km` : "");
      const ob = new URLSearchParams({
        name: it.name || "",
        address: it.address || "",
        district: it.district || "",
        city: it.city || "",
        state: it.state || "",
        country: it.country || "",
        category: it.category || "",
        lat: it.lat !== null && it.lat !== undefined ? String(it.lat) : "",
        lon: it.lon !== null && it.lon !== undefined ? String(it.lon) : "",
        external_id: it.id || it.external_id || "",
        source: it.source || "",
      });
      const outParams = new URLSearchParams({
        mode: "outdoor",
        dest_name: it.name || "",
        dest_lat: it.lat !== null && it.lat !== undefined ? String(it.lat) : "",
        dest_lon: it.lon !== null && it.lon !== undefined ? String(it.lon) : "",
        dest_category: it.category || "",
        dest_address: it.address || "",
      });
      const actionBtn = isReg
        ? `<button type="button" class="btn btn-primary btn-sm" data-ext-open-reg="${it.building_id}">Open Indoor Map</button>`
        : (isAdmin
          ? `<button type="button" class="btn btn-primary btn-sm" data-ext-import="${idx}">Import Building</button>`
          : `<a class="btn btn-outline btn-sm" href="/onboard?${ob.toString()}">Request Indoor Setup</a>`);
      const outBtn = (it.lat !== null && it.lat !== undefined && it.lon !== null && it.lon !== undefined)
        ? `<a class="btn btn-outline btn-sm" href="/navigation?${outParams.toString()}">Outdoor Route →</a>`
        : "";
      return `
        <article class="feature-card" style="padding:13px;display:flex;flex-direction:column;justify-content:space-between;gap:8px;">
          <div>
            <div class="flex flex-wrap items-center justify-between gap-2 mb-1">
              <span class="badge ${isReg ? "badge-teal" : "badge-amber"}" style="font-size:0.62rem;padding:2px 6px;">${isReg ? "Indoor Map Ready" : "No Indoor Map Yet"}</span>
              ${distTxt ? `<span class="badge badge-grey" style="font-size:0.62rem;padding:2px 6px;">${CP.escapeHtml(distTxt)}</span>` : ""}
            </div>
            <strong style="font-size:0.9rem;color:var(--text-primary);display:block;">${CP.escapeHtml(it.name)}</strong>
            <div class="text-xs text-muted">${CP.escapeHtml(it.category || "Building")}${it.address ? " · " + CP.escapeHtml(it.address) : ""}</div>
          </div>
          <div class="flex flex-wrap gap-2">${actionBtn}${outBtn}</div>
        </article>
      `;
    }).join("");

    listEl.querySelectorAll("[data-ext-open-reg]").forEach((obBtn) => {
      obBtn.addEventListener("click", async () => {
        els["nav-building"].value = obBtn.dataset.extOpenReg;
        if (els["indoor-nearby-card"]) els["indoor-nearby-card"].open = false;
        await onBuildingChange();
        if (els["indoor-floor-map-card"]) els["indoor-floor-map-card"].scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
    listEl.querySelectorAll("[data-ext-import]").forEach((impBtn) => {
      impBtn.addEventListener("click", async () => {
        const picked = items[Number(impBtn.dataset.extImport)];
        impBtn.disabled = true;
        impBtn.textContent = "Importing…";
        const ir = await CP.apiFetch("/api/admin/buildings/import", {
          method: "POST",
          body: {
            external_id: picked.id || picked.external_id || "",
            name: picked.name,
            category: picked.category,
            address: picked.address,
            city: picked.city || "",
            district: picked.district || "",
            state: picked.state || "",
            country: picked.country || "India",
            lat: picked.lat,
            lon: picked.lon,
            source: picked.source || "External Map",
          },
        });
        if (ir.ok) {
          CP.toast(`Imported '${picked.name}'! Open Admin Studio for one-time floor plan setup.`);
          await loadBuildings();
          els["nav-building"].value = String(ir.data.id);
          await onBuildingChange();
          impBtn.textContent = "Imported · Open Admin";
          impBtn.onclick = () => { window.location.href = "/admin"; };
          impBtn.disabled = false;
        } else {
          CP.toast(ir.data.error || "Import failed.", "error");
          impBtn.disabled = false;
          impBtn.textContent = "Import Building";
        }
      });
    });
  }

  async function checkIndoorPositioningAvailability(opts = {}) {
    const silent = Boolean(opts.silent);
    if (!silent) {
      if (els["btn-start-opt-detect"]) els["btn-start-opt-detect"].classList.add("active");
      if (els["btn-start-opt-qr"]) els["btn-start-opt-qr"].classList.remove("active");
    }
    const statusBox = els["indoor-detect-status"];
    if (!silent && statusBox) {
      statusBox.className = "alert alert-info text-xs mt-3";
      statusBox.style.display = "flex";
      statusBox.textContent = "Detecting building, floor, and indoor positioning signals (BLE / Wi-Fi)…";
    }

    // Step 1: Attempt GPS strictly to identify an enclosing registered building
    let coords = null;
    if (navigator.geolocation) {
      coords = await new Promise((resolve) => {
        navigator.geolocation.getCurrentPosition(
          (pos) => resolve({
            latitude: pos.coords.latitude,
            longitude: pos.coords.longitude,
            accuracy: pos.coords.accuracy,
          }),
          () => resolve(null),
          { enableHighAccuracy: true, timeout: silent ? 5000 : 8000, maximumAge: 10000 }
        );
      });
      if (coords) state.lastGpsCoords = coords;
    }

    // Don't leave #indoor-detect-status stuck forever if GPS prompt hangs
    if (!silent && !coords && statusBox) {
      statusBox.className = "alert alert-warn text-xs mt-3";
      statusBox.style.display = "flex";
    }
    if (state.demoModeActive) return;
    // Step 2: Only trigger interactive BLE scan when user clicked Auto-Detect directly
    const bleSightings = (!silent) ? await tryWebBluetoothScan() : [];

    const currentBid = Number(els["nav-building"] && els["nav-building"].value || 0) || null;
    const payload = {
      building_id: currentBid,
      ...(coords || {}),
      ble_beacons: bleSightings,
    };

    const res = await CP.apiFetch("/api/locations/indoor-detect", { method: "POST", body: payload });
    if (!res.ok) {
      setPositionConfidence("unavailable", null);
      if (!silent && statusBox) {
        statusBox.className = "alert alert-warn text-xs mt-3";
        statusBox.style.display = "flex";
        statusBox.textContent = "Could not check indoor positioning right now. Install/configure BLE beacons or use manual/QR fallback.";
      }
      return;
    }

    const d = res.data || {};
    if (d.indoor_identified && d.node_id && d.building_id) {
      await applyLiveIndoorFix(d, { isUpdate: false });
      if (statusBox) {
        statusBox.className = "alert alert-info text-xs mt-3";
        statusBox.style.display = "flex";
        statusBox.textContent = d.message;
      }
      CP.toast(d.message);
      return;
    }

    setPositionConfidence(d.position_confidence || "unavailable", d.confidence_score || null);

    // Auto-select the BUILDING only if GPS confirms user is inside its campus radius (loads floor plans immediately!)
    if (!currentBid && d.matched_building && d.matched_building.building_id) {
      const mb = d.matched_building;
      els["nav-building"].value = String(mb.building_id);
      await onBuildingChange();
      updateCurrentIndoorSummary(`Inside ${mb.name} — floor plan loaded (exact room unavailable)`);
    } else if (d.failure_reason === "no_buildings_registered" || d.failure_reason === "outside_building_radius") {
      // Honest indoor state — NEVER auto-hijack Indoor mode with an outdoor GPS map!
      updateCurrentIndoorSummary(
        d.failure_reason === "no_buildings_registered"
          ? "No published indoor map yet — scan a QR code or try Demo Mode"
          : (d.place_label ? `Outside registered indoor buildings (${d.place_label})` : "Outside registered indoor buildings")
      );
      if (els["indoor-empty-map-callout"] && !currentBid) els["indoor-empty-map-callout"].style.display = "block";
      if (els["indoor-floor-map-card"]) els["indoor-floor-map-card"].style.display = "block";
    } else if (d.failure_reason === "gps_unavailable") {
      updateCurrentIndoorSummary("Indoor location unknown — scan a QR code or select a room");
    }

    if (statusBox) {
      const isNoBuildings = d.failure_reason === "no_buildings_registered";
      const isGpsOff = d.failure_reason === "gps_unavailable";
      const title = isNoBuildings
        ? "No Live Indoor Map Published"
        : (isGpsOff
          ? "Location Permission Needed for Auto-Detect"
          : (d.failure_reason === "outside_building_radius"
            ? "No Registered Indoor Building Here"
            : "Building Found — Indoor Positioning Unavailable"));
      const areaMeta = d.place_label
        ? `<div class="text-xs" style="margin-top:3px;opacity:0.9;">Detected area: <strong>${CP.escapeHtml(d.place_label)}</strong>${d.gps_accuracy_m !== null ? ` (±${Math.round(d.gps_accuracy_m)} m)` : ""}</div>`
        : "";
      const friendlyMsg = isNoBuildings
        ? "Scan a building QR code, or tap Try Demo Indoor Navigation to explore a sample multi-floor building."
        : (d.message || "");
      const nearbyHtml = (!d.matched_building && Array.isArray(d.nearby_buildings) && d.nearby_buildings.length)
        ? `<div class="flex flex-wrap gap-2 mt-2">` +
          d.nearby_buildings.slice(0, 3).map((nb) => {
            const dtxt = nb.distance_m >= 1000 ? `${(nb.distance_m / 1000).toFixed(2)} km` : `${Math.round(nb.distance_m)} m`;
            return `<button type="button" class="btn btn-outline btn-sm" data-nearby-load="${nb.building_id}">Open ${CP.escapeHtml(nb.name)} (${dtxt})</button>`;
          }).join("") +
          `</div>`
        : "";
      statusBox.className = "alert alert-warn text-xs mt-3";
      statusBox.style.display = "flex";
      statusBox.innerHTML =
        `<div><strong>${CP.escapeHtml(title)}</strong></div>` +
        areaMeta +
        `<div style="margin-top:4px;">${CP.escapeHtml(friendlyMsg)}</div>` +
        nearbyHtml +
        `<div class="flex flex-wrap gap-2 mt-2">` +
        `<button type="button" class="btn btn-primary btn-sm" id="fallback-scan-qr-btn">Scan QR Code</button>` +
        `<button type="button" class="btn btn-outline btn-sm" id="fallback-manual-start-btn">Select Room Manually</button>` +
        (isNoBuildings ? `<button type="button" class="btn btn-amber btn-sm" id="fallback-demo-btn">▶ Try Demo Mode</button>` : "") +
        `</div>`;
      statusBox.querySelectorAll("[data-nearby-load]").forEach((nbBtn) => {
        nbBtn.addEventListener("click", async () => {
          els["nav-building"].value = nbBtn.dataset.nearbyLoad;
          await onBuildingChange();
        });
      });
      const scanBtn = document.getElementById("fallback-scan-qr-btn");
      const manBtn = document.getElementById("fallback-manual-start-btn");
      const demoBtn = document.getElementById("fallback-demo-btn");
      if (scanBtn) scanBtn.addEventListener("click", focusQrScanner);
      if (manBtn) manBtn.addEventListener("click", () => {
        if (els["indoor-manual-fallback"]) els["indoor-manual-fallback"].open = true;
        if (els["nav-start"]) els["nav-start"].focus();
      });
      if (demoBtn) demoBtn.addEventListener("click", () => launchDemoIndoorNavigation());
    }
  }

  function setNavStatus(status) {
    state.navStatus = status;
    const pill = els["nav-status-pill"];
    const tag = els["guidance-state-tag"];
    const cls =
      status === "active" ? "badge-teal" :
      status === "paused" ? "badge-amber" :
      status === "completed" ? "badge-navy" :
      status === "stopped" ? "badge-danger" : "badge-grey";
    const text = status.charAt(0).toUpperCase() + status.slice(1);
    pill.className = `badge ${cls}`;
    pill.textContent = text;
    tag.className = `badge ${cls}`;
    tag.textContent = text;
    els["ctrl-pause"].textContent = status === "paused" ? "Resume" : "Pause";
  }

  /* ---------------- Building / Floor / Room Loading (Clean Empty State) ---------------- */
  function showEmptyIndoorState() {
    state.floors = [];
    state.rooms = [];
    state.currentFloorId = null;
    state.currentNodeId = null;
    state.activeRoute = null;
    state.primaryRoute = null;
    state.alternatives = [];
    els["nav-start"].innerHTML = `<option value="">Your location has not been identified yet</option>`;
    els["nav-end"].innerHTML = `<option value="">Select a destination</option>`;
    els["floor-tabs"].innerHTML = `<span class="text-xs text-muted">Select a floor</span>`;
    if (els["nav-building-meta"]) {
      els["nav-building-meta"].style.display = "none";
      els["nav-building-meta"].textContent = "";
    }
    if (els["indoor-detect-status"]) els["indoor-detect-status"].style.display = "none";
    if (els["room-inspector"]) els["room-inspector"].style.display = "none";
    if (els["route-options"]) els["route-options"].style.display = "none";
    if (els["steps-card"]) els["steps-card"].style.display = "none";
    if (els["guidance-box"]) els["guidance-box"].style.display = "none";
    if (els["journey-overview-strip"]) els["journey-overview-strip"].style.display = "none";
    setSourceBadge("No Start Selected");
    if (els["camera-detected-landmark"]) {
      els["camera-detected-landmark"].innerHTML = `<strong>Current Building &amp; Floor:</strong> Your location has not been identified yet.`;
    }
    if (els["camera-result"]) {
      els["camera-result"].style.display = "none";
      els["camera-result"].innerHTML = "";
    }
    renderBuildingPicker();
    renderDestinationFilters();
    renderDestinationPicker();
    updateCurrentIndoorSummary();
    updateFlowStrip();
    if (els["indoor-empty-map-callout"]) {
      els["indoor-empty-map-callout"].style.display = state.buildings.length === 0 ? "block" : "none";
    }
    if (els["indoor-floor-map-card"]) els["indoor-floor-map-card"].style.display = "block";
    map.clear(
      state.buildings.length === 0
        ? "No real building has been published yet. Register a building in Admin Studio or use Outdoor Navigation."
        : "Select a building to view its indoor floor plan."
    );
  }

  function renderIndoorCatalogSummary(status) {
    const el = document.getElementById("indoor-catalog-summary");
    if (!el || !status) return;
    const pub = Number(status.published_real_count || 0);
    const draft = Number(status.draft_real_count || 0);
    const reqs = Number(status.pending_request_count || 0);
    const demo = Number(status.demo_available_count || 0);
    const parts = [`${pub} published`];
    if (draft > 0) parts.push(`${draft} draft`);
    if (reqs > 0) parts.push(`${reqs} pending request${reqs === 1 ? "" : "s"}`);
    if (demo > 0 && pub === 0) parts.push(`${demo} sample`);
    el.className = `badge ${pub > 0 ? "badge-teal" : "badge-amber"}`;
    el.textContent = parts.join(" · ");
  }

  async function loadBuildings(opts = {}) {
    // Always clear any stale current-location reading left over from previous sessions
    // (we ONLY restore the user's selected DESTINATION, never a guessed current location!)
    CP.clearLastPosition();

    // Respect ?mode=outdoor: do NOT fight Outdoor Navigation over GPS permissions on load
    const qp = new URLSearchParams(window.location.search);
    const startingInOutdoor = !opts.forceIndoor && qp.get("mode") === "outdoor";

    // Regular users see published (active) real buildings only.
    // Signed-in admins also see their imported draft buildings so they can preview setup immediately.
    const isAdmin = Boolean(init.is_admin);
    const res = await CP.apiFetch(`/api/buildings?include_demo=0${isAdmin ? "&include_draft=1" : ""}`);
    if (!res.ok) {
      showEmptyIndoorState();
      if (els["indoor-detect-status"]) {
        els["indoor-detect-status"].className = "alert alert-warn text-xs mt-3";
        els["indoor-detect-status"].style.display = "flex";
        els["indoor-detect-status"].textContent = res.status === 0
          ? "No internet connection. Previously opened indoor maps remain available in Demo or cached mode."
          : "Could not load indoor buildings right now. You can try Demo Mode or retry.";
      }
      return;
    }
    state.buildings = res.data.buildings || [];
    state.indoorStatus = res.data.indoor_status || null;
    renderIndoorCatalogSummary(state.indoorStatus);

    const emptyLabel = state.buildings.length
      ? "Select a building"
      : (isAdmin ? "No real buildings published — open Admin Studio" : "No published real buildings yet");
    els["nav-building"].innerHTML =
      `<option value="">${emptyLabel}</option>` +
      state.buildings.map(
        (b) => `<option value="${b.id}">${CP.escapeHtml(b.name)}</option>`
      ).join("");
    renderBuildingPicker();

    if (init.session_id) {
      await resumeExistingSession(Number(init.session_id));
      return;
    }

    if (init.building_id && state.buildings.some((b) => b.id === Number(init.building_id))) {
      els["nav-building"].value = String(init.building_id);
      await onBuildingChange({
        startNodeId: init.start_node_id || "",
        endNodeId: init.end_node_id || "",
        autoCalculate: Boolean(init.start_node_id && init.end_node_id),
      });
      return;
    }

    // Restore remembered destination (and active demo session) cleanly on page reload!
    const saved = loadIndoorSelection();
    if (saved && saved.demo_mode && !startingInOutdoor) {
      await launchDemoIndoorNavigation({
        buildingId: saved.building_id,
        endNodeId: saved.end_node_id,
        accessible: saved.accessible,
        silent: true,
      });
      return;
    }
    if (saved && saved.building_id && state.buildings.some((b) => b.id === Number(saved.building_id))) {
      if (els["nav-accessible"] && typeof saved.accessible === "boolean") {
        els["nav-accessible"].checked = saved.accessible;
      }
      els["nav-building"].value = String(saved.building_id);
      await onBuildingChange({ endNodeId: saved.end_node_id || "" });
      return;
    }

    // Default: clean empty Indoor state (NO auto outdoor GPS map hijack!)
    els["nav-building"].value = "";
    showEmptyIndoorState();
    if (!startingInOutdoor && els["start-verified-badge"]) {
      els["start-verified-badge"].className = "badge badge-grey";
      els["start-verified-badge"].textContent = "Scan QR to Start";
    }
    if (els["indoor-loc-headline"]) {
      els["indoor-loc-headline"].textContent = state.buildings.length
        ? "Select a building or scan a QR marker to start"
        : "Register a building to enable real indoor maps";
    }
    if (els["indoor-ext-count"] && els["indoor-ext-count"].textContent.trim() === "Checking GPS…") {
      els["indoor-ext-count"].className = "badge badge-grey";
      els["indoor-ext-count"].textContent = "Optional";
    }
  }

  function updateBuildingMeta(bid) {
    const meta = els["nav-building-meta"];
    if (!meta) return;
    const b = state.buildings.find((x) => x.id === bid);
    if (!b) { meta.style.display = "none"; return; }
    const loc = [b.city, b.state, b.country].filter(Boolean).join(", ");
    const tag = "Indoor Map Available";
    meta.style.display = "block";
    meta.textContent = `${tag} · ${b.category}${loc ? " · " + loc : ""} · ${b.floor_count} floor(s), ${b.landmark_count} landmark(s)`;
  }

  async function onBuildingChange(opts = {}) {
    const bid = Number(els["nav-building"].value);
    if (!bid) {
      showEmptyIndoorState();
      return;
    }
    updateBuildingMeta(bid);

    const [fRes, rRes] = await Promise.all([
      CP.apiFetch(`/api/buildings/${bid}/floors`),
      CP.apiFetch(`/api/rooms?building_id=${bid}`),
    ]);
    state.floors = fRes.ok ? (fRes.data.floors || []) : [];
    state.rooms = rRes.ok ? (rRes.data.rooms || []).filter((r) => r.node_id) : [];

    const roomOpts = state.rooms.map(
      (r) => `<option value="${r.node_id}" data-floor="${r.floor_id}">${CP.escapeHtml(r.name)} (${CP.escapeHtml(r.block_name ? `${r.block_name} · ${r.floor_label}` : r.floor_label)})</option>`
    ).join("");
    els["nav-start"].innerHTML = `<option value="">Your location has not been identified yet</option>${roomOpts}`;
    els["nav-end"].innerHTML = `<option value="">Select a destination</option>${roomOpts}`;

    if (opts.startNodeId) els["nav-start"].value = String(opts.startNodeId);
    if (opts.endNodeId) els["nav-end"].value = String(opts.endNodeId);

    state.destCategoryFilter = "all";
    state.destFloorFilter = "all";
    state.destSearchQuery = "";
    if (els["indoor-dest-search"]) els["indoor-dest-search"].value = "";
    if (els["indoor-detect-status"]) els["indoor-detect-status"].style.display = "none";

    state.currentFloorId = null;
    state.activeRoute = null;
    state.currentNodeId = opts.startNodeId ? Number(opts.startNodeId) : null;
    renderBuildingPicker();
    renderDestinationFilters();
    renderDestinationPicker();
    renderFloorTabs();
    renderJourneyOverview();
    updateCurrentIndoorSummary();
    updateFlowStrip();

    if (els["indoor-empty-map-callout"]) els["indoor-empty-map-callout"].style.display = "none";
    if (els["indoor-floor-map-card"]) els["indoor-floor-map-card"].style.display = "block";
    if (opts.floorId) {
      await loadFloorMap(opts.floorId);
    } else if (state.floors.length) {
      await loadFloorMap(state.floors[0].id);
    } else {
      // Selected building exists (e.g. freshly imported draft) but has no uploaded floor plan yet!
      if (els["indoor-empty-map-callout"] && !init.is_admin) {
        els["indoor-empty-map-callout"].style.display = "block";
      }
      map.clear(
        init.is_admin
          ? "No floor plans uploaded yet. Open Admin Studio to finish one-time setup."
          : "Indoor floor plans for this building are not published yet."
      );
      if (els["room-inspector"] && init.is_admin) {
        els["room-inspector"].style.display = "flex";
        els["room-inspector"].innerHTML =
          `<div><strong>Draft Building — One-Time Setup Needed</strong><div class="text-xs text-muted">Upload real floor plans, mark rooms/lifts/corridors, validate, and publish.</div></div>` +
          `<a class="btn btn-primary btn-sm" href="/admin?setup_building_id=${encodeURIComponent(bid)}&step=buildings">Open Setup Wizard →</a>`;
      }
    }
    saveIndoorSelection();
    // Cache navigation graph quietly for offline Dijkstra fallback
    CP.apiFetch(`/api/navigation/graph/${bid}`).then((gRes) => {
      if (gRes.ok && gRes.data && Array.isArray(gRes.data.nodes)) {
        cacheIndoorBundle(bid, { nodes: gRes.data.nodes, edges: gRes.data.edges || [] });
      }
    }).catch(() => {});
    if (state.currentNodeId && map && map.focusOnNode) {
      map.focusOnNode(state.currentNodeId, 1.25);
    }

    if (opts.autoCalculate && els["nav-start"].value && els["nav-end"].value) {
      await calculateRoute();
    }
  }

  function renderFloorTabs() {
    const routeFloors = new Set(
      state.activeRoute ? state.activeRoute.floors_visited.map((f) => f.floor_id) : []
    );
    els["floor-tabs"].innerHTML = state.floors.map((f) => {
      const floorLabel = f.block_name ? `${f.block_name} · ${f.label}` : f.label;
      return `
      <button type="button"
        class="floor-tab ${f.id === state.currentFloorId ? "active" : ""} ${routeFloors.has(f.id) ? "has-route" : ""}"
        role="tab"
        aria-selected="${f.id === state.currentFloorId}"
        data-floor-id="${f.id}">
        ${CP.escapeHtml(floorLabel)}
      </button>
    `;
    }).join("");
    els["floor-tabs"].querySelectorAll("[data-floor-id]").forEach((btn) => {
      btn.addEventListener("click", () => loadFloorMap(Number(btn.dataset.floorId)));
    });
  }

  async function loadFloorMap(floorId) {
    state.currentFloorId = floorId;
    renderFloorTabs();
    const cacheKey = `cp_floor_map_${floorId}`;
    const res = await CP.apiFetch(`/api/floors/${floorId}/map`);
    if (res.ok) {
      try { localStorage.setItem(cacheKey, JSON.stringify(res.data)); } catch (_) {}
      const ms = res.data && res.data.map_status;
      if (ms && !ms.map_ready) {
        map.clear(
          init.is_admin
            ? "This floor has no floor plan image, rooms, or nodes yet. Open Admin Studio to add them."
            : "Floor plan details for this floor have not been added yet."
        );
      } else {
        map.setFloorData(res.data);
      }
    } else {
      // Offline fallback: display previously cached floor map if internet is down
      try {
        const cached = JSON.parse(localStorage.getItem(cacheKey) || "null");
        if (cached && cached.floor) {
          map.setFloorData(cached);
          CP.toast("Offline mode — showing cached floor map.", "warn");
        } else {
          map.clear("Offline — this floor map has not been loaded on this device yet.");
          return;
        }
      } catch (_) {
        return;
      }
    }
    renderJourneyOverview();
    updateCurrentIndoorSummary();
    syncMapMarkers();
  }

  function syncMapMarkers() {
    const sId = els["nav-start"].value ? Number(els["nav-start"].value) : null;
    const eId = els["nav-end"].value ? Number(els["nav-end"].value) : null;
    map.setRoute(state.activeRoute, sId, eId, state.currentNodeId || sId);
  }

  function handleRoomClick(room) {
    const inspector = els["room-inspector"];
    inspector.style.display = "flex";
    inspector.innerHTML = `
      <div>
        <strong>${CP.escapeHtml(room.name)}</strong>
        ${room.code ? `<span class="badge badge-navy" style="margin-left:6px;">${CP.escapeHtml(room.code)}</span>` : ""}
        <div class="text-xs text-muted">${CP.escapeHtml(room.description || room.room_type)} · ${room.is_accessible ? "Accessible" : "Stairs only"}</div>
      </div>
      <div class="flex gap-2">
        ${room.node_id ? `
          <button type="button" class="btn btn-outline btn-sm" id="insp-set-start">Set as Start</button>
          <button type="button" class="btn btn-primary btn-sm" id="insp-set-end">Navigate Here</button>
        ` : `<span class="text-xs text-muted">No linked node</span>`}
      </div>
    `;
    const sBtn = document.getElementById("insp-set-start");
    const eBtn = document.getElementById("insp-set-end");
    if (sBtn) sBtn.addEventListener("click", () => {
      els["nav-start"].value = String(room.node_id);
      setSourceBadge("Manually Selected");
      state.currentNodeId = room.node_id;
      syncMapMarkers();
      CP.toast(`Starting location set to ${room.name}.`);
    });
    if (eBtn) eBtn.addEventListener("click", () => {
      els["nav-end"].value = String(room.node_id);
      if (els["nav-start"].value) calculateRoute();
      else CP.toast(`Destination set to ${room.name}. Now choose a starting location.`);
    });
  }

  /* ---------------- Route Calculation & Alternatives ---------------- */
  async function calculateRoute() {
    els["route-error"].style.display = "none";
    const bid = Number(els["nav-building"].value);
    const sId = Number(els["nav-start"].value);
    const eId = Number(els["nav-end"].value);
    const accessibleOnly = els["nav-accessible"].checked;

    if (!bid || !sId || !eId) {
      els["route-error"].textContent = !bid ? "Select a building first." : (!sId ? "Scan a QR code or select your current location." : "Select a destination.");
      els["route-error"].style.display = "flex";
      return;
    }
    if (sId === eId) {
      els["route-error"].textContent = "Starting location and destination cannot be identical.";
      els["route-error"].style.display = "flex";
      return;
    }

    const res = await CP.apiFetch("/api/navigation/route", {
      method: "POST",
      body: { building_id: bid, start_node_id: sId, end_node_id: eId, accessible_only: accessibleOnly },
    });

    if (!res.ok) {
      // Offline fallback: calculate Dijkstra shortest path locally if we have cached this building's graph
      if (res.status === 0) {
        const offlineRoute = computeOfflineRouteFromCache(bid, sId, eId, accessibleOnly);
        if (offlineRoute) {
          state.primaryRoute = offlineRoute;
          state.alternatives = [];
          renderRouteOptions([]);
          selectRoute(offlineRoute);
          CP.toast("No internet — calculated route from cached indoor map.", "warn");
          return;
        }
      }
      state.activeRoute = null;
      els["route-error"].textContent = res.status === 0
        ? "No internet connection and no cached map is available for this building yet."
        : (res.data.error || "Unable to compute route.");
      els["route-error"].style.display = "flex";
      els["route-options"].style.display = "none";
      els["steps-card"].style.display = "none";
      els["guidance-box"].style.display = "none";
      syncMapMarkers();
      return;
    }

    state.primaryRoute = res.data.primary_route;
    state.alternatives = res.data.alternatives || [];
    renderRouteOptions(res.data.blocked_edges || []);
    selectRoute(state.primaryRoute);
  }

  function renderRouteOptions(blockedEdges = []) {
    const all = [state.primaryRoute, ...state.alternatives];
    let html = all.map((r, idx) => `
      <button type="button" class="quick-item mb-2" data-route-idx="${idx}" style="${idx === 0 ? "border-color:var(--teal);background:var(--teal-soft);" : ""}">
        <div class="flex justify-between items-center" style="width:100%;">
          <strong>${CP.escapeHtml(r.label)}</strong>
          <span class="badge ${r.is_accessible ? "badge-teal" : "badge-amber"}">${r.is_accessible ? "Step-Free" : "Uses Stairs"}</span>
        </div>
        <span>${r.total_distance_m} m · ~${CP.formatDuration(r.estimated_time_s)} · ${r.multi_floor ? r.floors_visited.length + " floors" : "Same floor"}</span>
      </button>
    `).join("");

    if (blockedEdges.length) {
      html += `<div class="alert alert-warn text-xs" style="margin-bottom:0;">
        <div><strong>${blockedEdges.length} blocked path(s) avoided:</strong> ${blockedEdges.map((b) => CP.escapeHtml(b.from_label + " ↔ " + b.to_label)).join(", ")}</div>
      </div>`;
    }

    els["route-options"].innerHTML = html;
    els["route-options"].style.display = "block";
    els["route-options"].querySelectorAll("[data-route-idx]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.routeIdx);
        const chosen = all[idx];
        els["route-options"].querySelectorAll("[data-route-idx]").forEach((b) => {
          b.style.borderColor = "";
          b.style.background = "";
        });
        btn.style.borderColor = "var(--teal)";
        btn.style.background = "var(--teal-soft)";
        selectRoute(chosen);
      });
    });
  }

  async function selectRoute(route) {
    state.activeRoute = route;
    state.routeKey = computeRouteKey(route);
    state.spokenSteps = new Set();
    state.stepIndex = 0;
    state.currentNodeId = route.node_ids[0];
    els["steps-card"].style.display = "block";
    els["guidance-box"].style.display = "block";
    els["reroute-banner"].style.display = "none";

    const firstFloorId = route.floors_visited[0].floor_id;
    renderFloorTabs();
    renderJourneyOverview();
    if (state.currentFloorId !== firstFloorId) {
      await loadFloorMap(firstFloorId);
    } else {
      syncMapMarkers();
    }
    updateCurrentIndoorSummary();

    renderStepsList();
    renderGuidanceStep(false);
    setNavStatus("idle");
  }

  function renderStepsList() {
    const route = state.activeRoute;
    if (!route) return;
    els["steps-summary"].textContent =
      `${route.total_distance_m} m total · ~${CP.formatDuration(route.estimated_time_s)} · ${route.steps.length} steps`;

    els["steps-list"].innerHTML = route.steps.map((s, idx) => `
      <div class="step-item ${idx === state.stepIndex ? "active" : ""} ${idx < state.stepIndex ? "done" : ""}" data-step-idx="${idx}" role="button" tabindex="0">
        <span class="step-badge-num">${idx + 1}</span>
        <div>
          <div>${CP.escapeHtml(s.instruction)}</div>
          <small class="text-muted">${CP.escapeHtml(s.floor_label)}${s.is_floor_change ? " · Floor Transition" : ""}</small>
        </div>
        <span class="text-xs mono text-muted">${s.distance_m > 0 ? s.distance_m + "m" : ""}</span>
      </div>
    `).join("");

    els["steps-list"].querySelectorAll("[data-step-idx]").forEach((row) => {
      row.addEventListener("click", () => goToStep(Number(row.dataset.stepIdx), true));
      row.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          goToStep(Number(row.dataset.stepIdx), true);
        }
      });
    });
  }

  function remainingDistanceFrom(idx) {
    if (!state.activeRoute) return 0;
    return state.activeRoute.steps
      .slice(idx)
      .reduce((sum, s) => sum + Number(s.distance_m || 0), 0)
      .toFixed(1);
  }

  async function goToStep(idx, autoSpeak = true) {
    if (!state.activeRoute) return;
    const total = state.activeRoute.steps.length;
    state.stepIndex = Math.max(0, Math.min(total - 1, idx));
    const step = state.activeRoute.steps[state.stepIndex];
    state.currentNodeId = step.from_node_id;

    // Auto-switch floor map on multi-floor transitions
    const targetFloor = step.floor_id;
    if (targetFloor && targetFloor !== state.currentFloorId) {
      await loadFloorMap(targetFloor);
    } else {
      syncMapMarkers();
    }

    renderStepsList();
    renderGuidanceStep(autoSpeak);

    if (state.sessionId && state.navStatus === "active") {
      CP.apiFetch(`/api/navigation/sessions/${state.sessionId}`, {
        method: "PATCH",
        body: { status: "active", current_node_id: state.currentNodeId, current_step_index: state.stepIndex },
      });
    }
  }

  function directionSymbol(icon) {
    switch (icon) {
      case "left": return "←";
      case "right": return "→";
      case "lift": return "⇅";
      case "stairs": return "⇵";
      case "destination": return "✓";
      default: return "↑";
    }
  }

  function renderGuidanceStep(shouldSpeak) {
    const route = state.activeRoute;
    if (!route) return;
    const total = route.steps.length;
    const step = route.steps[state.stepIndex];
    const pct = total > 1 ? Math.round((state.stepIndex / (total - 1)) * 100) : 100;
    const destNode = route.nodes[route.nodes.length - 1];

    els["guidance-step-tag"].textContent = `Step ${state.stepIndex + 1} of ${total}`;
    els["guidance-floor-tag"].textContent = `Current: ${step.floor_label}`;
    if (els["guidance-dest-floor-tag"] && destNode) {
      els["guidance-dest-floor-tag"].textContent = `Destination: ${destNode.floor_label}`;
    }
    els["guidance-remaining-tag"].textContent = `${remainingDistanceFrom(state.stepIndex)} m remaining`;
    // Memory-loss friendly: show ONE short simple instruction at a time!
    const shortText = step.simple_instruction || step.instruction;
    els["guidance-instruction"].textContent = shortText;
    if (els["guidance-direction-icon"]) {
      els["guidance-direction-icon"].textContent = directionSymbol(step.icon);
    }
    if (els["guidance-next-landmark"]) {
      if (step.landmark_name && step.action !== "arrive") {
        els["guidance-next-landmark"].style.display = "block";
        els["guidance-next-landmark"].textContent = `Look for: ${step.landmark_name}`;
      } else {
        els["guidance-next-landmark"].style.display = "none";
      }
      if (els["guidance-next-instruction"]) {
        // Hide upcoming instruction so only one instruction appears at a time
        els["guidance-next-instruction"].style.display = "none";
        els["guidance-next-instruction"].textContent = "";
      }
    }
    updateFlowStrip();
    els["guidance-progress-fill"].style.width = `${pct}%`;
    els["guidance-progressbar"].setAttribute("aria-valuenow", String(pct));

    const isLast = state.stepIndex === total - 1;
    els["ctrl-arrive"].style.display = isLast && state.navStatus !== "completed" ? "inline-flex" : "none";
    els["ctrl-next"].disabled = isLast;
    els["ctrl-prev"].disabled = state.stepIndex === 0;

    if (shouldSpeak && state.navStatus !== "paused") {
      const stepLang = baseLang(state.selectedLanguage || "en");
      const remDist = `${remainingDistanceFrom(state.stepIndex)} m`;
      const spokenStep = (stepLang !== "en" && window.CPVoice && typeof window.CPVoice.formatAnnouncement === "function")
        ? window.CPVoice.formatAnnouncement("next_step", { instruction: shortText, distance: remDist }, stepLang)
        : shortText;
      speak(spokenStep, { stepKey: `${state.routeKey}:${state.stepIndex}` });
    }
  }

  /* ---------------- Session Lifecycle ---------------- */
  async function startNavigation() {
    if (!state.activeRoute) return;
    const startOpt = els["nav-start"].selectedOptions[0];
    const endOpt = els["nav-end"].selectedOptions[0];
    const startName = (startOpt && startOpt.textContent) || state.activeRoute.nodes[0].label;
    const endName = (endOpt && endOpt.textContent) || state.activeRoute.nodes[state.activeRoute.nodes.length - 1].label;

    if (!state.sessionId) {
      const res = await CP.apiFetch("/api/navigation/sessions", {
        method: "POST",
        body: {
          building_id: Number(els["nav-building"].value),
          start_node_id: state.activeRoute.node_ids[0],
          end_node_id: state.activeRoute.node_ids[state.activeRoute.node_ids.length - 1],
          start_label: startName,
          end_label: endName,
          start_source: state.startSource === "Indoor Location Unavailable" ? "Manually Selected" : state.startSource,
          accessible_only: els["nav-accessible"].checked,
          route_id: state.activeRoute.route_id,
        },
      });
      if (res.ok) {
        state.sessionId = res.data.session_id;
        CP.toast("Guided navigation session started and saved.");
      }
    }
    setNavStatus("active");
    renderGuidanceStep(false);

    if (state.startSource === "Indoor Location Unavailable") {
      CP.toast("Indoor location is unknown. Scan a registered landmark/QR or select your starting location manually to enable verified route deviation alerts.", "warn");
    }
    if (window.CP_ALERTS && window.CP_ALERTS.recordActivity) {
      window.CP_ALERTS.recordActivity();
    }

    // Announce starting location, destination, and first real route step in the user's selected language
    const firstStep = state.activeRoute.steps[state.stepIndex];
    const announcementKey = `${state.routeKey}:start:${state.stepIndex}`;
    const firstText = firstStep ? (firstStep.simple_instruction || firstStep.instruction) : "";
    const totalDist = `${Math.round(Number(state.activeRoute.total_distance_m || 0))} m`;
    const estMin = Math.max(1, Math.round(Number(state.activeRoute.estimated_time_s || 60) / 60));
    const startAnnouncement = (window.CPVoice && typeof window.CPVoice.formatAnnouncement === "function")
      ? window.CPVoice.formatAnnouncement("journey_start", {
          origin: startName,
          dest: endName,
          distance: totalDist,
          duration: `${estMin} min`,
          first: firstText,
        }, state.selectedLanguage || "en")
      : `Starting navigation from ${startName} to ${endName}. ${firstText}`;
    state.spokenSteps.add(`${state.routeKey}:${state.stepIndex}`);
    speak(startAnnouncement, { stepKey: announcementKey });
  }

  async function togglePause() {
    if (!state.sessionId && state.navStatus === "idle") return;
    const next = state.navStatus === "paused" ? "active" : "paused";
    setNavStatus(next);
    if (next === "paused") {
      cancelSpeech();
    } else if (state.activeRoute) {
      speak(`Navigation resumed. ${state.activeRoute.steps[state.stepIndex].instruction}`, { force: true });
    }
    if (state.sessionId) {
      await CP.apiFetch(`/api/navigation/sessions/${state.sessionId}`, {
        method: "PATCH",
        body: { status: next, current_node_id: state.currentNodeId, current_step_index: state.stepIndex },
      });
    }
  }

  async function confirmArrival() {
    setNavStatus("completed");
    els["ctrl-arrive"].style.display = "none";
    const destLabel = state.activeRoute
      ? state.activeRoute.nodes[state.activeRoute.nodes.length - 1].label
      : "your destination";
    if (state.sessionId) {
      await CP.apiFetch(`/api/navigation/sessions/${state.sessionId}`, {
        method: "PATCH",
        body: { status: "completed", current_node_id: state.currentNodeId, current_step_index: state.stepIndex },
      });
    }
    const arrivedMsg = (window.CPVoice && typeof window.CPVoice.formatAnnouncement === "function")
      ? window.CPVoice.formatAnnouncement("arrived", { dest: destLabel }, state.selectedLanguage || "en")
      : `You have reached your destination, ${destLabel}. Arrival confirmed. Navigation complete.`;
    speak(arrivedMsg, { force: true });
    CP.toast("Arrival confirmed! Session marked completed in history.");
    state.sessionId = null;
  }

  async function stopNavigation() {
    cancelSpeech();
    setNavStatus("stopped");
    if (state.sessionId) {
      await CP.apiFetch(`/api/navigation/sessions/${state.sessionId}`, {
        method: "PATCH",
        body: { status: "cancelled", current_node_id: state.currentNodeId, current_step_index: state.stepIndex },
      });
    }
    state.sessionId = null;
    CP.toast("Navigation stopped.", "warn");
  }

  async function resumeExistingSession(sessionId) {
    const res = await CP.apiFetch(`/api/navigation/sessions/${sessionId}`);
    if (!res.ok) {
      CP.toast("Could not load saved session.", "error");
      return;
    }
    const s = res.data.session;
    els["nav-building"].value = String(s.building_id);
    els["nav-accessible"].checked = Boolean(s.accessible_only);
    setSourceBadge(s.start_source || "Manually Selected");
    await onBuildingChange({ startNodeId: s.start_node_id, endNodeId: s.end_node_id });
    state.sessionId = s.status === "active" || s.status === "paused" ? s.id : null;
    state.activeRoute = s.route;
    state.routeKey = computeRouteKey(s.route);
    state.spokenSteps = new Set();
    state.primaryRoute = s.route;
    state.alternatives = [];
    state.stepIndex = s.current_step_index || 0;
    state.currentNodeId = s.current_node_id || s.start_node_id;
    els["steps-card"].style.display = "block";
    els["guidance-box"].style.display = "block";
    if (s.route && s.route.floors_visited && s.route.floors_visited[0]) {
      await loadFloorMap(s.route.floors_visited[0].floor_id);
    }
    renderStepsList();
    renderGuidanceStep(false);
    setNavStatus(s.status);
  }

  /* ---------------- Dynamic Rerouting ---------------- */
  function openRerouteModal() {
    if (!state.activeRoute || !state.activeRoute.segments.length) return;
    const segs = state.activeRoute.segments;
    const nodeLabels = {};
    state.activeRoute.nodes.forEach((n) => { nodeLabels[n.id] = n.label; });
    els["block-segment-select"].innerHTML = segs.map(
      (seg) => `<option value="${seg.edge_id}">${CP.escapeHtml(nodeLabels[seg.from_node_id] || seg.from_node_id)} ↔ ${CP.escapeHtml(nodeLabels[seg.to_node_id] || seg.to_node_id)} (${seg.edge_type}, ${seg.distance_m} m)</option>`
    ).join("");
    els["block-modal"].classList.add("open");
  }

  async function performReroute() {
    const blockedEdgeId = Number(els["block-segment-select"].value);
    els["block-modal"].classList.remove("open");

    const currentNode = state.currentNodeId || state.activeRoute.node_ids[0];
    let res;
    if (state.sessionId) {
      res = await CP.apiFetch(`/api/navigation/sessions/${state.sessionId}/recalculate`, {
        method: "POST",
        body: {
          current_node_id: currentNode,
          accessible_only: els["nav-accessible"].checked,
          blocked_edge_ids: [blockedEdgeId],
          reason: "A corridor segment ahead was reported blocked.",
        },
      });
    } else {
      res = await CP.apiFetch("/api/navigation/route", {
        method: "POST",
        body: {
          building_id: Number(els["nav-building"].value),
          start_node_id: currentNode,
          end_node_id: Number(els["nav-end"].value),
          accessible_only: els["nav-accessible"].checked,
          blocked_edge_ids: [blockedEdgeId],
        },
      });
    }

    if (!res.ok) {
      els["reroute-banner"].textContent = res.data.error || "No alternative route available around the blocked corridor.";
      els["reroute-banner"].style.display = "flex";
      speak("Warning. No alternate route is available around the blocked segment.");
      return;
    }

    const newRoute = res.data.route || res.data.primary_route;
    state.activeRoute = newRoute;
    state.routeKey = computeRouteKey(newRoute) + `:reroute:${Date.now()}`;
    state.spokenSteps = new Set();
    state.stepIndex = 0;
    renderStepsList();
    syncMapMarkers();
    els["reroute-banner"].innerHTML = `<strong>Route Recalculated:</strong> Bypassed the blocked segment. New path is ${newRoute.total_distance_m} m (~${CP.formatDuration(newRoute.estimated_time_s)}).`;
    els["reroute-banner"].style.display = "flex";
    renderGuidanceStep(false);
    const first = newRoute.steps[0];
    state.spokenSteps.add(`${state.routeKey}:0`);
    speak(`Route recalculated due to a blocked corridor. ${first ? first.instruction : ""}`, { force: true });
    CP.toast("Route dynamically recalculated!", "warn");
  }

  /* ---------------- Camera Navigation & Real-Time QR Scanning ---------------- */
  function setCameraStatus(text, cls = "badge-grey") {
    if (!els["camera-status-badge"]) return;
    els["camera-status-badge"].className = `badge ${cls}`;
    els["camera-status-badge"].innerHTML = `<span class="badge-dot"></span>${CP.escapeHtml(text)}`;
  }

  function updateDetectedLandmarkBox(lm, confPct = null, sourceLabel = "") {
    const el = els["camera-detected-landmark"];
    if (!el) return;
    if (!lm) {
      el.innerHTML = `<strong>Detected Landmark:</strong> None detected yet.`;
      return;
    }
    const floorText = lm.floor_number !== undefined && lm.floor_number !== null
      ? `${lm.floor_label} (Level ${lm.floor_number})`
      : lm.floor_label;
    el.innerHTML =
      `<strong>Detected Landmark:</strong> ${CP.escapeHtml(lm.name)}<br />` +
      `<strong>Building:</strong> ${CP.escapeHtml(lm.building_name)} · ` +
      `<strong>Floor:</strong> ${CP.escapeHtml(floorText)}` +
      (confPct !== null ? ` · <strong>Confidence:</strong> ${confPct}%` : "") +
      (sourceLabel ? ` · <span class="badge ${CP.sourceBadgeClass(sourceLabel)}" style="padding:2px 7px;font-size:0.66rem;">${CP.escapeHtml(sourceLabel)}</span>` : "");
  }

  async function refreshCameraDevices() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return;
    try {
      const all = await navigator.mediaDevices.enumerateDevices();
      state.cameraDevices = all.filter((d) => d.kind === "videoinput");
      const count = state.cameraDevices.length;
      if (els["btn-cam-switch"]) {
        if (count > 1) {
          els["btn-cam-switch"].disabled = !state.cameraStream;
          els["btn-cam-switch"].textContent = `🔄 Switch Camera (${count})`;
        } else {
          els["btn-cam-switch"].disabled = true;
          els["btn-cam-switch"].textContent = count === 1 ? "Single Camera" : "No Switch";
        }
      }
      if (state.cameraStream && els["camera-device-label"]) {
        const track = state.cameraStream.getVideoTracks()[0];
        const trackLabel = (track && track.label) || "Default Camera";
        els["camera-device-label"].textContent = `Camera device: ${trackLabel}${count > 1 ? ` (${state.cameraIndex + 1} of ${count})` : ""}`;
      }
    } catch (_) {}
  }

  function releaseCameraTracks() {
    stopContinuousScan();
    if (state.cameraStream) {
      try {
        state.cameraStream.getTracks().forEach((t) => t.stop());
      } catch (_) {}
      state.cameraStream = null;
    }
    if (els["camera-video"]) els["camera-video"].srcObject = null;
  }

  function describeCameraError(err) {
    const name = (err && err.name) || "";
    if (!window.isSecureContext && location.hostname !== "localhost" && location.hostname !== "127.0.0.1") {
      return { badge: "HTTPS Required", msg: "Browser camera access requires HTTPS or localhost. Use image upload or manual starting location selection." };
    }
    if (name === "NotAllowedError" || name === "PermissionDeniedError") {
      return { badge: "Permission Denied", msg: "Camera permission was denied. Allow camera access in your browser settings and click Open Camera again, or use image upload / manual selection." };
    }
    if (name === "NotFoundError" || name === "DevicesNotFoundError") {
      return { badge: "Camera Unavailable", msg: "No camera device was detected on this computer or phone. Use image upload or manual starting location selection." };
    }
    if (name === "NotReadableError" || name === "TrackStartError") {
      return { badge: "Camera In Use", msg: "Your camera is currently busy in another browser tab or application. Close the other camera app and try again." };
    }
    if (name === "SecurityError") {
      return { badge: "Blocked", msg: "Browser security settings blocked camera access. Open CognitivePath via HTTPS or localhost." };
    }
    return { badge: "Camera Error", msg: `Could not open camera (${(err && err.message) || name || "unknown error"}). Use image upload or manual location fallback.` };
  }

  async function startCamera(deviceId = null) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      setCameraStatus("Camera Unavailable", "badge-danger");
      showCameraResult({ ok: false, error: "MediaDevices Camera API is unavailable in this browser or context (requires HTTPS or localhost). Use image upload or manual location fallback." });
      return;
    }

    // Release any previous stream first to prevent conflicts on switch
    releaseCameraTracks();
    setCameraStatus("Requesting Permission…", "badge-amber");
    if (els["camera-device-label"]) els["camera-device-label"].textContent = "Waiting for browser camera permission…";

    const videoConstraint = deviceId
      ? { deviceId: { exact: deviceId }, width: { ideal: 1280 }, height: { ideal: 720 } }
      : { facingMode: { ideal: state.facingMode }, width: { ideal: 1280 }, height: { ideal: 720 } };

    let stream = null;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: videoConstraint, audio: false });
    } catch (firstErr) {
      // Retry with minimal constraints for single-webcam laptops that reject ideal resolution/facingMode
      if (firstErr && firstErr.name === "OverconstrainedError") {
        try {
          stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: false });
        } catch (retryErr) {
          const info = describeCameraError(retryErr);
          setCameraStatus(info.badge, "badge-danger");
          if (els["camera-device-label"]) els["camera-device-label"].textContent = `Camera device: ${info.badge}`;
          showCameraResult({ ok: false, error: info.msg });
          return;
        }
      } else {
        const info = describeCameraError(firstErr);
        setCameraStatus(info.badge, "badge-danger");
        if (els["camera-device-label"]) els["camera-device-label"].textContent = `Camera device: ${info.badge}`;
        showCameraResult({ ok: false, error: info.msg });
        return;
      }
    }

    state.cameraStream = stream;
    const video = els["camera-video"];
    video.srcObject = stream;
    video.style.display = "block";
    els["camera-placeholder"].style.display = "none";
    els["camera-reticle"].style.display = "block";

    els["btn-cam-start"].disabled = true;
    els["btn-cam-stop"].disabled = false;
    els["btn-cam-capture"].disabled = false;
    if (els["btn-cam-describe"]) els["btn-cam-describe"].disabled = false;
    els["btn-cam-scan"].disabled = false;

    setCameraStatus("Camera Active", "badge-teal");
    await refreshCameraDevices();
    if (deviceId) {
      const idx = state.cameraDevices.findIndex((d) => d.deviceId === deviceId);
      if (idx >= 0) state.cameraIndex = idx;
    }
    CP.toast("Camera active. Click Start Scanning for live QR detection or Scan QR Code for a single frame.");
  }

  function stopCamera() {
    releaseCameraTracks();
    els["camera-video"].style.display = "none";
    els["camera-placeholder"].style.display = "block";
    els["camera-reticle"].style.display = "none";
    els["btn-cam-start"].disabled = false;
    els["btn-cam-stop"].disabled = true;
    els["btn-cam-capture"].disabled = true;
    if (els["btn-cam-describe"]) els["btn-cam-describe"].disabled = true;
    els["btn-cam-scan"].disabled = true;
    els["btn-cam-switch"].disabled = true;
    setCameraStatus("Inactive", "badge-grey");
    if (els["camera-device-label"]) els["camera-device-label"].textContent = "Camera device: Stopped (tracks released)";
  }

  async function switchCamera() {
    if (!state.cameraStream) return;
    await refreshCameraDevices();
    if (state.cameraDevices.length > 1) {
      state.cameraIndex = (state.cameraIndex + 1) % state.cameraDevices.length;
      const nextDev = state.cameraDevices[state.cameraIndex];
      await startCamera(nextDev.deviceId);
    } else {
      state.facingMode = state.facingMode === "environment" ? "user" : "environment";
      await startCamera(null);
    }
  }

  function grabScaledFrameDataUrl(maxWidth = 720, quality = 0.8) {
    const video = els["camera-video"];
    if (!video || !video.videoWidth || !video.videoHeight) return null;
    const scale = Math.min(1, maxWidth / video.videoWidth);
    const w = Math.max(1, Math.round(video.videoWidth * scale));
    const h = Math.max(1, Math.round(video.videoHeight * scale));
    const canvas = els["camera-canvas"];
    canvas.width = w;
    canvas.height = h;
    canvas.getContext("2d").drawImage(video, 0, 0, w, h);
    return canvas.toDataURL("image/jpeg", quality);
  }

  async function tryLocalBarcodeDetect(canvas) {
    if (typeof window === "undefined" || !("BarcodeDetector" in window)) return "";
    try {
      const detector = new window.BarcodeDetector({ formats: ["qr_code"] });
      const codes = await detector.detect(canvas);
      return codes && codes[0] && codes[0].rawValue ? String(codes[0].rawValue).trim() : "";
    } catch (_) {
      return "";
    }
  }

  async function scanCurrentFrame(isContinuous = false) {
    if (state.scanInFlight) return;
    const dataUrl = grabScaledFrameDataUrl(isContinuous ? 640 : 960, isContinuous ? 0.78 : 0.88);
    if (!dataUrl) {
      if (!isContinuous) CP.toast("Camera is still initializing. Try again in a moment.", "warn");
      return;
    }

    state.scanInFlight = true;
    if (!isContinuous) {
      els["btn-cam-capture"].disabled = true;
      els["btn-cam-capture"].textContent = "Scanning…";
      setCameraStatus("Analyzing Frame…", "badge-amber");
    }

    try {
      const res = await CP.apiFetch("/api/landmarks/identify", {
        method: "POST",
        body: { image_data: dataUrl, building_id: Number(els["nav-building"].value) },
      });
      let d = res.data || {};
      // Offline / unreachable server fallback: try local browser BarcodeDetector QR decoding
      if (!res.ok && res.status === 0 && els["camera-canvas"]) {
        const localQr = await tryLocalBarcodeDetect(els["camera-canvas"]);
        if (localQr) {
          d = {
            ok: true,
            matched: false,
            position_confirmed: false,
            detected_text: localQr,
            method: "Local QR Decoder (Offline)",
            message: `No internet connection. Decoded QR "${localQr}", but cannot verify it against the database while offline.`,
          };
        }
      }
      if (isContinuous) {
        // In live scanning loop, update UI only when a QR was actually decoded or landmark matched
        if (d.matched && d.landmark) {
          const qrKey = d.detected_text || String(d.landmark.id);
          const now = Date.now();
          if (qrKey !== state.lastScannedQr || now - state.lastScannedAt > 6000) {
            state.lastScannedQr = qrKey;
            state.lastScannedAt = now;
            setCameraStatus("Landmark Verified", "badge-teal");
            await showCameraResult(d);
            stopContinuousScan(); // Pause live scan once verified so user can follow directions
          }
        } else if (d.detected_text && d.method === "OpenCV QR Code Detection") {
          // Unknown/unregistered QR decoded honestly!
          const now = Date.now();
          if (d.detected_text !== state.lastScannedQr || now - state.lastScannedAt > 5000) {
            state.lastScannedQr = d.detected_text;
            state.lastScannedAt = now;
            setCameraStatus("Unknown QR", "badge-danger");
            await showCameraResult(d);
          }
        }
      } else {
        setCameraStatus(d.matched ? "Landmark Verified" : (d.detected_text ? "Unknown QR" : "No Match"), d.matched ? "badge-teal" : "badge-amber");
        await showCameraResult(d);
      }
    } finally {
      state.scanInFlight = false;
      if (!isContinuous) {
        els["btn-cam-capture"].disabled = !state.cameraStream;
        els["btn-cam-capture"].textContent = "Scan QR Code";
      }
    }
  }

  function startContinuousScan() {
    if (!state.cameraStream || state.scanningActive) return;
    state.scanningActive = true;
    state.lastScannedQr = "";
    els["btn-cam-scan"].textContent = "⏸ Pause Scanning";
    els["btn-cam-scan"].setAttribute("aria-pressed", "true");
    setCameraStatus("Scanning QR…", "badge-amber");

    // Efficient polling with inFlight lock — never queues overlapping requests
    scanTimer = setInterval(() => {
      if (!state.cameraStream || document.hidden) return;
      scanCurrentFrame(true);
    }, 900);
  }

  function stopContinuousScan() {
    state.scanningActive = false;
    if (scanTimer) {
      clearInterval(scanTimer);
      scanTimer = null;
    }
    if (els["btn-cam-scan"]) {
      els["btn-cam-scan"].textContent = "▶ Start Scanning";
      els["btn-cam-scan"].setAttribute("aria-pressed", "false");
    }
    if (state.cameraStream) {
      setCameraStatus("Camera Active", "badge-teal");
    }
  }

  function toggleContinuousScan() {
    if (state.scanningActive) stopContinuousScan();
    else startContinuousScan();
  }

  async function describeSurroundings() {
    if (!state.cameraStream) {
      CP.toast("Open the camera first to describe visible surroundings.", "warn");
      return;
    }
    const dataUrl = grabScaledFrameDataUrl(640, 0.8);
    if (!dataUrl) {
      CP.toast("Camera is still warming up. Try again in a moment.", "warn");
      return;
    }
    const btn = els["btn-cam-describe"];
    if (btn) { btn.disabled = true; btn.textContent = "Analyzing…"; }
    const res = await CP.apiFetch("/api/landmarks/analyze-scene", {
      method: "POST",
      body: { image_data: dataUrl },
    });
    if (btn) { btn.disabled = false; btn.textContent = "Describe Surroundings (Scene Cues Only)"; }

    const box = els["camera-result"];
    if (!box) return;
    box.style.display = "block";
    if (!res.ok) {
      box.innerHTML = `<div class="alert alert-warn text-xs" style="margin-bottom:0;">${CP.escapeHtml((res.data && res.data.error) || "Could not analyze surroundings right now.")}</div>`;
      return;
    }
    const d = res.data || {};
    const cuesHtml = (d.cues || []).map((c) =>
      `<span class="badge badge-grey" style="font-size:0.65rem;padding:2px 6px;">${CP.escapeHtml(c.label)}</span>`
    ).join(" ");
    box.innerHTML = `
      <div class="alert alert-info text-xs" style="flex-direction:column;gap:5px;margin-bottom:0;">
        <div><strong>Scene Cue (Not Localization):</strong> ${CP.escapeHtml(d.spoken_description || "")}</div>
        ${cuesHtml ? `<div class="flex flex-wrap gap-1">${cuesHtml}</div>` : ""}
        <div style="opacity:0.85;">${CP.escapeHtml(d.honest_note || "")}</div>
      </div>
    `;
    if (d.spoken_description) speak(d.spoken_description, { force: true });
  }

  async function loadPositioningCapabilities() {
    const el = els["indoor-capabilities-live"];
    if (!el) return;
    const res = await CP.apiFetch("/api/locations/indoor-capabilities");
    if (!res.ok || !res.data || !Array.isArray(res.data.technologies)) {
      el.textContent = "Could not load platform capabilities right now.";
      return;
    }
    el.innerHTML =
      `<div style="margin-bottom:4px;"><strong>Platform:</strong> ${CP.escapeHtml(res.data.platform || "")}</div>` +
      `<ul style="margin:4px 0 0 18px;padding:0;line-height:1.5;">` +
      res.data.technologies.map((t) => {
        const flag = t.web_supported ? "Web Ready" : "Native / Hardware Required";
        const note = t.web_note || t.accuracy_note || "";
        return `<li><strong>${CP.escapeHtml(t.name)}</strong> [${flag}]: ${CP.escapeHtml(note)} <em>(${CP.escapeHtml(t.requires_hardware || "")})</em></li>`;
      }).join("") +
      `</ul>`;
  }

  async function captureAndIdentify() {
    await scanCurrentFrame(false);
  }

  // Always release camera tracks when leaving page or switching tabs
  window.addEventListener("pagehide", releaseCameraTracks);
  window.addEventListener("beforeunload", releaseCameraTracks);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && state.scanningActive) {
      stopContinuousScan();
    }
  });

  async function uploadLandmarkImage(file) {
    if (!file) return;
    const fd = new FormData();
    fd.append("image", file);
    fd.append("building_id", els["nav-building"].value);
    const res = await CP.apiFetch("/api/landmarks/identify", { method: "POST", body: fd });
    showCameraResult(res.data);
  }

  async function matchManualSign() {
    const txt = els["manual-sign-input"].value.trim();
    if (!txt) return;
    const res = await CP.apiFetch("/api/landmarks/match-text", {
      method: "POST",
      body: { sign_text: txt, building_id: Number(els["nav-building"].value) },
    });
    showCameraResult(res.data);
  }

  async function applyConfirmedLandmark(lm, source, opts = {}) {
    if (!lm || !lm.node_id) {
      CP.toast("This landmark is not linked to a navigation node yet.", "warn");
      return;
    }
    const skipPersist = Boolean(opts.skipPersist || state.demoModeActive);
    const currentBuildingId = Number(els["nav-building"].value || 0);
    // Save previous planned start node before updating current position so Guide Me Back works!
    const previousStartNodeId = state.activeRoute ? state.activeRoute.node_ids[0] : null;
    const savedEnd = els["nav-end"].value;

    // Detect route deviation ONLY from reliable verified camera positioning!
    const hadActiveRoute = Boolean(state.activeRoute && savedEnd && Number(savedEnd) !== lm.node_id);
    const deviated =
      hadActiveRoute &&
      source === "Camera Landmark Identified" &&
      !state.activeRoute.node_ids.includes(lm.node_id);

    if (window.CP_ALERTS && typeof window.CP_ALERTS.recordActivity === "function") {
      window.CP_ALERTS.recordActivity();
    }

    // CRITICAL FIX: If the scanned QR belongs to a building not yet loaded in #nav-building
    // (for example, a registered DEMO QR code scanned before clicking Demo Mode), load that building first!
    if (lm.building_id && !state.buildings.some((b) => b.id === Number(lm.building_id))) {
      const bRes = await CP.apiFetch("/api/buildings?include_demo=1");
      if (bRes.ok && Array.isArray(bRes.data.buildings)) {
        const matchedBldg = bRes.data.buildings.find((b) => b.id === Number(lm.building_id));
        if (matchedBldg) {
          state.buildings = [...state.buildings, matchedBldg];
          const isDemoBldg = Boolean(matchedBldg.is_demo);
          if (isDemoBldg) {
            state.demoModeActive = true;
            if (els["demo-mode-banner"]) els["demo-mode-banner"].style.display = "flex";
            if (els["btn-launch-demo-indoor"]) {
              els["btn-launch-demo-indoor"].textContent = "Demo Active";
              els["btn-launch-demo-indoor"].className = "btn btn-amber";
            }
          }
          els["nav-building"].innerHTML =
            `<option value="">Select a building</option>` +
            state.buildings.map((b) => `<option value="${b.id}">${CP.escapeHtml(b.name)}${b.is_demo ? " [DEMO]" : ""}</option>`).join("");
        }
      }
    }

    const effectiveSource = state.demoModeActive && !skipPersist ? "Simulated Demo Position" : source;
    setSourceBadge(effectiveSource);
    state.currentNodeId = lm.node_id;
    // Save fresh QR/landmark verification (4h TTL) ONLY for real non-demo scans
    if (!skipPersist && !state.demoModeActive && source === "Camera Landmark Identified" && lm.node_id && lm.building_id) {
      CP.saveLastPosition({
        building_id: lm.building_id,
        building_name: lm.building_name || "",
        floor_id: lm.floor_id,
        floor_label: lm.floor_label || "",
        node_id: lm.node_id,
        label: lm.name || "",
        source: "Camera Landmark Identified",
        timestamp: Date.now(),
      });
    }

    if (lm.building_id && lm.building_id !== currentBuildingId) {
      els["nav-building"].value = String(lm.building_id);
      await onBuildingChange({ startNodeId: lm.node_id, floorId: lm.floor_id, endNodeId: savedEnd });
    } else {
      els["nav-start"].value = String(lm.node_id);
      await loadFloorMap(lm.floor_id);
      if (savedEnd) els["nav-end"].value = savedEnd;
      renderDestinationPicker();
      updateCurrentIndoorSummary();
      updateFlowStrip();
    }
    if (map && map.focusOnNode) map.focusOnNode(lm.node_id, 1.3);

    if (deviated) {
      const doGuideBack = async () => {
        if (!previousStartNodeId || previousStartNodeId === lm.node_id) {
          CP.toast("You are already near your starting location.", "info");
          return;
        }
        els["nav-start"].value = String(lm.node_id);
        els["nav-end"].value = String(previousStartNodeId);
        state.sessionId = null;
        await calculateRoute();
      };
      const doRecalc = async () => {
        els["nav-start"].value = String(lm.node_id);
        if (savedEnd) els["nav-end"].value = savedEnd;
        await calculateRoute();
      };

      els["reroute-banner"].innerHTML =
        `<div><strong>No worries — let's find your way gently.</strong> You are now near ${CP.escapeHtml(lm.name)} (${CP.escapeHtml(lm.floor_label)}). Choose what feels easiest:</div>` +
        `<div class="flex flex-wrap gap-2 mt-2">` +
        `<button type="button" class="btn btn-primary btn-sm" id="dev-guide-back-btn">↩ Guide Me Back</button>` +
        `<button type="button" class="btn btn-amber btn-sm" id="dev-recalc-btn">Continue From Here</button>` +
        `</div>`;
      els["reroute-banner"].style.display = "flex";
      const gbBtn = document.getElementById("dev-guide-back-btn");
      const rcBtn = document.getElementById("dev-recalc-btn");
      if (gbBtn) gbBtn.addEventListener("click", doGuideBack);
      if (rcBtn) rcBtn.addEventListener("click", doRecalc);

      if (window.CP_ALERTS && typeof window.CP_ALERTS.triggerDeviationAlert === "function") {
        const resAlert = await window.CP_ALERTS.triggerDeviationAlert({
          landmark: lm,
          buildingId: lm.building_id || currentBuildingId,
          onGuideBack: doGuideBack,
          onRecalculate: doRecalc,
        });
        if (!resAlert || !resAlert.shown) {
          speak(`Route deviation detected. You are at ${lm.name} on ${lm.floor_label}. Recalculating your route.`, { force: true });
          await doRecalc();
        }
      } else {
        speak(`Route deviation detected. You are at ${lm.name} on ${lm.floor_label}. Recalculating your route.`, { force: true });
        await doRecalc();
      }
      CP.toast(`Route deviation detected at ${lm.name}.`, "warn");
    } else {
      if (hadActiveRoute) {
        CP.toast(`Position updated to ${lm.name} (${lm.floor_label}). Remaining route updated.`);
        await calculateRoute();
        speak(`Position updated to ${lm.name} on ${lm.floor_label}. Remaining route updated.`, { force: true });
      } else {
        CP.toast(`Indoor location confirmed: ${lm.name} (${lm.building_name}, ${lm.floor_label}).`);
        speak(`Location verified: ${lm.name} on ${lm.floor_label}, ${lm.building_name}.`, { force: true });
      }
    }
  }

  async function showCameraResult(data) {
    const box = els["camera-result"];
    box.style.display = "block";
    if (!data || data.ok === false) {
      box.innerHTML = `<div class="alert alert-error text-xs" style="margin-bottom:0;">${CP.escapeHtml((data && data.error) || "Recognition error.")}</div>`;
      return;
    }

    if (data.matched && data.landmark) {
      const lm = data.landmark;
      const confPct = Math.round((data.confidence || 0) * 100);
      const isCamera = data.source_label === "Camera Landmark Identified";
      const autoConfirmed = isCamera && data.position_confirmed && Boolean(lm.node_id);
      const floorText = lm.floor_number !== undefined && lm.floor_number !== null
        ? `${lm.floor_label} (Level ${lm.floor_number})`
        : lm.floor_label;

      box.innerHTML = `
        <div class="alert alert-info text-xs" style="flex-direction:column;margin-bottom:0;">
          <div><strong>${CP.escapeHtml(data.message)}</strong></div>
          <div>
            <strong>Building:</strong> ${CP.escapeHtml(lm.building_name)} ·
            <strong>Floor:</strong> ${CP.escapeHtml(floorText)} ·
            <strong>Landmark:</strong> ${CP.escapeHtml(lm.name)}
          </div>
          <div>Method: ${CP.escapeHtml(data.method || "Manual Sign Lookup")} · Confidence: <strong>${confPct}%</strong>${data.detected_text ? ` · Payload: <code class="mono">${CP.escapeHtml(data.detected_text)}</code>` : ""}</div>
          ${autoConfirmed
            ? `<div style="font-weight:700;color:var(--teal-dark);margin-top:4px;">✓ Indoor location confirmed and updated on the map.</div>`
            : `<button type="button" class="btn btn-primary btn-sm mt-2" id="confirm-landmark-btn">
                Update Position to ${CP.escapeHtml(lm.name)} (${CP.escapeHtml(lm.floor_label)})
              </button>`
          }
        </div>
      `;

      if (autoConfirmed) {
        updateDetectedLandmarkBox(lm, confPct, "Camera Landmark Identified");
        await applyConfirmedLandmark(lm, "Camera Landmark Identified");
      } else {
        updateDetectedLandmarkBox(lm, confPct, isCamera ? "Camera Landmark Identified" : "Manually Selected");
        const btn = document.getElementById("confirm-landmark-btn");
        if (btn) {
          btn.addEventListener("click", async () => {
            const source = isCamera ? "Camera Landmark Identified" : "Manually Selected";
            await applyConfirmedLandmark(lm, source);
          });
        }
      }
    } else {
      updateDetectedLandmarkBox(null);
      const quality = data.quality
        ? `<div class="mt-2" style="opacity:0.85;">Frame quality: ${data.quality.width}×${data.quality.height}px · brightness ${data.quality.brightness} · sharpness ${data.quality.sharpness_variance}</div>`
        : "";
      const hints = (data.hints || []).map((h) => `<li>${CP.escapeHtml(h)}</li>`).join("");
      box.innerHTML = `
        <div class="alert alert-warn text-xs" style="flex-direction:column;margin-bottom:0;">
          <strong>${CP.escapeHtml(data.message || "Indoor location not identified.")}</strong>
          ${quality}
          ${hints ? `<ul style="margin:6px 0 0 16px;padding:0;">${hints}</ul>` : ""}
        </div>
      `;
    }
  }

  /* ---------------- Keyboard Shortcuts ---------------- */
  function bindShortcuts() {
    document.addEventListener("keydown", (e) => {
      if (["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) return;
      if (!state.activeRoute) return;
      if (e.key === "r" || e.key === "R") {
        speak(state.activeRoute.steps[state.stepIndex].instruction, { force: true });
      } else if (e.key === "n" || e.key === "N") {
        goToStep(state.stepIndex + 1, true);
      } else if (e.key === "p" || e.key === "P") {
        goToStep(state.stepIndex - 1, true);
      } else if (e.key === "m" || e.key === "M") {
        toggleVoiceEnabled();
      }
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    cacheEls();
    map = CPMap(document.getElementById("indoor-map-svg"), document.getElementById("map-viewport"), {
      onRoomClick: handleRoomClick,
      onZoomChange: (pct) => { els["zoom-label"].textContent = `${pct}%`; },
    });

    setSourceBadge(state.startSource);
    initVoiceEngine();

    if (els["btn-back-to-discovery"]) {
      els["btn-back-to-discovery"].addEventListener("click", () => {
        if (els["indoor-nearby-card"]) els["indoor-nearby-card"].style.display = "block";
        if (els["indoor-floor-map-card"]) els["indoor-floor-map-card"].style.display = "none";
        if (discoveryMap) discoveryMap.invalidateSize();
      });
    }
    if (els["btn-indoor-find-nearby"]) {
      els["btn-indoor-find-nearby"].addEventListener("click", () => discoverNearbyExternalBuildings());
    }
    if (els["indoor-ext-cat"]) {
      els["indoor-ext-cat"].addEventListener("change", () => {
        if (state.lastGpsCoords || (els["indoor-ext-search"] && els["indoor-ext-search"].value.trim())) {
          discoverNearbyExternalBuildings();
        }
      });
    }
    if (els["indoor-ext-search"]) {
      els["indoor-ext-search"].addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          discoverNearbyExternalBuildings();
        }
      });
    }
    if (els["indoor-building-search"]) {
      els["indoor-building-search"].addEventListener("input", (e) => {
        state.buildingSearchQuery = e.target.value;
        renderBuildingPicker();
      });
    }
    if (els["btn-start-opt-qr"]) {
      els["btn-start-opt-qr"].addEventListener("click", focusQrScanner);
    }
    if (els["btn-start-opt-detect"]) {
      els["btn-start-opt-detect"].addEventListener("click", () => checkIndoorPositioningAvailability({ silent: false }));
    }
    if (els["btn-toggle-live-tracking"]) {
      els["btn-toggle-live-tracking"].addEventListener("click", () => {
        if (liveTrackActive) stopContinuousIndoorTracking();
        else startContinuousIndoorTracking();
      });
    }
    window.addEventListener("pagehide", stopContinuousIndoorTracking);
    if (els["indoor-dest-search"]) {
      els["indoor-dest-search"].addEventListener("input", (e) => {
        state.destSearchQuery = e.target.value;
        renderDestinationPicker();
      });
    }
    if (els["ctrl-rescan-qr"]) {
      els["ctrl-rescan-qr"].addEventListener("click", focusQrScanner);
    }

    els["nav-building"].addEventListener("change", () => onBuildingChange());
    els["nav-start"].addEventListener("change", () => {
      if (els["nav-start"].value) {
        setSourceBadge("Manually Selected");
        state.currentNodeId = Number(els["nav-start"].value);
        if (map && map.focusOnNode) map.focusOnNode(state.currentNodeId, 1.25);
      } else {
        setSourceBadge("No Start Selected");
        state.currentNodeId = null;
      }
      renderDestinationPicker();
      syncMapMarkers();
      if (els["nav-start"].value && els["nav-end"].value && els["nav-start"].value !== els["nav-end"].value) {
        calculateRoute();
      }
    });
    els["nav-end"].addEventListener("change", () => {
      saveIndoorSelection();
      renderDestinationPicker();
      updateFlowStrip();
      syncMapMarkers();
      if (els["nav-start"].value && els["nav-end"].value && els["nav-start"].value !== els["nav-end"].value) {
        calculateRoute();
      }
    });
    els["nav-accessible"].addEventListener("change", () => {
      saveIndoorSelection();
      if (els["nav-start"].value && els["nav-end"].value) {
        saveIndoorSelection();
        calculateRoute();
      }
    });

    els["btn-calc-route"].addEventListener("click", calculateRoute);
    els["btn-swap"].addEventListener("click", () => {
      const a = els["nav-start"].value;
      els["nav-start"].value = els["nav-end"].value;
      els["nav-end"].value = a;
      syncMapMarkers();
      if (els["nav-start"].value && els["nav-end"].value) {
        saveIndoorSelection();
        calculateRoute();
      }
    });

    els["zoom-in"].addEventListener("click", () => map.zoomIn());
    els["zoom-out"].addEventListener("click", () => map.zoomOut());
    els["zoom-reset"].addEventListener("click", () => map.resetView());

    els["ctrl-start"].addEventListener("click", startNavigation);
    els["ctrl-prev"].addEventListener("click", () => goToStep(state.stepIndex - 1, true));
    els["ctrl-next"].addEventListener("click", () => goToStep(state.stepIndex + 1, true));
    els["ctrl-pause"].addEventListener("click", togglePause);
    els["ctrl-repeat"].addEventListener("click", () => {
      if (state.activeRoute) {
        const curStep = state.activeRoute.steps[state.stepIndex];
        speak(curStep.simple_instruction || curStep.instruction, { force: true });
      }
    });
    els["ctrl-mute"].addEventListener("click", toggleVoiceEnabled);
    els["nav-voice-mute-top"].addEventListener("click", toggleVoiceEnabled);
    els["btn-voice-toggle"].addEventListener("click", toggleVoiceEnabled);
    els["btn-voice-test"].addEventListener("click", testVoice);
    document.getElementById("btn-voice-stop")?.addEventListener("click", () => {
      cancelSpeech();
      setVoiceBadge(state.voiceMuted ? "Voice Off" : "Ready", state.voiceMuted ? "badge-grey" : "badge-teal", "");
      CP.toast("Speech stopped.");
    });
    document.getElementById("btn-voice-repeat")?.addEventListener("click", async () => {
      if (window.CPVoice && window.CPVoice.getLastInstruction()) {
        const r = await window.CPVoice.repeatLast({
          language: state.selectedLanguage || undefined,
          voiceKey: state.selectedVoiceKey || "",
          rate: state.speechRate,
          volume: state.speechVolume,
        });
        if (!r.started) CP.toast(r.reason || "Could not repeat instruction.", "warn");
      } else if (state.activeRoute && state.activeRoute.steps && state.activeRoute.steps[state.stepIndex]) {
        const curStep = state.activeRoute.steps[state.stepIndex];
        speak(curStep.simple_instruction || curStep.instruction, { force: true, ignoreMute: true });
      } else {
        CP.toast("No previous instruction to repeat yet.", "warn");
      }
    });
    els["voice-lang-select"].addEventListener("change", (e) => {
      cancelSpeech();
      state.selectedLanguage = e.target.value;
      state.selectedVoiceKey = "";
      renderVoiceDropdownForLanguage(false);
      saveVoicePrefs();
    });
    els["voice-select"].addEventListener("change", (e) => {
      cancelSpeech();
      state.selectedVoiceKey = e.target.value;
      const chosen = getExactSelectedVoice();
      if (chosen) {
        updateActiveVoiceInfo(chosen, "ready");
        if (!state.voiceMuted) setVoiceBadge("Ready", "badge-teal", "");
      }
      saveVoicePrefs();
    });
    els["voice-rate"].addEventListener("input", (e) => {
      state.speechRate = Number(e.target.value);
      els["voice-rate-val"].textContent = `${state.speechRate.toFixed(2)}×`;
      saveVoicePrefs();
    });
    els["voice-volume"].addEventListener("input", (e) => {
      state.speechVolume = Number(e.target.value);
      els["voice-volume-val"].textContent = `${Math.round(state.speechVolume * 100)}%`;
      saveVoicePrefs();
    });
    els["ctrl-reroute"].addEventListener("click", openRerouteModal);
    els["ctrl-focus-mode"].addEventListener("click", () => {
      const on = document.body.classList.toggle("focus-mode");
      els["ctrl-focus-mode"].textContent = on ? "Exit Focus Mode" : "Calm Focus Mode";
      els["ctrl-focus-mode"].setAttribute("aria-pressed", String(on));
    });
    els["ctrl-save-route"].addEventListener("click", async () => {
      if (!state.activeRoute) return;
      const startOpt = els["nav-start"].selectedOptions[0];
      const endOpt = els["nav-end"].selectedOptions[0];
      const res = await CP.apiFetch("/api/saved-routes", {
        method: "POST",
        body: {
          building_id: Number(els["nav-building"].value),
          start_node_id: state.activeRoute.node_ids[0],
          end_node_id: state.activeRoute.node_ids[state.activeRoute.node_ids.length - 1],
          start_label: startOpt ? startOpt.textContent : state.activeRoute.nodes[0].label,
          end_label: endOpt ? endOpt.textContent : state.activeRoute.nodes[state.activeRoute.nodes.length - 1].label,
          accessible_only: els["nav-accessible"].checked,
        },
      });
      if (res.ok) {
        CP.toast(res.data.already_saved ? "This route is already in your Saved Routes." : "Route saved to My Saved Routes!");
      } else {
        CP.toast(res.data.error || "Could not save route.", "error");
      }
    });
    els["ctrl-guide-back"].addEventListener("click", async () => {
      if (!state.activeRoute) return;
      // Real reverse Dijkstra route from current/end node back to original start node
      const origStart = state.activeRoute.node_ids[0];
      const currentPos = state.currentNodeId || state.activeRoute.node_ids[state.activeRoute.node_ids.length - 1];
      if (currentPos === origStart) {
        CP.toast("You are already at your starting location.", "info");
        return;
      }
      els["nav-start"].value = String(currentPos);
      els["nav-end"].value = String(origStart);
      state.sessionId = null;
      await calculateRoute();
      CP.toast("Calculated return route back to your starting location.");
      if (state.activeRoute) {
        const firstBack = state.activeRoute.steps[0];
        speak(`Guide me back activated. ${firstBack ? (firstBack.simple_instruction || firstBack.instruction) : ""}`, { force: true });
      }
    });
    // Record navigation step activity for gentle inactivity timer
    const origGoToStep = goToStep;
    els["ctrl-next"].addEventListener("click", () => {
      if (window.CP_ALERTS && window.CP_ALERTS.recordActivity) window.CP_ALERTS.recordActivity();
    });
    els["ctrl-prev"].addEventListener("click", () => {
      if (window.CP_ALERTS && window.CP_ALERTS.recordActivity) window.CP_ALERTS.recordActivity();
    });
    // Ask patient to verify indoor location when unknown during active navigation
    const origStartNav = startNavigation;
    void origGoToStep;
    void origStartNav;
    els["block-modal-cancel"].addEventListener("click", () => els["block-modal"].classList.remove("open"));
    els["block-modal-confirm"].addEventListener("click", performReroute);
    els["ctrl-arrive"].addEventListener("click", confirmArrival);
    els["ctrl-stop"].addEventListener("click", stopNavigation);

    els["btn-cam-start"].addEventListener("click", () => startCamera(null));
    els["btn-cam-scan"].addEventListener("click", toggleContinuousScan);
    els["btn-cam-switch"].addEventListener("click", switchCamera);
    els["btn-cam-stop"].addEventListener("click", stopCamera);
    els["btn-cam-capture"].addEventListener("click", captureAndIdentify);
    if (els["btn-cam-describe"]) els["btn-cam-describe"].addEventListener("click", describeSurroundings);
    els["landmark-upload"].addEventListener("change", (e) => {
      if (e.target.files && e.target.files[0]) uploadLandmarkImage(e.target.files[0]);
    });
    els["btn-manual-sign"].addEventListener("click", matchManualSign);

    window.CP_VOICE_SPEAK = speak;
    window.CP_VOICE_CANCEL = cancelSpeech;
    if (els["btn-launch-demo-indoor"]) els["btn-launch-demo-indoor"].addEventListener("click", () => launchDemoIndoorNavigation());
    if (els["btn-empty-try-demo"]) els["btn-empty-try-demo"].addEventListener("click", () => launchDemoIndoorNavigation());
    if (els["btn-demo-multifloor"]) els["btn-demo-multifloor"].addEventListener("click", demoRunMultiFloorViaLift);
    if (els["btn-demo-wrong-turn"]) els["btn-demo-wrong-turn"].addEventListener("click", demoSimulateWrongTurn);
    if (els["btn-exit-demo-indoor"]) els["btn-exit-demo-indoor"].addEventListener("click", exitDemoIndoorNavigation);

    if (els["btn-need-help-top"]) els["btn-need-help-top"].addEventListener("click", openHelpModal);
    if (els["ctrl-need-help"]) els["ctrl-need-help"].addEventListener("click", openHelpModal);
    if (els["btn-help-close"]) els["btn-help-close"].addEventListener("click", () => els["help-sos-modal"].classList.remove("open"));
    if (els["btn-help-scan-qr"]) {
      els["btn-help-scan-qr"].addEventListener("click", () => {
        els["help-sos-modal"].classList.remove("open");
        focusQrScanner();
      });
    }
    if (els["btn-help-send-alert"]) els["btn-help-send-alert"].addEventListener("click", sendHelpAlert);
    if (els["btn-help-repeat-step"]) {
      els["btn-help-repeat-step"].addEventListener("click", () => {
        els["help-sos-modal"].classList.remove("open");
        if (state.activeRoute) {
          const curStep = state.activeRoute.steps[state.stepIndex];
          speak(curStep.simple_instruction || curStep.instruction, { force: true });
        }
      });
    }
    if (els["btn-help-guide-back"]) {
      els["btn-help-guide-back"].addEventListener("click", () => {
        els["help-sos-modal"].classList.remove("open");
        if (els["ctrl-guide-back"]) els["ctrl-guide-back"].click();
      });
    }
    if (els["btn-voice-dest-search"]) {
      els["btn-voice-dest-search"].addEventListener("click", startVoiceDestinationSearch);
    }

    // Re-sync Indoor view smoothly when user switches from ?mode=outdoor to Indoor tab
    window.CP_ON_MODE_CHANGE = (mode) => {
      if (mode === "indoor") {
        const saved = loadIndoorSelection();
        if (!state.demoModeActive && !els["nav-building"].value && saved && saved.demo_mode) {
          launchDemoIndoorNavigation({
            buildingId: saved.building_id,
            endNodeId: saved.end_node_id,
            accessible: saved.accessible,
            silent: true,
          });
        }
      } else {
        stopContinuousIndoorTracking();
      }
    };

    bindShortcuts();
    loadBuildings();
    loadFavouriteDestinations();
    loadPositioningCapabilities();
  });
})();
