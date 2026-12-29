/* CognitivePath — Centralized Reliable Voice & Text-to-Speech Service
 * Shared across Dashboard, Indoor/Outdoor Navigation, Ask/Go, Alerts, and Family Support.
 * - Handles async voice loading (voiceschanged + brief retry polling) without clobbering listeners.
 * - Prevents overlapping speech & Chromium utterance garbage collection.
 * - Never claims playback succeeded until browser fires utterance.onstart.
 * - Supports same-language fallback (e.g. alternate Telugu voice) when an online voice fails,
 *   and honestly warns when no voice exists for the requested language.
 */
window.CPVoice = (function () {
  const PREFS_KEY = "cp_voice_prefs_v2";
  const DEFAULT_PREFS = {
    language: "en",
    voiceKey: "",
    rate: 0.95,
    volume: 1.0,
    muted: false,
  };

  const SAMPLE_TEXT = {
    en: "CognitivePath voice guidance is ready. Everything sounds calm and clear.",
    te: "కాగ్నిటివ్‌పాత్ వాయిస్ గైడెన్స్ సిద్ధంగా ఉంది. స్పష్టంగా మరియు ప్రశాంతంగా ఉంది.",
    ta: "காக்னிட்டிவ்பாத் குரல் வழிகாட்டுதல் தயாராக உள்ளது. அமைதியாகவும் தெளிவாகவும் கேட்கிறது.",
    hi: "कॉग्निटिवपाथ वॉयस गाइडेंस तैयार है। आवाज़ शांत और स्पष्ट है।",
  };

  const LANG_LABELS = {
    en: "English",
    te: "Telugu (తెలుగు)",
    ta: "Tamil (தமிழ்)",
    hi: "Hindi (हिन्दी)",
  };

  const ANNOUNCEMENTS = {
    en: {
      start_location: "You are currently near {place}. Your destination is {dest}.",
      journey_start: "Starting navigation from {origin} to {dest}. Total distance is {distance}. Estimated travel time is {duration}. {first}",
      milestone: "Approximately {distance} remaining to {dest}.",
      arrived: "You have reached your destination, {dest}.",
      rerouted: "Route updated to {dest}. Distance is {distance}, estimated time {duration}.",
      off_route: "You moved off the path. Recalculating route to {dest}.",
      gps_lost: "Location signal is weak or unavailable. Please wait or move outdoors.",
      nearby: "Found {count} nearby {category}. Nearest is {name}, about {distance} away.",
      next_step: "Next: {instruction}. About {distance} remaining.",
      no_active_journey: "No active route right now. Enter or speak a destination to start.",
    },
    te: {
      start_location: "మీరు ప్రస్తుతం {place} దగ్గర ఉన్నారు. మీ గమ్యం {dest}.",
      journey_start: "{origin} నుండి {dest} వరకు నావిగేషన్ ప్రారంభమైంది. మొత్తం దూరం {distance}. అంచనా సమయం {duration}. {first}",
      milestone: "{dest} చేరుకోవడానికి సుమారు {distance} మిగిలి ఉంది.",
      arrived: "మీరు మీ గమ్యం {dest} చేరుకున్నారు.",
      rerouted: "{dest} కోసం కొత్త మార్గం: దూరం {distance}, అంచనా సమయం {duration}.",
      off_route: "మీరు మార్గం నుండి కొంచెం పక్కకు వెళ్లారు. {dest} కోసం కొత్త మార్గం చూస్తున్నాం.",
      gps_lost: "లొకేషన్ సిగ్నల్ బలహీనంగా ఉంది. దయచేసి వేచి ఉండండి లేదా బయటకు వెళ్ళండి.",
      nearby: "సమీపంలో {count} {category} ఉన్నాయి. దగ్గరగా ఉన్నది {name}, సుమారు {distance} దూరంలో.",
      next_step: "తదుపరి సూచన: {instruction}. సుమారు {distance} మిగిలి ఉంది.",
      no_active_journey: "ప్రస్తుతం సక్రియ మార్గం లేదు. ప్రారంభించడానికి గమ్యాన్ని చెప్పండి లేదా టైప్ చేయండి.",
    },
    hi: {
      start_location: "आप अभी {place} के पास हैं। आपका गंतव्य {dest} है।",
      journey_start: "{origin} से {dest} के लिए नेविगेशन शुरू। कुल दूरी {distance} है। अनुमानित समय {duration} है। {first}",
      milestone: "{dest} पहुँचने में लगभग {distance} शेष है।",
      arrived: "आप अपने गंतव्य {dest} पहुँच गए हैं।",
      rerouted: "{dest} का नया रास्ता: दूरी {distance}, अनुमानित समय {duration}।",
      off_route: "आप रास्ते से थोड़ा हट गए हैं। {dest} के लिए नया रास्ता खोजा जा रहा है।",
      gps_lost: "लोकेशन सिग्नल कमज़ोर है। कृपया प्रतीक्षा करें या बाहर जाएं।",
      nearby: "पास में {count} {category} मिले। सबसे नज़दीकी {name} लगभग {distance} दूर है।",
      next_step: "अगला निर्देश: {instruction}। लगभग {distance} शेष है।",
      no_active_journey: "अभी कोई सक्रिय रास्ता नहीं है। शुरू करने के लिए गंतव्य लिखें या बोलें।",
    },
    ta: {
      start_location: "நீங்கள் தற்போது {place} அருகில் உள்ளீர்கள். உங்கள் இலக்கு {dest}.",
      journey_start: "{origin} இலிருந்து {dest} க்கு வழிகாட்டுதல் தொடங்கியது. மொத்த தூரம் {distance}. மதிப்பிடப்பட்ட நேரம் {duration}. {first}",
      milestone: "{dest} அடைய இன்னும் சுமார் {distance} உள்ளது.",
      arrived: "நீங்கள் உங்கள் இலக்கான {dest} அடைந்துவிட்டீர்கள்.",
      rerouted: "{dest} க்கான புதிய பாதை: தூரம் {distance}, மதிப்பிடப்பட்ட நேரம் {duration}.",
      off_route: "நீங்கள் பாதையிலிருந்து விலகிவிட்டீர்கள். {dest} க்கு புதிய பாதை கணக்கிடப்படுகிறது.",
      gps_lost: "இருப்பிட சமிக்ஞை பலவீனமாக உள்ளது. தயவுசெய்து காத்திருக்கவும் அல்லது வெளியே செல்லவும்.",
      nearby: "அருகில் {count} {category} உள்ளன. மிக அருகில் உள்ளது {name}, சுமார் {distance} தூரத்தில்.",
      next_step: "அடுத்த வழிகாட்டுதல்: {instruction}. சுமார் {distance} உள்ளது.",
      no_active_journey: "தற்போது செயலில் பாதை இல்லை. தொடங்க இலக்கை தட்டச்சு செய்யவும் அல்லது பேசவும்.",
    },
  };

  function formatAnnouncement(key, params = {}, langCode = null) {
    const lang = baseLang(langCode || getPrefs().language || "en");
    const pack = ANNOUNCEMENTS[lang] || ANNOUNCEMENTS.en;
    const tpl = pack[key] || ANNOUNCEMENTS.en[key] || "";
    return tpl.replace(/\{(\w+)\}/g, (_, k) => (params[k] !== undefined && params[k] !== null ? String(params[k]) : "")).replace(/\s+/g, " ").trim();
  }

  let speechSeq = 0;
  let speakTimer = null;
  let startWatchdog = null;
  let activeUtterance = null; // keep strong ref to prevent Chromium GC cutoff
  let lastInstruction = null; // { text, language, voiceKey, ts }
  let lastVerified = null;    // { voiceKey, name, lang, ok, ts }
  let speaking = false;
  let voicesListenerAttached = false;
  const readyCallbacks = new Set();

  function isSupported() {
    return typeof window !== "undefined" &&
      "speechSynthesis" in window &&
      "SpeechSynthesisUtterance" in window;
  }

  function baseLang(tag) {
    return String(tag || "").toLowerCase().replace("_", "-").split("-")[0] || "en";
  }

  function makeVoiceKey(v) {
    if (!v) return "";
    return `${v.voiceURI || ""}||${v.name || ""}||${v.lang || ""}`;
  }

  function getLanguageLabel(code) {
    const c = baseLang(code);
    if (LANG_LABELS[c]) return LANG_LABELS[c];
    try {
      if (typeof Intl !== "undefined" && Intl.DisplayNames) {
        return new Intl.DisplayNames(["en"], { type: "language" }).of(c) || c.toUpperCase();
      }
    } catch (_) {}
    return c.toUpperCase();
  }

  function getPrefs() {
    try {
      const raw = JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
      return {
        language: baseLang(raw.language || DEFAULT_PREFS.language),
        voiceKey: typeof raw.voiceKey === "string" ? raw.voiceKey : "",
        rate: Number.isFinite(Number(raw.rate)) ? Math.max(0.6, Math.min(1.5, Number(raw.rate))) : DEFAULT_PREFS.rate,
        volume: Number.isFinite(Number(raw.volume)) ? Math.max(0, Math.min(1, Number(raw.volume))) : DEFAULT_PREFS.volume,
        muted: Boolean(raw.muted),
      };
    } catch (_) {
      return { ...DEFAULT_PREFS };
    }
  }

  function savePrefs(partial = {}) {
    const next = { ...getPrefs(), ...partial };
    next.language = baseLang(next.language || "en");
    next.rate = Math.max(0.6, Math.min(1.5, Number(next.rate) || 0.95));
    next.volume = Math.max(0, Math.min(1, Number.isFinite(Number(next.volume)) ? Number(next.volume) : 1.0));
    next.muted = Boolean(next.muted);
    next.voiceKey = typeof next.voiceKey === "string" ? next.voiceKey : "";
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify(next));
    } catch (_) {}
    try {
      window.dispatchEvent(new CustomEvent("cp:voice-prefs", { detail: next }));
    } catch (_) {}
    return next;
  }

  function getVoices() {
    if (!isSupported()) return [];
    try {
      return window.speechSynthesis.getVoices() || [];
    } catch (_) {
      return [];
    }
  }

  function attachVoicesListener() {
    if (!isSupported() || voicesListenerAttached) return;
    voicesListenerAttached = true;
    const notify = () => {
      const list = getVoices();
      readyCallbacks.forEach((cb) => {
        try { cb(list); } catch (_) {}
      });
    };
    try {
      if (typeof window.speechSynthesis.addEventListener === "function") {
        window.speechSynthesis.addEventListener("voiceschanged", notify);
      } else {
        const prev = window.speechSynthesis.onvoiceschanged;
        window.speechSynthesis.onvoiceschanged = () => {
          if (typeof prev === "function") prev();
          notify();
        };
      }
    } catch (_) {}
  }

  function onVoicesReady(cb) {
    if (typeof cb !== "function") return () => {};
    attachVoicesListener();
    readyCallbacks.add(cb);
    const now = getVoices();
    if (now.length) {
      try { cb(now); } catch (_) {}
    }
    return () => readyCallbacks.delete(cb);
  }

  function matchesLanguage(v, targetLang) {
    if (!v) return false;
    const t = baseLang(targetLang);
    const vLang = String(v.lang || "").toLowerCase().replace(/_/g, "-");
    const vName = String(v.name || "").toLowerCase();
    if (vLang && baseLang(vLang) === t) return true;
    // Handle browsers where lang tag is blank/und or regional while name identifies language
    if (t === "te") return /telugu|తెలుగు|\bshruti\b|\bmohan\b/.test(vName);
    if (t === "ta") return /tamil|தமிழ்|\bpallavi\b|\bvalluvar\b/.test(vName);
    if (t === "hi") return /hindi|हिन्दी|\bswara\b|\bmadhur\b/.test(vName);
    return false;
  }

  function waitForVoices(timeoutMs = 4500, desiredLang = null) {
    if (!isSupported()) return Promise.resolve([]);
    attachVoicesListener();
    const target = desiredLang ? baseLang(desiredLang) : null;
    const hasMatch = (list) => {
      if (!list || !list.length) return false;
      if (!target) return true;
      return list.some((v) => matchesLanguage(v, target));
    };

    const current = getVoices();
    if (hasMatch(current)) return Promise.resolve(current);

    return new Promise((resolve) => {
      let done = false;
      const finish = (list) => {
        if (done) return;
        done = true;
        clearTimeout(tTimer);
        clearInterval(pTimer);
        unsub();
        resolve(list || getVoices());
      };
      const unsub = onVoicesReady((list) => {
        // Keep waiting if only local English voices loaded and desired Telugu voice hasn't arrived yet!
        if (hasMatch(list)) finish(list);
      });
      const pTimer = setInterval(() => {
        const list = getVoices();
        if (hasMatch(list)) finish(list);
      }, 200);
      const tTimer = setTimeout(() => finish(getVoices()), timeoutMs);
    });
  }

  function getDiagnostics(selectedLang = null) {
    const supported = isSupported();
    if (!supported) {
      return {
        supported: false,
        totalVoices: 0,
        languages: [],
        matchingVoices: [],
        teluguVoices: [],
        hasTelugu: false,
        guidance: "Your browser does not support window.speechSynthesis. Use Microsoft Edge, Google Chrome, or Firefox on desktop/Android.",
      };
    }
    const prefs = getPrefs();
    const target = baseLang(selectedLang || prefs.language || "en");
    const all = getVoices();
    const langSet = new Set();
    all.forEach((v) => { if (v.lang) langSet.add(v.lang); });
    const teluguVoices = all.filter((v) => matchesLanguage(v, "te")).map((v) => ({
      name: v.name, lang: v.lang, localService: Boolean(v.localService), isDefault: Boolean(v.default),
    }));
    const matchingVoices = all.filter((v) => matchesLanguage(v, target)).map((v) => ({
      name: v.name, lang: v.lang, localService: Boolean(v.localService), isDefault: Boolean(v.default),
    }));
    const guidance = teluguVoices.length
      ? `${teluguVoices.length} Telugu voice(s) detected by this browser.`
      : (
          "No Telugu (te / te-IN) voice is exposed by this browser. " +
          "On Windows: open Settings → Time & language → Speech (or Language & region) → add Telugu with Text-to-Speech, OR open CognitivePath in Microsoft Edge (which includes built-in online Natural Telugu voices when online). " +
          "Chrome on desktop does not always expose Windows online Telugu voices."
        );
    return {
      supported: true,
      totalVoices: all.length,
      languages: Array.from(langSet).sort(),
      targetLang: target,
      matchingVoices,
      teluguVoices,
      hasTelugu: teluguVoices.length > 0,
      guidance,
    };
  }

  function rankVoice(v, preferredLangFull = "") {
    let score = 0;
    const vLang = String(v.lang || "").toLowerCase().replace("_", "-");
    if (preferredLangFull && vLang === preferredLangFull) score += 20;
    if (vLang.endsWith("-in")) score += 6;
    if (v.default) score += 3;
    if (v.localService) score += 2; // local voices don't hang offline
    return score;
  }

  function resolveVoice(langCode = null, voiceKey = null, excludeKeys = null) {
    if (!isSupported()) {
      return {
        supported: false,
        available: false,
        voice: null,
        matches: [],
        usedFallback: false,
        fallbackReason: "",
        message: "Web Speech API is not supported in this browser.",
      };
    }
    const prefs = getPrefs();
    const rawLang = String(langCode || prefs.language || "en").toLowerCase().replace("_", "-");
    const lang = baseLang(rawLang);
    const desiredKey = voiceKey !== null ? String(voiceKey || "") : prefs.voiceKey;
    const excluded = excludeKeys instanceof Set ? excludeKeys : new Set();

    const all = getVoices();
    const matches = all.filter((v) => matchesLanguage(v, lang));
    if (!matches.length) {
      const teHint = lang === "te"
        ? " On Windows, install the Telugu Text-to-Speech pack in Settings → Time & language → Language & region, or use Microsoft Edge (online Natural te-IN voices). Chrome desktop often does not expose Telugu voices."
        : "";
      return {
        supported: true,
        available: false,
        voice: null,
        matches: [],
        usedFallback: false,
        staleKey: Boolean(desiredKey),
        fallbackReason: "",
        message: all.length
          ? `No voice installed for ${getLanguageLabel(lang)} (${all.length} other browser voice(s) detected).${teHint}`
          : `Browser returned 0 voices so far. Click Refresh Voices and wait a moment.${teHint}`,
      };
    }

    const eligible = matches.filter((v) => !excluded.has(makeVoiceKey(v)));
    const exact = desiredKey ? eligible.find((v) => makeVoiceKey(v) === desiredKey) : null;
    if (exact) {
      return {
        supported: true,
        available: true,
        voice: exact,
        matches,
        usedFallback: false,
        fallbackReason: "",
        message: "",
      };
    }

    const sorted = (eligible.length ? eligible : matches).slice().sort(
      (a, b) => rankVoice(b, rawLang.includes("-") ? rawLang : "") - rankVoice(a, rawLang.includes("-") ? rawLang : "")
    );
    const chosen = sorted[0];
    const usedFallback = Boolean(desiredKey) && makeVoiceKey(chosen) !== desiredKey;
    const fallbackReason = usedFallback
      ? `Selected voice is unavailable; using ${chosen.name} (${chosen.lang}).`
      : "";
    return {
      supported: true,
      available: true,
      voice: chosen,
      matches,
      usedFallback,
      fallbackReason,
      message: fallbackReason,
    };
  }

  function clearTimers() {
    if (speakTimer) { clearTimeout(speakTimer); speakTimer = null; }
    if (startWatchdog) { clearTimeout(startWatchdog); startWatchdog = null; }
  }

  function stop() {
    speechSeq += 1;
    clearTimers();
    activeUtterance = null;
    speaking = false;
    if (isSupported()) {
      try { window.speechSynthesis.cancel(); } catch (_) {}
    }
    try {
      window.dispatchEvent(new CustomEvent("cp:voice-state", { detail: { state: "stopped" } }));
    } catch (_) {}
  }

  function speakInternal(text, opts, attemptExclude, resolvePromise) {
    const prefs = getPrefs();
    const cleanText = String(text || "").trim();
    if (!cleanText) {
      if (opts.onError) opts.onError({ error: "empty", reason: "No instruction text to speak." });
      resolvePromise({ started: false, ok: false, error: "empty", reason: "No instruction text to speak." });
      return;
    }
    if (prefs.muted && !opts.ignoreMute) {
      resolvePromise({ started: false, ok: false, error: "muted", reason: "Voice guidance is muted." });
      return;
    }
    if (!isSupported()) {
      const msg = "Web Speech API is not supported in this browser.";
      if (opts.onError) opts.onError({ error: "unsupported", reason: msg });
      resolvePromise({ started: false, ok: false, error: "unsupported", reason: msg });
      return;
    }

    const lang = opts.language || prefs.language || "en";
    const key = opts.voiceKey !== undefined ? opts.voiceKey : prefs.voiceKey;
    const st = resolveVoice(lang, key, attemptExclude);
    if (!st.available || !st.voice) {
      if (opts.onError) opts.onError({ error: "no_voice", reason: st.message });
      resolvePromise({ started: false, ok: false, error: "no_voice", reason: st.message });
      return;
    }

    const rate = Math.max(0.6, Math.min(1.5, Number(opts.rate ?? prefs.rate ?? 0.95)));
    const volume = Math.max(0, Math.min(1, Number.isFinite(Number(opts.volume)) ? Number(opts.volume) : prefs.volume));
    const chosenVoice = st.voice;
    const chosenKey = makeVoiceKey(chosenVoice);
    const mySeq = ++speechSeq;

    lastInstruction = {
      text: cleanText,
      language: lang,
      voiceKey: key,
      ts: Date.now(),
    };

    clearTimers();
    try { window.speechSynthesis.cancel(); } catch (_) {}

    // Small settle delay prevents Chromium/Edge online voices from dropping queued speech after cancel()
    speakTimer = setTimeout(() => {
      if (mySeq !== speechSeq) return;
      try {
        if (window.speechSynthesis.paused) {
          window.speechSynthesis.resume();
        }
        const utter = new SpeechSynthesisUtterance(cleanText);
        utter.voice = chosenVoice;
        utter.lang = chosenVoice.lang || lang;
        utter.rate = rate;
        utter.volume = volume;
        utter.pitch = 1.0;
        activeUtterance = utter;

        let started = false;
        let settled = false;

        const maybeRetryFallback = (errCode, errReason) => {
          if (settled || mySeq !== speechSeq) return;
          const nextExclude = new Set(attemptExclude || []);
          nextExclude.add(chosenKey);
          const remaining = st.matches.filter((v) => !nextExclude.has(makeVoiceKey(v)));
          if (remaining.length && (errCode === "synthesis-failed" || errCode === "network" || errCode === "timeout" || errCode === "voice-unavailable")) {
            settled = true;
            clearTimers();
            speakInternal(cleanText, opts, nextExclude, resolvePromise);
            return;
          }
          settled = true;
          clearTimers();
          speaking = false;
          activeUtterance = null;
          lastVerified = { voiceKey: chosenKey, name: chosenVoice.name, lang: chosenVoice.lang, ok: false, error: errCode, ts: Date.now() };
          try { window.dispatchEvent(new CustomEvent("cp:voice-state", { detail: { state: "error", error: errCode, reason: errReason, voice: chosenVoice.name } })); } catch (_) {}
          if (opts.onError) opts.onError({ error: errCode, reason: errReason, voice: chosenVoice.name, lang: chosenVoice.lang });
          resolvePromise({ started: false, ok: false, error: errCode, reason: errReason, voice: chosenVoice.name, lang: chosenVoice.lang });
        };

        // Guard against online Microsoft Natural voices silently hanging with no onstart/onerror
        const watchdogMs = chosenVoice.localService ? 3000 : 4800;
        startWatchdog = setTimeout(() => {
          if (!started && mySeq === speechSeq) {
            try { window.speechSynthesis.cancel(); } catch (_) {}
            maybeRetryFallback(
              "timeout",
              `Voice "${chosenVoice.name}" (${chosenVoice.lang}) did not start playback. It may be offline or blocked by the browser.`
            );
          }
        }, watchdogMs);

        utter.onstart = () => {
          if (mySeq !== speechSeq || settled) return;
          started = true;
          settled = true;
          clearTimeout(startWatchdog);
          startWatchdog = null;
          speaking = true;
          lastVerified = { voiceKey: chosenKey, name: chosenVoice.name, lang: chosenVoice.lang, ok: true, ts: Date.now() };
          const info = {
            started: true,
            ok: true,
            voice: chosenVoice.name,
            lang: chosenVoice.lang,
            voiceKey: chosenKey,
            usedFallback: st.usedFallback || (attemptExclude && attemptExclude.size > 0),
            fallbackReason: st.fallbackReason || ((attemptExclude && attemptExclude.size > 0) ? `Fell back to ${chosenVoice.name} (${chosenVoice.lang}).` : ""),
            rate,
            volume,
          };
          try { window.dispatchEvent(new CustomEvent("cp:voice-state", { detail: { state: "speaking", ...info } })); } catch (_) {}
          if (opts.onStart) opts.onStart(info);
          resolvePromise(info);
        };

        utter.onend = () => {
          if (mySeq !== speechSeq) return;
          clearTimers();
          speaking = false;
          activeUtterance = null;
          try { window.dispatchEvent(new CustomEvent("cp:voice-state", { detail: { state: "idle", voice: chosenVoice.name, lang: chosenVoice.lang } })); } catch (_) {}
          if (opts.onEnd) opts.onEnd({ voice: chosenVoice.name, lang: chosenVoice.lang });
        };

        utter.onerror = (ev) => {
          if (mySeq !== speechSeq) return;
          const code = (ev && ev.error) || "synthesis-failed";
          if (code === "canceled" || code === "interrupted") {
            speaking = false;
            return;
          }
          const reason = code === "not-allowed"
            ? "Browser blocked automatic speech playback. Click Test Voice or interact with the page first."
            : code === "network"
              ? `Online voice "${chosenVoice.name}" could not reach the speech service.`
              : `Voice "${chosenVoice.name}" (${chosenVoice.lang}) failed: ${code}.`;
          maybeRetryFallback(code, reason);
        };

        window.speechSynthesis.speak(utter);
      } catch (err) {
        const msg = err && err.message ? err.message : "Speech synthesis failed.";
        maybeRetryFallbackSafe(msg);
      }

      function maybeRetryFallbackSafe(msg) {
        clearTimers();
        speaking = false;
        activeUtterance = null;
        if (opts.onError) opts.onError({ error: "exception", reason: msg });
        resolvePromise({ started: false, ok: false, error: "exception", reason: msg });
      }
    }, 80);
  }

  function speak(text, opts = {}) {
    return new Promise((resolve) => {
      if (!isSupported()) {
        const msg = "Web Speech API is not supported in this browser.";
        if (opts.onError) opts.onError({ error: "unsupported", reason: msg });
        resolve({ started: false, ok: false, error: "unsupported", reason: msg });
        return;
      }
      const targetLang = opts.language || getPrefs().language || "en";
      const hasTargetNow = getVoices().some((v) => matchesLanguage(v, targetLang));
      if (hasTargetNow) {
        speakInternal(text, opts, new Set(), resolve);
      } else {
        waitForVoices(opts.waitMs || 4500, targetLang).then(() => {
          speakInternal(text, opts, new Set(), resolve);
        });
      }
    });
  }

  async function testVoice(opts = {}) {
    const prefs = getPrefs();
    const lang = baseLang(opts.language || prefs.language || "en");
    await waitForVoices(4500, lang);
    const sample = SAMPLE_TEXT[lang] || `CognitivePath voice test in ${getLanguageLabel(lang)}.`;
    return speak(sample, {
      ...opts,
      language: opts.language || prefs.language,
      ignoreMute: true,
      waitMs: 1000,
    });
  }

  function repeatLast(opts = {}) {
    if (!lastInstruction || !lastInstruction.text) {
      return Promise.resolve({ started: false, ok: false, error: "none", reason: "No previous instruction to repeat yet." });
    }
    return speak(lastInstruction.text, {
      ...opts,
      language: opts.language || lastInstruction.language,
      ignoreMute: true,
    });
  }

  function toggleMute() {
    const cur = getPrefs();
    const next = savePrefs({ muted: !cur.muted });
    if (next.muted) stop();
    return next.muted;
  }

  function setMuted(muted) {
    const next = savePrefs({ muted: Boolean(muted) });
    if (next.muted) stop();
    return next.muted;
  }

  attachVoicesListener();

  return {
    SAMPLE_TEXT,
    LANG_LABELS,
    isSupported,
    baseLang,
    makeVoiceKey,
    getLanguageLabel,
    formatAnnouncement,
    getPrefs,
    savePrefs,
    getVoices,
    waitForVoices,
    matchesLanguage,
    getDiagnostics,
    onVoicesReady,
    resolveVoice,
    speak,
    testVoice,
    stop,
    repeatLast,
    toggleMute,
    setMuted,
    isSpeaking: () => speaking,
    getLastInstruction: () => lastInstruction,
    getLastVerified: () => lastVerified,
  };
})();
