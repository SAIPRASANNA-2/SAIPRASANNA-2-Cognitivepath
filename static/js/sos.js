/* CognitivePath — Global Accessible Emergency SOS Button & Confirmation Dialog
 * - Visible across Dashboard, Navigation, Family Support, and all authenticated pages.
 * - NEVER triggers alerts merely by opening the confirmation modal.
 * - Generates a fresh idempotency_key per confirmation dialog to prevent duplicate sends.
 * - Honestly displays provider confirmation status ('Alert Sent' only when confirmed).
 */
(function () {
  if (!document.body) return;

  let fab = null;
  let modal = null;
  let activeIdemKey = "";
  let cachedStatus = null;

  function makeIdemKey() {
    if (window.crypto && typeof window.crypto.randomUUID === "function") {
      return `sos-${window.crypto.randomUUID()}`;
    }
    return `sos-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  }

  function ensureModal() {
    if (modal) return modal;
    modal = document.createElement("div");
    modal.id = "cp-sos-modal";
    modal.className = "modal-backdrop";
    modal.setAttribute("role", "alertdialog");
    modal.setAttribute("aria-modal", "true");
    modal.setAttribute("aria-labelledby", "cp-sos-title");
    modal.innerHTML = `
      <div class="modal" style="max-width:500px;border:2px solid #FF4D6D;">
        <div class="flex items-center justify-between gap-2 mb-2">
          <div>
            <div class="page-eyebrow" style="color:#FF6B8A;margin-bottom:2px;">Emergency Assistance</div>
            <h2 id="cp-sos-title" class="card-title" style="margin:0;">Confirm Emergency SOS</h2>
          </div>
          <span id="cp-sos-badge" class="badge badge-danger">Not Sent Yet</span>
        </div>

        <div id="cp-sos-confirm-view">
          <p class="text-sm text-muted mb-3">
            Opening this screen does <strong>not</strong> send an alert. Tap <strong>Send Emergency SOS</strong> below to notify your registered caregivers via configured SMS, Email, and Push channels.
          </p>
          <label class="checkbox-row mb-3">
            <input type="checkbox" id="cp-sos-share-loc" checked />
            <span class="text-sm">Include my latest available location with caregivers (consent required)</span>
          </label>
          <div id="cp-sos-providers" class="text-xs text-muted mb-3" style="padding:10px;border-radius:10px;border:1px solid var(--border);background:var(--bg-surface);">Checking notification channels…</div>
          <div id="cp-sos-call-wrap" class="mb-3" style="display:none;"></div>
          <div class="flex justify-between gap-2">
            <button id="cp-sos-cancel" class="btn btn-outline" type="button">Cancel</button>
            <button id="cp-sos-confirm-btn" class="btn btn-danger" type="button">Send Emergency SOS</button>
          </div>
        </div>

        <div id="cp-sos-result-view" style="display:none;">
          <div id="cp-sos-result-body" class="text-sm mb-3"></div>
          <div class="flex flex-wrap justify-between gap-2">
            <a href="/caregiver" class="btn btn-outline btn-sm">Open Family Support</a>
            <button id="cp-sos-close-result" class="btn btn-primary btn-sm" type="button">Close</button>
          </div>
        </div>
      </div>`;
    document.body.appendChild(modal);

    modal.querySelector("#cp-sos-cancel").addEventListener("click", () => modal.classList.remove("open"));
    modal.querySelector("#cp-sos-close-result").addEventListener("click", () => modal.classList.remove("open"));
    modal.querySelector("#cp-sos-confirm-btn").addEventListener("click", confirmAndSendSos);
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && modal.classList.contains("open")) modal.classList.remove("open");
    });
    return modal;
  }

  async function openSosModal() {
    const m = ensureModal();
    activeIdemKey = makeIdemKey();
    m.querySelector("#cp-sos-confirm-view").style.display = "block";
    m.querySelector("#cp-sos-result-view").style.display = "none";
    const badge = m.querySelector("#cp-sos-badge");
    badge.className = "badge badge-amber";
    badge.textContent = "Awaiting Confirmation";
    const sendBtn = m.querySelector("#cp-sos-confirm-btn");
    sendBtn.disabled = false;
    sendBtn.textContent = "Send Emergency SOS";
    m.classList.add("open");
    sendBtn.focus();

    const provBox = m.querySelector("#cp-sos-providers");
    const callWrap = m.querySelector("#cp-sos-call-wrap");
    const res = await CP.apiFetch("/api/alerts/sos/status");
    if (res.ok) {
      cachedStatus = res.data;
      const p = res.data.providers || {};
      const chip = (label, ok) => `<span class="badge ${ok ? "badge-teal" : "badge-grey"}" style="margin-right:6px;margin-bottom:4px;">${label}: ${ok ? "Ready" : "Not configured"}</span>`;
      provBox.innerHTML =
        `<div class="mb-1" style="font-weight:600;color:var(--text-primary);">Notification Channels:</div>` +
        chip("SMS (Twilio)", p.sms && p.sms.configured) +
        chip("Email (Resend)", p.email && p.email.configured) +
        chip("Push (VAPID)", p.push && p.push.configured);
      const ec = res.data.emergency_contact || {};
      if (ec.phone) {
        const cleanTel = String(ec.phone).replace(/[^0-9+]/g, "");
        callWrap.style.display = "block";
        callWrap.innerHTML = `<a class="btn btn-outline btn-sm" style="width:100%;" href="tel:${CP.escapeHtml(cleanTel)}">📞 Call ${CP.escapeHtml(ec.name || "Emergency Contact")} (${CP.escapeHtml(ec.phone)})</a>`;
      } else {
        callWrap.style.display = "none";
      }
    } else {
      provBox.textContent = "Unable to check notification provider status right now.";
    }
  }

  async function captureLocationForSos(consent) {
    if (!consent) return { share_location: false, location_status: "unavailable" };
    const journey = window.CP_ACTIVE_JOURNEY || null;
    const base = {
      share_location: true,
      location_status: "unavailable",
      nav_mode: journey && journey.active ? journey.mode : "not_navigating",
      destination_label: journey && journey.destLabel ? journey.destLabel : "",
    };
    if (!navigator.geolocation) return base;
    return new Promise((resolve) => {
      navigator.geolocation.getCurrentPosition(
        (pos) => {
          resolve({
            ...base,
            location_status: "outdoor_gps",
            latitude: Number(pos.coords.latitude.toFixed(6)),
            longitude: Number(pos.coords.longitude.toFixed(6)),
            accuracy_m: Math.round(pos.coords.accuracy || 0),
            location_label: journey && journey.startLabel ? journey.startLabel : `${pos.coords.latitude.toFixed(5)}, ${pos.coords.longitude.toFixed(5)}`,
            location_timestamp: new Date().toISOString().slice(0, 19).replace("T", " "),
          });
        },
        () => resolve(base),
        { enableHighAccuracy: true, timeout: 4500, maximumAge: 30000 }
      );
    });
  }

  async function confirmAndSendSos() {
    const m = ensureModal();
    const sendBtn = m.querySelector("#cp-sos-confirm-btn");
    const badge = m.querySelector("#cp-sos-badge");
    const consent = Boolean(m.querySelector("#cp-sos-share-loc").checked);
    sendBtn.disabled = true;
    sendBtn.textContent = "Sending…";
    badge.className = "badge badge-amber";
    badge.textContent = "Processing…";

    const locPayload = await captureLocationForSos(consent);
    const res = await CP.apiFetch("/api/alerts/sos/trigger", {
      method: "POST",
      body: {
        confirmed: true,
        idempotency_key: activeIdemKey,
        ack_timeout_minutes: (cachedStatus && cachedStatus.ack_timeout_minutes) || 5,
        ...locPayload,
      },
    });

    m.querySelector("#cp-sos-confirm-view").style.display = "none";
    m.querySelector("#cp-sos-result-view").style.display = "block";
    const body = m.querySelector("#cp-sos-result-body");

    if (!res.ok) {
      badge.className = "badge badge-danger";
      badge.textContent = "Failed";
      body.innerHTML = `<div class="alert alert-danger text-sm">${CP.escapeHtml((res.data && res.data.error) || "Unable to trigger SOS alert.")}</div>`;
      if (window.CPVoice) window.CPVoice.speak("Unable to send emergency alert right now. Please call your emergency contact directly.").catch(() => {});
      return;
    }

    const inc = res.data.incident || {};
    const sent = Number(res.data.sent_count || 0);
    const dels = inc.deliveries || [];
    badge.className = `badge ${sent > 0 ? "badge-teal" : "badge-danger"}`;
    badge.textContent = sent > 0 ? "Alert Sent" : "Delivery Failed";

    const delRows = dels.length
      ? dels.map((d) => `<li><strong>${CP.escapeHtml(d.caregiver_name)}</strong> (${CP.escapeHtml(d.channel.toUpperCase())}): <span class="badge ${d.status === "sent" ? "badge-teal" : "badge-amber"}">${CP.escapeHtml(d.status)}</span>${d.error_message ? ` — ${CP.escapeHtml(d.error_message)}` : ""}</li>`).join("")
      : `<li>No active primary caregivers configured yet. Add caregivers in Family Support.</li>`;

    body.innerHTML =
      `<div class="mb-2"><strong>Incident ID:</strong> <span class="mono">${CP.escapeHtml(inc.incident_code || "")}</span></div>` +
      `<div class="mb-2"><strong>Location:</strong> ${CP.escapeHtml(inc.location_label || "Location unavailable")}</div>` +
      `<ul style="margin:6px 0 0;padding-left:18px;display:flex;flex-direction:column;gap:4px;">${delRows}</ul>`;

    if (window.CPVoice) {
      const spMsg = sent > 0
        ? `Emergency SOS recorded. Alert sent to ${sent} caregiver channel.`
        : "Emergency SOS recorded, but no external provider confirmed delivery. Please call your emergency contact directly.";
      window.CPVoice.speak(spMsg, { ignoreMute: true }).catch(() => {});
    }
    window.dispatchEvent(new CustomEvent("cp:sos-updated", { detail: inc }));
  }

  function mountFab() {
    if (document.getElementById("cp-sos-fab")) return;
    fab = document.createElement("button");
    fab.id = "cp-sos-fab";
    fab.type = "button";
    fab.className = "cp-sos-fab";
    fab.setAttribute("aria-label", "Emergency SOS assistance");
    fab.innerHTML = `SOS`;
    fab.addEventListener("click", openSosModal);
    document.body.appendChild(fab);
  }

  window.CP_SOS = { open: openSosModal };
  document.addEventListener("DOMContentLoaded", mountFab);
})();
