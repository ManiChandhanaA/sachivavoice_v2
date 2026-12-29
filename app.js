const state = {
  escalationStage: "",
  lastAudioB64: "",
  recording: false,
  mediaStream: null,
  mediaRecorder: null,
  recordedChunks: [],
  audioCtx: null,
  analyser: null,
  meterTimer: null,
  recordStartedAt: 0,
  peakLevel: 0,
  pendingLetter: null,
};

const btnRecord = document.getElementById("btnRecord");
const btnPlayAgain = document.getElementById("btnPlayAgain");
const callStatus = document.getElementById("callStatus");
const screenBody = document.getElementById("screenBody");
const smsBox = document.getElementById("smsBox");
const smsText = document.getElementById("smsText");
const micNotice = document.getElementById("micNotice");
const transcriptArea = document.getElementById("transcriptArea");
const replyAudio = document.getElementById("replyAudio");

function getLang() {
  const checked = document.querySelector('input[name="lang"]:checked');
  return checked ? checked.value : "te-IN";
}
function getAnon() {
  return document.getElementById("anonToggle").checked;
}
function escapeHtml(s) {
  return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// Tabs
document.querySelectorAll(".tab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach((b) => b.classList.remove("active"));
    document.querySelectorAll(".panel").forEach((p) => p.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
    if (btn.dataset.tab === "staff" || btn.dataset.tab === "oversight") refreshAll();
  });
});

async function checkHealth() {
  const badge = document.getElementById("keyStatusBadge");
  try {
    const d = await fetch("/api/health").then((r) => r.json());
    badge.textContent = d.sarvam_key_set ? "✅ Sarvam Key Connected (v2)" : "⚠️ Demo Mode (Add Key in .env)";
  } catch {
    badge.textContent = "❌ Server Offline";
  }
}

function pickSupportedMime() {
  for (const m of ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"]) {
    if (window.MediaRecorder && MediaRecorder.isTypeSupported(m)) return m;
  }
  return "";
}
function extForMime(mime) {
  if (!mime) return "webm";
  if (mime.includes("ogg")) return "ogg";
  if (mime.includes("mp4") || mime.includes("m4a")) return "mp4";
  if (mime.includes("wav")) return "wav";
  return "webm";
}

function stopMicResources() {
  if (state.meterTimer) { clearInterval(state.meterTimer); state.meterTimer = null; }
  if (state.audioCtx) { state.audioCtx.close().catch(() => {}); state.audioCtx = null; state.analyser = null; }
  if (state.mediaStream) { state.mediaStream.getTracks().forEach((t) => t.stop()); state.mediaStream = null; }
}

async function startRecording() {
  micNotice.textContent = "";
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    micNotice.textContent = "Microphone unavailable on this URL. Use localhost/HTTPS or Speak below.";
    return;
  }
  try {
    state.mediaStream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    state.peakLevel = 0;
    try {
      state.audioCtx = new (window.AudioContext || window.webkitAudioContext)();
      if (state.audioCtx.state === "suspended") await state.audioCtx.resume();
      const src = state.audioCtx.createMediaStreamSource(state.mediaStream);
      state.analyser = state.audioCtx.createAnalyser();
      state.analyser.fftSize = 512;
      src.connect(state.analyser);
    } catch { state.analyser = null; }

    const mimeType = pickSupportedMime();
    state.recordedChunks = [];
    state.mediaRecorder = mimeType ? new MediaRecorder(state.mediaStream, { mimeType }) : new MediaRecorder(state.mediaStream);
    state.mediaRecorder.ondataavailable = (e) => { if (e.data && e.data.size > 0) state.recordedChunks.push(e.data); };
    state.mediaRecorder.onstop = () => {
      const actualMime = state.mediaRecorder.mimeType || mimeType || "audio/webm";
      const blob = new Blob(state.recordedChunks, { type: actualMime });
      const dur = (Date.now() - state.recordStartedAt) / 1000;
      const peak = state.peakLevel;
      stopMicResources();
      sendRecordedBlob(blob, actualMime, dur, peak);
    };
    state.recordStartedAt = Date.now();
    state.mediaRecorder.start(250);
    state.recording = true;
    btnRecord.classList.add("recording");
    btnRecord.textContent = "⏹️ Tap to Stop & Send";
    callStatus.textContent = "Listening…";

    const dataArr = new Uint8Array(state.analyser ? state.analyser.frequencyBinCount : 1);
    state.meterTimer = setInterval(() => {
      const secs = Math.floor((Date.now() - state.recordStartedAt) / 1000);
      let bar = "";
      if (state.analyser) {
        state.analyser.getByteTimeDomainData(dataArr);
        let maxDev = 0;
        for (let i = 0; i < dataArr.length; i++) maxDev = Math.max(maxDev, Math.abs(dataArr[i] - 128));
        const pct = Math.min(100, Math.round((maxDev / 64) * 100));
        if (pct > state.peakLevel) state.peakLevel = pct;
        const blocks = Math.min(8, Math.round(pct / 12));
        bar = ` | Mic: ${"█".repeat(blocks)}${"░".repeat(8 - blocks)} ${pct}%`;
      }
      micNotice.textContent = `🎙️ Listening (${secs}s)${bar}`;
    }, 150);
  } catch {
    stopMicResources();
    micNotice.textContent = "Mic blocked or unavailable. Allow microphone access in Chrome.";
  }
}

function stopRecordingAndSend() {
  state.recording = false;
  btnRecord.classList.remove("recording");
  btnRecord.textContent = "📞 Tap to Speak";
  callStatus.textContent = "Checking…";
  if (state.mediaRecorder && state.mediaRecorder.state !== "inactive") state.mediaRecorder.stop();
  else stopMicResources();
}

async function sendRecordedBlob(blob, mimeType, durationSec, peakLevel) {
  if (durationSec < 0.6 || blob.size < 1000) {
    micNotice.textContent = "Too short — tap once, speak 2–4 seconds, then tap Stop.";
    callStatus.textContent = "Try Again";
    return;
  }
  if (peakLevel > 0 && peakLevel < 5) {
    micNotice.textContent = "Mic heard almost silence. Check Windows Sound → Input mic.";
    callStatus.textContent = "Too Quiet";
    return;
  }
  const fd = new FormData();
  fd.append("audio", blob, `utterance.${extForMime(mimeType)}`);
  fd.append("language", getLang());
  fd.append("escalation_stage", state.escalationStage);
  fd.append("is_anonymous", String(getAnon()));
  try {
    const r = await fetch("/api/voice", { method: "POST", body: fd });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "Voice request failed");
    micNotice.textContent = "";
    renderBotResult(data);
  } catch (err) {
    micNotice.textContent = err.message;
    callStatus.textContent = "Try Again";
  }
}

async function sendTextTurn(text) {
  micNotice.textContent = "";
  callStatus.textContent = "Checking…";
  try {
    const r = await fetch("/api/text", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        text,
        language: getLang(),
        escalation_stage: state.escalationStage,
        is_anonymous: getAnon(),
      }),
    });
    const data = await r.json();
    if (!r.ok) throw new Error(data.detail || "Request failed");
    renderBotResult(data);
  } catch (err) {
    micNotice.textContent = err.message;
    callStatus.textContent = "Try Again";
  }
}

function playAudioBase64(b64) {
  if (!b64) return;
  state.lastAudioB64 = b64;
  replyAudio.src = `data:audio/mp3;base64,${b64}`;
  btnPlayAgain.classList.remove("hidden");
  replyAudio.play().catch(() => { micNotice.textContent = "Tap 'Play Again' to hear the Telugu voice reply."; });
}

function renderBotResult(data) {
  state.escalationStage = data.escalation_stage || "";
  const replyText = getLang() === "te-IN" ? data.reply_te : data.reply_en;
  callStatus.textContent = data.privacy_alert
    ? "🛡️ Privacy Shield"
    : state.escalationStage === "awaiting_consent"
    ? "Awaiting Consent"
    : "Connected";

  const routeBadge = data.forwarded_to
    ? `<div style="margin-bottom:6px;"><span class="status-pill pill-blue">${escapeHtml(data.category_label || "Routed")}</span> → <span class="status-pill pill-green">${escapeHtml(data.forwarded_to)}</span></div>`
    : "";

  screenBody.innerHTML = `${routeBadge}<p><strong>${escapeHtml(replyText)}</strong></p>`;
  if (data.sms_text) {
    smsText.textContent = data.sms_text;
    smsBox.classList.remove("hidden");
  }
  const bubbleClass = data.privacy_alert ? "alert" : "bot";
  transcriptArea.innerHTML =
    `<div class="bubble user"><strong>Caller:</strong> ${escapeHtml(data.transcript)}</div>` +
    `<div class="bubble ${bubbleClass}">${routeBadge}<strong>SachivaVoice:</strong> ${escapeHtml(data.reply_te)}<br><small>${escapeHtml(data.reply_en)}</small></div>` +
    transcriptArea.innerHTML;

  playAudioBase64(data.reply_audio_base64);
  refreshAll();
}

btnRecord.addEventListener("click", () => { if (!state.recording) startRecording(); else stopRecordingAndSend(); });
btnPlayAgain.addEventListener("click", () => playAudioBase64(state.lastAudioB64));
btnRecord.disabled = false;

document.querySelectorAll(".demo-btn").forEach((b) => {
  b.addEventListener("click", () => sendTextTurn(b.dataset.text));
});

document.getElementById("textForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = document.getElementById("textInput");
  if (!input.value.trim()) return;
  sendTextTurn(input.value.trim());
  input.value = "";
});

// ---- Wispr Flow-style Speak-to-Fill Dictation ----
const btnDictate = document.getElementById("btnDictate");
const dictateStatus = document.getElementById("dictateStatus");
const dictateState = { recording: false, mediaStream: null, mediaRecorder: null, chunks: [], startedAt: 0, timer: null };

function stopDictateResources() {
  if (dictateState.timer) { clearInterval(dictateState.timer); dictateState.timer = null; }
  if (dictateState.mediaStream) { dictateState.mediaStream.getTracks().forEach((t) => t.stop()); dictateState.mediaStream = null; }
}

if (btnDictate) {
  btnDictate.addEventListener("click", async () => {
    if (!dictateState.recording) {
      dictateStatus.style.color = "#059669";
      dictateStatus.textContent = "";
      try {
        dictateState.mediaStream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        });
        const mimeType = pickSupportedMime();
        dictateState.chunks = [];
        dictateState.mediaRecorder = mimeType ? new MediaRecorder(dictateState.mediaStream, { mimeType }) : new MediaRecorder(dictateState.mediaStream);
        dictateState.mediaRecorder.ondataavailable = (e) => { if (e.data && e.data.size > 0) dictateState.chunks.push(e.data); };
        dictateState.mediaRecorder.onstop = async () => {
          const actualMime = dictateState.mediaRecorder.mimeType || mimeType || "audio/webm";
          const blob = new Blob(dictateState.chunks, { type: actualMime });
          const dur = (Date.now() - dictateState.startedAt) / 1000;
          stopDictateResources();
          if (dur < 0.5 || blob.size < 1000) {
            dictateStatus.style.color = "#DC2626";
            dictateStatus.textContent = "Too short — tap Speak, talk 2–3s, then tap Stop.";
            return;
          }
          dictateStatus.style.color = "#0B3D91";
          dictateStatus.textContent = "Transcribing your voice…";
          const fd = new FormData();
          fd.append("audio", blob, `dictation.${extForMime(actualMime)}`);
          fd.append("language", getLang());
          try {
            const r = await fetch("/api/transcribe", { method: "POST", body: fd });
            const d = await r.json();
            if (!r.ok) throw new Error(d.detail || "Could not transcribe");
            if (d.privacy_alert) {
              dictateStatus.style.color = "#DC2626";
              dictateStatus.textContent = "🛡️ " + d.message;
              refreshAll();
              return;
            }
            const input = document.getElementById("textInput");
            input.value = (input.value ? input.value + " " : "") + d.transcript;
            input.focus();
            dictateStatus.style.color = "#059669";
            dictateStatus.textContent = "✅ Words added! Tap Send to chat OR Draft Letter to file a petition.";
            refreshAll();
          } catch (err) {
            dictateStatus.style.color = "#DC2626";
            dictateStatus.textContent = err.message;
          }
        };
        dictateState.startedAt = Date.now();
        dictateState.mediaRecorder.start(250);
        dictateState.recording = true;
        btnDictate.classList.add("recording");
        btnDictate.textContent = "⏹️ Stop";
        dictateState.timer = setInterval(() => {
          dictateStatus.textContent = `🎙️ Listening (${Math.floor((Date.now() - dictateState.startedAt) / 1000)}s)… tap Stop when done.`;
        }, 250);
      } catch {
        stopDictateResources();
        dictateStatus.style.color = "#DC2626";
        dictateStatus.textContent = "Mic blocked — allow microphone access in Chrome.";
      }
    } else {
      dictateState.recording = false;
      btnDictate.classList.remove("recording");
      btnDictate.textContent = "🎙️ Speak";
      if (dictateState.mediaRecorder && dictateState.mediaRecorder.state !== "inactive") dictateState.mediaRecorder.stop();
      else stopDictateResources();
    }
  });
}

// ---- Voice-to-Letter Formal Petition Drafter & Filer ----
const btnDraftLetter = document.getElementById("btnDraftLetter");
const letterPreview = document.getElementById("letterPreview");
if (btnDraftLetter) {
  btnDraftLetter.addEventListener("click", async () => {
    const text = document.getElementById("textInput").value.trim();
    if (!text) {
      dictateStatus.style.color = "#DC2626";
      dictateStatus.textContent = "Tap Speak (or type) your issue first, then click Draft Letter.";
      return;
    }
    dictateStatus.style.color = "#0B3D91";
    dictateStatus.textContent = "Categorising issue & drafting formal Telugu + English letter…";
    try {
      const r = await fetch("/api/draft-letter", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text, language: getLang(), is_anonymous: getAnon() }),
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || "Could not draft letter");
      if (d.privacy_alert) {
        dictateStatus.style.color = "#DC2626";
        dictateStatus.textContent = "🛡️ " + d.message;
        refreshAll();
        return;
      }
      state.pendingLetter = d;
      document.getElementById("letterCatBadge").textContent = d.category_label;
      document.getElementById("letterDeskBadge").textContent = d.forwarded_to;
      document.getElementById("letterSla").textContent = `(SLA: ${d.sla_days} days)`;
      document.getElementById("letterTe").textContent = d.letter_te;
      document.getElementById("letterEn").textContent = d.letter_en;
      letterPreview.classList.remove("hidden");
      dictateStatus.style.color = "#059669";
      dictateStatus.textContent = "✅ Formal letter drafted! Review below and click Confirm & File Ticket.";
    } catch (err) {
      dictateStatus.style.color = "#DC2626";
      dictateStatus.textContent = err.message;
    }
  });
}

document.getElementById("btnDiscardLetter")?.addEventListener("click", () => {
  state.pendingLetter = null;
  letterPreview.classList.add("hidden");
  dictateStatus.textContent = "";
});

document.getElementById("btnFileLetter")?.addEventListener("click", async () => {
  if (!state.pendingLetter) return;
  const p = state.pendingLetter;
  dictateStatus.style.color = "#0B3D91";
  dictateStatus.textContent = "Filing ticket & forwarding to concerned desk…";
  try {
    const r = await fetch("/api/file-letter", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        category_key: p.category_key,
        subject_en: p.subject_en,
        letter_te: p.letter_te,
        letter_en: p.letter_en,
        original_text: p.original_text,
        is_anonymous: getAnon(),
      }),
    });
    const d = await r.json();
    if (!r.ok) throw new Error(d.detail || "Could not file ticket");
    state.pendingLetter = null;
    letterPreview.classList.add("hidden");
    document.getElementById("textInput").value = "";
    dictateStatus.style.color = "#059669";
    dictateStatus.textContent = `✅ Filed as ${d.ticket_no} → ${d.forwarded_to}`;
    renderBotResult({
      transcript: `[Formal Letter] ${p.subject_en}`,
      category_label: d.category_label,
      forwarded_to: d.forwarded_to,
      reply_te: d.message_te,
      reply_en: d.message_en,
      reply_audio_base64: d.audio_base64,
      sms_text: `${d.ticket_no} → ${d.forwarded_to}`,
    });
  } catch (err) {
    dictateStatus.style.color = "#DC2626";
    dictateStatus.textContent = err.message;
  }
});

// ---- Staff & Oversight Dashboards ----
async function refreshAll() {
  const [stats, emps, apps, comps, escStaff, escOver, notifs] = await Promise.all([
    fetch("/api/stats").then((r) => r.json()),
    fetch("/api/employees").then((r) => r.json()),
    fetch("/api/applications").then((r) => r.json()),
    fetch("/api/complaints").then((r) => r.json()),
    fetch("/api/escalations?view=staff").then((r) => r.json()),
    fetch("/api/escalations?view=oversight").then((r) => r.json()),
    fetch("/api/notifications").then((r) => r.json()),
  ]);

  document.getElementById("kpiTrips").textContent = stats.trips_saved;
  document.getElementById("kpiWages").textContent = `₹${stats.wages_saved_inr}`;
  document.getElementById("kpiOverdue").textContent = stats.overdue_files;
  document.getElementById("kpiComplaints").textContent = stats.open_complaints;
  document.getElementById("statDeleted").textContent = stats.audio_deleted_count;
  document.getElementById("statMasked").textContent = stats.masked_views_count;
  document.getElementById("statAnon").textContent = stats.anonymous_count;
  document.getElementById("statPii").textContent = stats.pii_blocked_count;

  document.getElementById("employeesList").innerHTML = emps
    .map((e) => {
      const pill = e.status_today === "present" ? "pill-green" : e.status_today === "on_leave" ? "pill-red" : "pill-yellow";
      return `<div class="emp-card">
        <h4>${escapeHtml(e.role)} — ${escapeHtml(e.name)}</h4>
        <span class="status-pill ${pill}">${escapeHtml(e.status_today)}</span>
        <div style="margin-top:8px;">
          <button class="btn-sm btn-green" onclick="setEmpStatus(${e.id},'present')">Present</button>
          <button class="btn-sm btn-red" onclick="setEmpStatus(${e.id},'on_leave')">On Leave</button>
          <button class="btn-sm btn-saffron" onclick="setEmpStatus(${e.id},'field_visit')">Field</button>
        </div>
      </div>`;
    }).join("");

  document.getElementById("appsList").innerHTML = `<table>
    <thead><tr><th>App No</th><th>Citizen</th><th>Service</th><th>Phone (Masked)</th><th>Status</th><th>Action</th></tr></thead>
    <tbody>${apps.map((a) => {
      const stPill = a.status === "ready" ? "pill-green" : a.status === "rejected" ? "pill-red" : "pill-yellow";
      const overdueTag = a.is_overdue ? ' <span class="status-pill pill-red">OVERDUE</span>' : "";
      return `<tr>
        <td><strong>${escapeHtml(a.app_no)}</strong></td>
        <td>${escapeHtml(a.citizen_name)}<br><small class="muted">${escapeHtml(a.ward)}</small></td>
        <td>${escapeHtml(a.service_name)}${a.missing_doc_en ? `<br><small class="muted">${escapeHtml(a.missing_doc_en)}</small>` : ""}</td>
        <td>${escapeHtml(a.phone_masked)}</td>
        <td><span class="status-pill ${stPill}">${escapeHtml(a.status)}</span>${overdueTag}</td>
        <td>${a.status !== "ready" ? `<button class="btn-sm btn-green" onclick="markReady('${a.app_no}')">Mark Ready</button>` : "✅ Ready"}</td>
      </tr>`;
    }).join("")}</tbody></table>`;

  document.getElementById("complaintsList").innerHTML = `<table>
    <thead><tr><th>Ticket / Category</th><th>Forwarded To (Dept)</th><th>Issue & Landmark</th><th>Status</th><th>Proof / Action</th></tr></thead>
    <tbody>${comps.map((c) => {
      const pill = c.status === "resolved" ? "pill-green" : "pill-yellow";
      const letterBadge = c.letter_body ? ' <span class="status-pill pill-blue">📄 Letter</span>' : "";
      const photo = c.photo_url ? `<img class="proof-img" src="${c.photo_url}" alt="Proof" />` : "";
      const action = c.status === "open"
        ? `<input type="file" accept="image/*" id="photo-${c.id}" style="max-width:150px;font-size:11px;" /><br><button class="btn-sm btn-green" style="margin-top:4px;" onclick="resolveComp(${c.id})">Mark Resolved</button>`
        : photo || "✅ Resolved";
      return `<tr>
        <td><strong>${escapeHtml(c.complaint_no)}</strong>${letterBadge}<br><small class="muted">${escapeHtml(c.category)}</small></td>
        <td><span class="status-pill pill-blue">${escapeHtml(c.department_desk || "General Desk")}</span></td>
        <td>${escapeHtml(c.description_te)}<br><small class="muted">${escapeHtml(c.landmark)} • ${escapeHtml(c.ward)}</small></td>
        <td><span class="status-pill ${pill}">${escapeHtml(c.status)}</span></td>
        <td>${action}</td>
      </tr>`;
    }).join("")}</tbody></table>`;

  document.getElementById("staffEscalationsList").innerHTML = `<table>
    <thead><tr><th>Ticket</th><th>Caller (Masked)</th><th>Summary</th><th>Consent</th></tr></thead>
    <tbody>${escStaff.map((x) => `<tr>
      <td><strong>${escapeHtml(x.ticket_no)}</strong></td>
      <td><span class="status-pill pill-blue">${escapeHtml(x.citizen_name)}</span><br><small class="muted">${escapeHtml(x.phone_masked)}</small></td>
      <td>${escapeHtml(x.summary_en)}</td>
      <td><span class="status-pill pill-green">Spoken YES</span></td>
    </tr>`).join("")}</tbody></table>`;

  document.getElementById("oversightList").innerHTML = `<table>
    <thead><tr><th>Ticket</th><th>Verified Caller</th><th>App No</th><th>Telugu / English Summary</th><th>Desk</th></tr></thead>
    <tbody>${escOver.map((x) => `<tr>
      <td><strong>${escapeHtml(x.ticket_no)}</strong></td>
      <td>${escapeHtml(x.citizen_name)}<br><small class="muted">${escapeHtml(x.ward)} • ${escapeHtml(x.phone_display)}</small></td>
      <td>${escapeHtml(x.app_no)}</td>
      <td>${escapeHtml(x.summary_te)}<br><small class="muted">${escapeHtml(x.summary_en)}</small></td>
      <td><span class="status-pill pill-red">${escapeHtml(x.target_desk)}</span></td>
    </tr>`).join("")}</tbody></table>`;

  document.getElementById("notifList").innerHTML = notifs
    .map((n) => `<div class="notif-item"><strong>[${escapeHtml(n.channel)}] ${escapeHtml(n.ref_no)}</strong> — ${escapeHtml(n.message_te)} <small class="muted">(${escapeHtml(n.created_at)})</small></div>`)
    .join("") || `<p class="muted">No notifications sent yet.</p>`;
}

window.setEmpStatus = async (id, status_today) => {
  await fetch(`/api/employees/${id}`, { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ status_today }) });
  refreshAll();
};
window.markReady = async (appNo) => {
  const d = await fetch(`/api/applications/${appNo}/ready`, { method: "PATCH" }).then((r) => r.json());
  if (d.message_te) {
    smsText.textContent = d.message_te;
    smsBox.classList.remove("hidden");
    screenBody.innerHTML = `<p><strong>📲 Pickup Call:</strong> ${escapeHtml(d.message_te)}</p>`;
    playAudioBase64(d.audio_base64);
  }
  refreshAll();
};
window.resolveComp = async (id) => {
  const input = document.getElementById(`photo-${id}`);
  const fd = new FormData();
  if (input && input.files && input.files[0]) fd.append("photo", input.files[0]);
  await fetch(`/api/complaints/${id}/resolve`, { method: "POST", body: fd });
  refreshAll();
};

checkHealth();
refreshAll();
