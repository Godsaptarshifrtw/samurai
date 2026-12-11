const byId = (id) => document.getElementById(id);
const upload = byId("video-input");
const preview = byId("source-video");
const drawArea = byId("draw-area");
const selection = byId("selection");
const prompt = byId("prompt");
const button = byId("run");
const backend = byId("backend");
const coords = ["left", "top", "right", "bottom"].map(byId);
const jobKey = "fieldtrack.activeJob";
let file = null;
let previewUrl = "";
let box = null;
let dragStart = null;
let configured = false;
let localAvailable = false;
let busy = false;
let timer;
let hostedSession = null;
let uploadedDraft = null;
const hosting = window.fieldTrackHosting;

function mode() {
  return document.querySelector('input[name="mode"]:checked').value;
}

function validate() {
  const targetReady = mode() === "text" ? Boolean(prompt.value.trim()) : validBox(box);
  const workerAvailable = backend.value === "local" ? localAvailable : configured;
  button.disabled = !(workerAvailable && file && targetReady && !busy);
}
backend.addEventListener("change", validate);

function showProgress(label = "", detail = "") {
  button.textContent = label || "Run tracking";
  byId("job-loader").hidden = !label;
  const hint = byId("run-progress");
  if (hint.textContent !== detail) hint.textContent = detail;
  hint.hidden = !detail;
}

function formError(message = "") {
  byId("form-error").textContent = message;
  byId("form-error").hidden = !message;
}

function validBox(candidate) {
  return candidate && candidate.every((value) => Number.isFinite(value) && value >= 0 && value <= 1)
    && candidate[2] - candidate[0] >= 0.005 && candidate[3] - candidate[1] >= 0.005;
}

function showBox(candidate, syncInputs = true) {
  box = candidate;
  selection.hidden = !candidate;
  byId("clear-box").disabled = !candidate && coords.every((input) => !input.value);
  if (syncInputs) {
    coords.forEach((input, index) => { input.value = candidate ? (candidate[index] * 100).toFixed(2) : ""; });
  }
  if (candidate) {
    const [x1, y1, x2, y2] = candidate;
    selection.style.left = `${x1 * 100}%`;
    selection.style.top = `${y1 * 100}%`;
    selection.style.width = `${(x2 - x1) * 100}%`;
    selection.style.height = `${(y2 - y1) * 100}%`;
  }
  byId("box-hint").textContent = validBox(candidate) ? "Box selected. Drag again to replace it."
    : "Drag around the object in the first-frame preview.";
  validate();
}

function fitOverlay() {
  if (!preview.videoWidth) return;
  const { width, height } = preview.getBoundingClientRect();
  const scale = Math.min(width / preview.videoWidth, height / preview.videoHeight);
  const videoWidth = preview.videoWidth * scale;
  const videoHeight = preview.videoHeight * scale;
  drawArea.style.left = `${(width - videoWidth) / 2}px`;
  drawArea.style.top = `${(height - videoHeight) / 2}px`;
  drawArea.style.width = `${videoWidth}px`;
  drawArea.style.height = `${videoHeight}px`;
}

function choose(candidate) {
  if (!candidate) return;
  if (!candidate.name.toLowerCase().endsWith(".mp4") || candidate.size > 100 * 1024 * 1024) {
    formError("Choose an MP4 under 100 MB.");
    return;
  }
  formError();
  if (previewUrl) URL.revokeObjectURL(previewUrl);
  previewUrl = URL.createObjectURL(candidate);
  file = candidate;
  uploadedDraft = null;
  preview.src = previewUrl;
  byId("source-name").textContent = file.name;
  byId("source-info").textContent = `${(file.size / (1024 * 1024)).toFixed(1)} MB`;
  showBox(null);
  byId("empty").hidden = true;
  byId("frame-wrap").hidden = false;
  validate();
}

upload.addEventListener("change", () => {
  choose(upload.files[0]);
  upload.value = "";
});
const drop = byId("drop-area");
for (const event of ["dragenter", "dragover"]) {
  drop.addEventListener(event, (event) => {
    event.preventDefault();
    drop.classList.add("dragging");
  });
}
drop.addEventListener("dragleave", (event) => {
  if (!drop.contains(event.relatedTarget)) drop.classList.remove("dragging");
});
drop.addEventListener("drop", (event) => {
  event.preventDefault();
  drop.classList.remove("dragging");
  choose(event.dataTransfer.files[0]);
});
preview.addEventListener("loadedmetadata", () => {
  preview.style.setProperty("--source-ratio", `${preview.videoWidth} / ${preview.videoHeight}`);
  byId("source-info").textContent = `${preview.duration.toFixed(1)} s · ${(file.size / (1024 * 1024)).toFixed(1)} MB`;
  fitOverlay();
});
preview.addEventListener("error", () => {
  if (file) formError("This browser couldn’t preview the clip. Use a text prompt or export an H.264 MP4 to draw a box.");
});
new ResizeObserver(fitOverlay).observe(preview);

function pointer(event) {
  const rect = drawArea.getBoundingClientRect();
  const clamp = (n) => Math.min(1, Math.max(0, n));
  return [clamp((event.clientX - rect.left) / rect.width), clamp((event.clientY - rect.top) / rect.height)];
}

function fromCorners([x1, y1], [x2, y2]) {
  return [Math.min(x1, x2), Math.min(y1, y2), Math.max(x1, x2), Math.max(y1, y2)];
}

drawArea.addEventListener("pointerdown", (event) => {
  if (event.button !== 0 || !preview.videoWidth || dragStart) return;
  dragStart = { point: pointer(event), pointerId: event.pointerId };
  drawArea.setPointerCapture(event.pointerId);
  showBox(null);
});
drawArea.addEventListener("pointermove", (event) => {
  if (dragStart?.pointerId === event.pointerId) showBox(fromCorners(dragStart.point, pointer(event)));
});
drawArea.addEventListener("pointerup", (event) => {
  if (dragStart?.pointerId !== event.pointerId) return;
  const next = fromCorners(dragStart.point, pointer(event));
  dragStart = null;
  showBox(validBox(next) ? next : null);
});
drawArea.addEventListener("pointercancel", () => { dragStart = null; showBox(null); });
byId("clear-box").addEventListener("click", () => showBox(null));
coords.forEach((input) => input.addEventListener("input", () => {
  const values = coords.map((field) => field.valueAsNumber / 100);
  showBox(validBox(values) ? values : null, false);
}));
prompt.addEventListener("input", validate);
document.querySelector(".mode-group").addEventListener("change", () => {
  const drawing = mode() === "box";
  byId("text-controls").hidden = drawing;
  byId("box-controls").hidden = !drawing;
  drawArea.hidden = !drawing;
  formError();
  validate();
  fitOverlay();
});

async function api(url, options) {
  const response = await fetch(url, { cache: "no-store", ...options });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.error || `The local server returned HTTP ${response.status}.`);
    error.status = response.status;
    throw error;
  }
  return data;
}

function hostedUrl(action, job) {
  const params = new URLSearchParams({ action });
  if (job) params.set("job", job);
  return `/api/hosted?${params}`;
}

function jsonPost(body) {
  return {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)};
}

async function submitHosted() {
  const target = { mode: mode(), prune: byId("prune").checked };
  if (target.mode === "text") target.prompt = prompt.value.trim();
  else target.box = box;
  const fingerprint = JSON.stringify(target);
  if (!uploadedDraft || uploadedDraft.file !== file || uploadedDraft.fingerprint !== fingerprint) {
    const id = crypto.randomUUID().replaceAll("-", "");
    const input = file;
    const blob = await hosting.upload(`uploads/${hostedSession}/${id}.mp4`, input, {
      access: "private", handleUploadUrl: "/api/upload", multipart: true,
      contentType: "video/mp4",
      onUploadProgress({percentage}) {
        showProgress(`Uploading ${Math.round(percentage)}%…`, "Sending the clip to private storage.");
      },
    });
    uploadedDraft = { id, url: blob.url, file: input, fingerprint };
  }
  showProgress("Submitting to Kaggle…", "Transferring the video from private storage to Kaggle.");
  writeLog("local-log", "Private upload complete. Transferring the video to Kaggle.");
  return api(hostedUrl("submit"), jsonPost({...target, id: uploadedDraft.id, blob: uploadedDraft.url}));
}

const stateLabels = {
  queued: "Queued. FieldTrack processes one video at a time.",
  uploading: "Uploading to a private Kaggle dataset",
  submitting: "Submitting SAMURAI to Kaggle",
  waiting: "Waiting for a Kaggle GPU",
  running: "Processing on Kaggle",
  running_local: "Processing on the local GPU",
  downloading: "Downloading the result",
  reconnecting: "Reconnecting to Kaggle. FieldTrack will keep checking this run.",
  complete: "Tracking complete",
  failed: "Tracking could not be completed",
};

const buttonLabels = {
  queued: "Queued…",
  uploading: "Uploading…",
  submitting: "Submitting…",
  waiting: "Waiting for GPU…",
  running: "Tracking…",
  running_local: "Tracking locally…",
  downloading: "Downloading…",
  reconnecting: "Reconnecting…",
};

function render(job) {
  const status = stateLabels[job.status] || job.status;
  byId("job-status").textContent = status;
  showProgress(buttonLabels[job.status], job.error || status);
  const link = byId("kaggle-run");
  link.hidden = !job.kaggle_url;
  if (job.kaggle_url) link.href = job.kaggle_url;
  byId("job-details").hidden = !(job.status === "complete" || job.error);
  byId("job-error").hidden = !job.error;
  byId("job-error").textContent = job.error || "";
  const video = byId("result-video");
  video.hidden = job.status !== "complete";
  byId("result-info").hidden = video.hidden;
  if (!video.hidden) {
    if (video.getAttribute("src") !== job.result_url) video.src = job.result_url;
    byId("download").href = `${job.result_url}${job.result_url.includes("?") ? "&" : "?"}download=1`;
  } else if (video.hasAttribute("src")) {
    video.removeAttribute("src");
    video.load();
  }
}

function duration(seconds) {
  if (!Number.isFinite(seconds)) return null;
  if (seconds < 60) return `${Number(seconds.toFixed(seconds < 1 ? 2 : 1))} s`;
  return `${Math.floor(seconds / 60)}m ${Math.floor(seconds % 60)}s`;
}

function renderMetrics(job, timings = {}) {
  const panel = byId("run-metrics");
  panel.hidden = job.status !== "complete";
  if (panel.hidden) return;
  const report = job.report || {};
  const tracking = report.tracking_seconds ?? (report.tracking_fps ? report.frames / report.tracking_fps : null);
  const approximate = report.tracking_seconds == null && Number.isFinite(tracking);
  const candidates = report.memory_candidates;
  const attended = report.memories_attended;
  const groups = [
    ["Tracking", [
      ["Processing speed", report.tracking_fps ? `${report.tracking_fps} FPS` : null],
      ["Frames processed", report.frames],
      ["Tracking time", Number.isFinite(tracking) ? `${approximate ? "≈ " : ""}${duration(tracking)}` : null],
      ["Average per frame", tracking > 0 && report.frames > 0 ? `${approximate ? "≈ " : ""}${(tracking * 1000 / report.frames).toFixed(1)} ms` : null],
      ["Output resolution", report.output_width && report.output_height ? `${report.output_width} × ${report.output_height}` : null],
      ["Playback rate", report.output_fps ? `${report.output_fps} FPS` : null],
    ]],
    ["Timing", [
      ["Local queue", duration(timings.local_queue_seconds)],
      ["Upload and submit", duration(timings.upload_submit_seconds)],
      ["Kaggle GPU queue", duration(timings.gpu_queue_seconds)],
      ["Kaggle job", duration(timings.gpu_job_seconds)],
      ["Worker setup", duration(report.worker_setup_seconds ?? timings.worker_setup_seconds)],
      ["Worker total", duration(report.worker_seconds ?? timings.worker_seconds)],
      ["MP4 encoding", duration(report.encoding_seconds ?? timings.encoding_seconds)],
      ["Result download", duration(timings.download_seconds)],
      ["Total turnaround", duration(timings.total_seconds)],
    ]],
    ["GPU and memory", [
      ["GPU", report.gpu],
      ["Peak PyTorch allocation", Number.isFinite(report.peak_gpu_memory_mib) ? `${report.peak_gpu_memory_mib} MiB` : null],
      ["Pruning", typeof report.pruning === "boolean" ? (report.pruning ? "On" : "Off") : null],
      ["Spatial memories attended", Number.isFinite(attended) && Number.isFinite(candidates) ? `${attended} / ${candidates}` : null],
      ["Spatial memories skipped", candidates > 0 ? `${((1 - attended / candidates) * 100).toFixed(1)}%` : null],
    ]],
  ];
  const cards = groups.flatMap(([title, entries]) => {
    const rows = entries.filter(([, value]) => value != null);
    if (!rows.length) return [];
    const card = document.createElement("div");
    card.className = "metrics-group";
    const heading = document.createElement("h4");
    heading.textContent = title;
    const list = document.createElement("dl");
    for (const [label, value] of rows) {
      const row = document.createElement("div");
      const term = document.createElement("dt");
      const field = document.createElement("dd");
      term.textContent = label;
      field.textContent = value;
      row.append(term, field);
      list.append(row);
    }
    card.append(heading, list);
    return [card];
  });
  byId("metrics-groups").replaceChildren(...cards);
  panel.hidden = !cards.length;
}

function writeLog(id, text) {
  const pane = byId(id);
  if (pane.textContent === text) return;
  const follow = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 24;
  pane.textContent = text;
  if (follow) pane.scrollTop = pane.scrollHeight;
}

async function refreshLogs(job) {
  byId("job-logs").hidden = false;
  byId("worker-log-panel").hidden = job.backend === "local";
  try {
    const logs = await api(hosting ? hostedUrl("logs", job.id) : `/api/jobs/${job.id}/logs`);
    renderMetrics(job, logs.timings);
    writeLog("local-log", logs.local || "Waiting for local job events.");
    const empty = ["complete", "failed"].includes(job.status)
      ? "No worker logs were captured for this job."
      : "Worker logs will appear as Kaggle makes them available.";
    writeLog("worker-log", logs.kaggle || empty);
  } catch {
    renderMetrics(job);
    writeLog("worker-log", "Could not load worker logs. Job status is shown above.");
  }
}

async function poll(id) {
  clearTimeout(timer);
  try {
    const job = await api(hosting ? hostedUrl("status", id) : `/api/jobs/${id}`);
    render(job);
    busy = !["complete", "failed"].includes(job.status);
    validate();
    await refreshLogs(job);
    if (busy) timer = setTimeout(() => poll(id), hosting ? 10000 : 3000);
  } catch (error) {
    if (error.status === 404) {
      localStorage.removeItem(jobKey);
      busy = false;
      byId("job-status").textContent = "Your processed video will appear here.";
      showProgress();
      byId("job-logs").hidden = true;
      byId("run-metrics").hidden = true;
    } else if (hosting && (error.status === 400 || error.status === 401)) {
      busy = false;
      showProgress();
      byId("job-status").textContent = error.message;
    } else {
      byId("job-status").textContent = "Reconnecting to the local server…";
      showProgress("Reconnecting…", "FieldTrack will continue checking for your result.");
      timer = setTimeout(() => poll(id), 5000);
    }
  }
  validate();
}

byId("tracker").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (button.disabled) return;
  busy = true;
  validate();
  formError();
  showProgress("Sending video…", hosting ? "Preparing a private upload." : "Uploading to the local server.");
  byId("run-metrics").hidden = true;
  byId("job-logs").hidden = false;
  writeLog("local-log", "Sending the video to FieldTrack.");
  writeLog("worker-log", "Waiting for a Kaggle job.");
  byId("worker-log-panel").hidden = backend.value === "local";
  const data = new FormData();
  data.set("video", file);
  data.set("mode", mode());
  data.set("backend", backend.value);
  data.set("prune", byId("prune").checked ? "true" : "false");
  if (mode() === "text") data.set("prompt", prompt.value.trim());
  else data.set("box", JSON.stringify(box));
  byId("job-status").textContent = "Sending video to the local server";
  try {
    const job = hosting ? await submitHosted() : await api("/api/jobs", { method: "POST", body: data });
    localStorage.setItem(jobKey, job.id);
    history.replaceState(null, "", `/?job=${job.id}`);
    render(job);
    poll(job.id);
  } catch (error) {
    busy = false;
    byId("job-status").textContent = "Upload could not be submitted";
    showProgress();
    writeLog("local-log", error.message);
    formError(error.message);
    validate();
  }
});

async function refreshConnection(initial = false) {
  const label = byId("connection");
  try {
    const config = await api(hosting ? hostedUrl("config") : "/api/config");
    configured = config.configured;
    hostedSession = config.session || null;
    localAvailable = Boolean(config.local && !config.local.error);
    byId("backend-field").hidden = !config.local;
    backend.options[0].disabled = !localAvailable;
    backend.options[1].disabled = !configured;
    if (initial || (backend.value === "local" && !localAvailable)) {
      backend.value = localAvailable ? "local" : "kaggle";
    }
    label.classList.toggle("ready", configured || localAvailable);
    label.lastElementChild.textContent = localAvailable
      ? config.local.warming ? "Local GPU warming up" : "Local GPU ready"
      : configured ? "Kaggle credentials set" : "GPU setup needed";
    byId("setup").hidden = hosting || configured || localAvailable;
    if (hosting) {
      byId("hosted-login").hidden = configured || !config.available;
      label.lastElementChild.textContent = configured ? "Kaggle connected" : config.available
        ? "Access code required" : "Hosted setup required";
      const setup = byId("setup");
      setup.hidden = configured;
      setup.textContent = config.available
        ? "Enter the FieldTrack access code above to run tracking."
        : `Tracking is unavailable until the site owner connects ${new Intl.ListFormat("en").format(config.missing || []) || "the hosted services"}.`;
    }
    if (localAvailable && config.local.warming) setTimeout(() => refreshConnection(), 3000);
  } catch {
    label.lastElementChild.textContent = "Local server unavailable";
  }
  validate();
}

async function start() {
  await refreshConnection(true);
  const requested = new URLSearchParams(window.location.search).get("job");
  const pattern = hosting ? /^[a-f0-9]{32}\.[a-f0-9]{64}$/ : /^[a-f0-9]{32}$/;
  const active = pattern.test(requested || "") ? requested : localStorage.getItem(jobKey);
  if (active && (!hosting || configured) && pattern.test(active)) {
    busy = true;
    poll(active);
  }
  validate();
}
byId("hosted-login").addEventListener("submit", async (event) => {
  event.preventDefault();
  const error = byId("login-error");
  error.hidden = true;
  try {
    await api(hostedUrl("login"), jsonPost({code: byId("access-code").value}));
    byId("access-code").value = "";
    await start();
  } catch (failure) {
    error.textContent = failure.message;
    error.hidden = false;
  }
});
start();
