/* CognitivePath — Family Support SOS Caregiver & Incident Response Panel */
(function () {
  function el(id) { return document.getElementById(id); }

  const STATUS_BADGE = {
    sos_triggered: ["badge-danger", "SOS Triggered"],
    notification_processing: ["badge-amber", "Notification Processing"],
    alert_sent: ["badge-teal", "Alert Sent"],
    delivered: ["badge-teal", "Delivered"],
    acknowledged: ["badge-navy", "Caregiver Acknowledged"],
    help_on_the_way: ["badge-teal", "Help on the Way"],
    resolved: ["badge-grey", "Resolved"],
    delivery_failed: ["badge-danger", "Delivery Failed"],
  };

  function badgeHtml(status) {
    const [cls, label] = STATUS_BADGE[status] || ["badge-grey", status || "Unknown"];
    return `<span class="badge ${cls}">${CP.escapeHtml(label)}</span>`;
  }

  async function loadStatus() {
    const box = el("sos-provider-status");
    if (!box) return;
    const res = await CP.apiFetch("/api/alerts/sos/status");
    if (!res.ok) {
      box.textContent = "Unable to load SOS provider status.";
      return;
    }
    const p = res.data.providers || {};
    const chip = (label, info) => {
      const ok = Boolean(info && info.configured);
      const missing = (info && info.missing && info.missing.length) ? ` (missing: ${info.missing.join(", ")})` : "";
      return `<span class="badge ${ok ? "badge-teal" : "badge-grey"}" title="${CP.escapeHtml(missing)}">${CP.escapeHtml(label)}: ${ok ? "Configured" : "Not configured"}${CP.escapeHtml(missing)}</span>`;
    };
    box.innerHTML =
      chip("SMS · Twilio", p.sms) +
      chip("Email · Resend", p.email) +
      chip("Web Push · VAPID", p.push);
  }

  function showMigrationBanner(msg) {
    const b = el("sos-migration-banner");
    if (!b) return;
    if (msg) {
      b.style.display = "block";
      b.textContent = msg;
    } else {
      b.style.display = "none";
    }
  }

  async function loadCaregivers() {
    const box = el("sos-caregivers-list");
    if (!box) return;
    const res = await CP.apiFetch("/api/alerts/sos/caregivers");
    if (!res.ok) {
      if (res.data && res.data.migration_required) showMigrationBanner(res.data.error);
      box.textContent = (res.data && res.data.error) || "Unable to load caregivers.";
      return;
    }
    showMigrationBanner("");
    const list = res.data.caregivers || [];
    if (!list.length) {
      box.innerHTML = `<div class="text-xs text-muted">No caregiver contacts added yet. Add at least one primary caregiver above.</div>`;
      return;
    }
    box.innerHTML = list.map((cg) => {
      const chans = [cg.notify_sms && cg.phone ? "SMS" : "", cg.notify_email && cg.email ? "Email" : "", cg.notify_push ? "Push" : ""].filter(Boolean).join(", ");
      return `
        <div class="card card-compact mb-2" style="background:var(--bg-surface);">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div>
              <strong>${CP.escapeHtml(cg.name)}</strong>
              ${cg.relationship ? `<span class="text-xs text-muted"> (${CP.escapeHtml(cg.relationship)})</span>` : ""}
              <span class="badge ${cg.priority === "primary" ? "badge-teal" : "badge-amber"}" style="margin-left:6px;font-size:0.65rem;">${CP.escapeHtml(cg.priority)}</span>
            </div>
            <button type="button" class="btn btn-ghost btn-sm" style="color:var(--danger);" data-del-cg="${cg.id}">Remove</button>
          </div>
          <div class="text-xs text-muted mt-1">
            ${cg.phone ? `Phone: <span class="mono">${CP.escapeHtml(cg.phone)}</span>` : ""}
            ${cg.phone && cg.email ? " · " : ""}
            ${cg.email ? `Email: ${CP.escapeHtml(cg.email)}` : ""}
            ${chans ? ` · Channels: ${CP.escapeHtml(chans)}` : ""}
          </div>
        </div>`;
    }).join("");

    box.querySelectorAll("[data-del-cg]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Remove this caregiver contact?")) return;
        const dr = await CP.apiFetch(`/api/alerts/sos/caregivers/${btn.dataset.delCg}`, { method: "DELETE" });
        if (dr.ok) { CP.toast("Caregiver removed."); loadCaregivers(); }
        else CP.toast((dr.data && dr.data.error) || "Could not remove caregiver.", "error");
      });
    });
  }

  async function loadIncidents() {
    const box = el("sos-incidents-list");
    if (!box) return;
    const res = await CP.apiFetch("/api/alerts/sos/incidents");
    if (!res.ok) {
      if (res.data && res.data.migration_required) showMigrationBanner(res.data.error);
      box.textContent = (res.data && res.data.error) || "Unable to load SOS incidents.";
      return;
    }
    const list = res.data.incidents || [];
    if (!list.length) {
      box.innerHTML = `<div class="text-xs text-muted">No emergency SOS incidents recorded.</div>`;
      return;
    }
    box.innerHTML = list.map((inc) => {
      const osm = (inc.latitude !== null && inc.longitude !== null && inc.latitude !== undefined && inc.longitude !== undefined)
        ? ` <a href="https://www.openstreetmap.org/?mlat=${encodeURIComponent(inc.latitude)}&mlon=${encodeURIComponent(inc.longitude)}#map=17/${encodeURIComponent(inc.latitude)}/${encodeURIComponent(inc.longitude)}" target="_blank" rel="noopener noreferrer">View on Map ↗</a>`
        : "";
      const dels = (inc.deliveries || []).map((d) => {
        const cls = d.status === "sent" || d.status === "delivered"
          ? "badge-teal"
          : d.status === "failed"
            ? "badge-danger"
            : "badge-grey";
        const errTitle = d.error_message ? ` title="${CP.escapeHtml(d.error_message)}"` : "";
        return `<span class="badge ${cls}"${errTitle} style="font-size:0.64rem;margin:2px 4px 0 0;">${CP.escapeHtml(d.caregiver_name)} · ${CP.escapeHtml(d.channel.toUpperCase())}: ${CP.escapeHtml(d.status.replace(/_/g, " "))}</span>`;
      }).join("") || `<span class="text-xs text-muted">No delivery records.</span>`;
      const isOpen = inc.status !== "resolved";
      return `
        <div class="card card-compact mb-2" id="incident-${CP.escapeHtml(inc.incident_code)}" style="background:var(--bg-surface);">
          <div class="flex flex-wrap items-center justify-between gap-2 mb-1">
            <strong class="mono text-xs">${CP.escapeHtml(inc.incident_code)}</strong>
            ${badgeHtml(inc.status)}
          </div>
          <div class="text-xs text-muted mb-1">
            Time: ${CP.escapeHtml(inc.created_at)} · Location: <strong>${CP.escapeHtml(inc.location_label || "Location unavailable")}</strong>${osm}
          </div>
          <div class="mb-2">${dels}</div>
          ${isOpen ? `
            <div class="flex flex-wrap gap-2">
              <button type="button" class="btn btn-outline btn-sm" data-sos-act="ack" data-code="${CP.escapeHtml(inc.incident_code)}">Acknowledge</button>
              <button type="button" class="btn btn-navy btn-sm" data-sos-act="way" data-code="${CP.escapeHtml(inc.incident_code)}">Help on the Way</button>
              <button type="button" class="btn btn-outline btn-sm" data-sos-act="esc" data-code="${CP.escapeHtml(inc.incident_code)}">Escalate Backup</button>
              <button type="button" class="btn btn-primary btn-sm" data-sos-act="res" data-code="${CP.escapeHtml(inc.incident_code)}">Mark Resolved</button>
            </div>` : `<div class="text-xs text-muted">Resolved at ${CP.escapeHtml(inc.resolved_at || "")}</div>`}
        </div>`;
    }).join("");

    box.querySelectorAll("[data-sos-act]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const code = btn.dataset.code;
        const act = btn.dataset.sosAct;
        let url = `/api/alerts/sos/incidents/${encodeURIComponent(code)}/acknowledge`;
        let body = {};
        if (act === "way") body = { help_on_the_way: true };
        else if (act === "res") {
          url = `/api/alerts/sos/incidents/${encodeURIComponent(code)}/resolve`;
          body = { note: "Marked resolved from Family Support dashboard." };
        } else if (act === "esc") {
          url = `/api/alerts/sos/incidents/${encodeURIComponent(code)}/escalate`;
          body = { force: false };
        }
        const r = await CP.apiFetch(url, { method: "POST", body });
        if (r.ok) {
          CP.toast(r.data.reason || `Incident ${code} updated.`);
          loadIncidents();
        } else {
          CP.toast((r.data && r.data.error) || "Update failed.", "error");
        }
      });
    });
  }

  document.addEventListener("DOMContentLoaded", () => {
    if (!el("sos-management-section")) return;
    el("cg-open-sos-btn")?.addEventListener("click", () => {
      if (window.CP_SOS) window.CP_SOS.open();
    });
    el("sos-btn-refresh")?.addEventListener("click", () => {
      loadStatus();
      loadCaregivers();
      loadIncidents();
    });
    function openTestModal() {
      const m = el("sos-test-modal");
      if (!m) return;
      el("sos-test-confirm-cb").checked = false;
      el("sos-test-result").style.display = "none";
      el("sos-test-result").innerHTML = "";
      m.classList.add("open");
    }
    function closeTestModal() {
      el("sos-test-modal")?.classList.remove("open");
    }
    el("sos-btn-test")?.addEventListener("click", openTestModal);
    el("sos-test-close")?.addEventListener("click", closeTestModal);
    el("sos-test-cancel")?.addEventListener("click", closeTestModal);
    el("sos-test-send")?.addEventListener("click", async () => {
      const phone = (el("sos-test-phone").value || "").trim();
      const email = (el("sos-test-email").value || "").trim();
      const confirmed = Boolean(el("sos-test-confirm-cb").checked);
      const out = el("sos-test-result");
      out.style.display = "block";
      if (!phone && !email) {
        out.innerHTML = `<div class="alert alert-warn text-xs">Enter your own phone number and/or email address first.</div>`;
        return;
      }
      if (!confirmed) {
        out.innerHTML = `<div class="alert alert-warn text-xs">Check the confirmation box before sending a real [TEST] message.</div>`;
        return;
      }
      const btn = el("sos-test-send");
      btn.disabled = true;
      btn.textContent = "Sending Test…";
      const r = await CP.apiFetch("/api/alerts/sos/test", {
        method: "POST",
        body: { confirmed: true, phone, email },
      });
      btn.disabled = false;
      btn.textContent = "Send Test to Me Only";
      if (!r.ok) {
        out.innerHTML = `<div class="alert alert-danger text-xs">${CP.escapeHtml((r.data && r.data.error) || "Test failed.")}</div>`;
        return;
      }
      const rows = (r.data.results || []).map((row) => {
        const cls = row.status === "sent" ? "badge-teal" : row.status === "failed" ? "badge-danger" : "badge-grey";
        const label = String(row.status || "unknown").replace(/_/g, " ");
        return `<li style="margin-bottom:4px;"><strong>${CP.escapeHtml(row.channel.toUpperCase())}</strong> (${CP.escapeHtml(row.recipient_masked || "masked")}): <span class="badge ${cls}">${CP.escapeHtml(label)}</span>${row.error ? ` — ${CP.escapeHtml(row.error)}` : ""}</li>`;
      }).join("");
      out.innerHTML = `<ul style="margin:0;padding-left:18px;">${rows}</ul>`;
      const sent = Number(r.data.sent_count || 0);
      if (sent > 0) CP.toast(`Provider accepted ${sent} test message(s).`);
      else CP.toast("No provider confirmed delivery — see status details in the dialog.", "warn");
    });

    el("sos-caregiver-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const body = {
        name: el("sc-name").value.trim(),
        relationship: el("sc-rel").value.trim(),
        phone: el("sc-phone").value.trim(),
        email: el("sc-email").value.trim(),
        priority: el("sc-priority").value,
        notify_sms: el("sc-sms").checked,
        notify_email: el("sc-email-cb").checked,
        notify_push: el("sc-push").checked,
      };
      const r = await CP.apiFetch("/api/alerts/sos/caregivers", { method: "POST", body });
      if (r.ok) {
        CP.toast("Caregiver contact saved.");
        e.target.reset();
        el("sc-sms").checked = true;
        el("sc-email-cb").checked = true;
        el("sc-push").checked = true;
        loadCaregivers();
      } else {
        CP.toast((r.data && r.data.error) || "Could not save caregiver.", "error");
      }
    });

    window.addEventListener("cp:sos-updated", () => loadIncidents());
    loadStatus();
    loadCaregivers();
    loadIncidents();
  });
})();
