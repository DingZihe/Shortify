// The whole interface: submit a source, poll the jobs, list the clips.
// No framework and no build step on purpose — this file is served as it is.

const POLL_MS = 2000;
const MB = 1024 * 1024;

const $ = (selector, root = document) => root.querySelector(selector);
const element = (tag, className) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  return node;
};

const labels = {
  queued: "queued",
  downloading: "downloading the source",
  probing: "reading the file",
  transcribing: "transcribing",
  selecting: "choosing moments",
  rendering: "rendering clips",
  finished: "done",
  failed: "failed",
  cancelled: "cancelled",
  interrupted: "interrupted",
};

const state = {
  config: {
    max_upload_mb: 2048,
    clip_min_seconds: 15,
    clip_max_seconds: 60,
    clips_per_job: 5,
  },
  file: null,
  jobs: [],
  cards: new Map(),
  timer: null,
  submitting: false,
};

// --- tiny api client ------------------------------------------------------

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const type = response.headers.get("content-type") || "";
  const body = type.includes("application/json") ? await response.json() : null;
  if (!response.ok) {
    const detail = body && body.detail;
    const message = Array.isArray(detail)
      ? detail.map((item) => item.msg || String(item)).join(", ")
      : detail || `HTTP ${response.status}`;
    throw new Error(message);
  }
  return body;
}

// --- formatting -----------------------------------------------------------

function clock(seconds) {
  const value = Math.max(0, Number(seconds) || 0);
  const minutes = Math.floor(value / 60);
  const rest = Math.floor(value % 60);
  return `${String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}`;
}

function megabytes(bytes) {
  return `${(bytes / MB).toFixed(bytes < 10 * MB ? 1 : 0)} MB`;
}

function when(iso) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function stageLabel(job) {
  if (job.status === "failed") return labels.failed;
  if (job.status === "cancelled") return labels.cancelled;
  if (job.status === "done") return "ready";
  return labels[job.stage] || job.stage || job.status;
}

// --- errors ---------------------------------------------------------------

function showError(message) {
  const box = $("#error");
  box.textContent = message;
  box.hidden = !message;
}

// --- submit ---------------------------------------------------------------

function chooseFile(file) {
  state.file = file;
  const drop = $("#drop");
  const label = $("#drop-label");
  if (!file) {
    drop.classList.remove("chosen");
    label.textContent = "Drop a video, or click to choose";
    return;
  }
  drop.classList.add("chosen");
  label.textContent = `${file.name} · ${megabytes(file.size)}`;
  $("#url").value = "";
}

async function submit(event) {
  event.preventDefault();
  if (state.submitting) return;
  showError("");

  const url = $("#url").value.trim();
  const topic = $("#topic").value.trim();
  const clips = $("#clips").value;
  const framing = $("#mode").value;
  if (!state.file && !url) {
    showError("Choose a file or paste a link first.");
    return;
  }
  if (state.file && state.file.size > state.config.max_upload_mb * MB) {
    showError(`That file is larger than the ${state.config.max_upload_mb} MB limit.`);
    return;
  }

  const button = $("#submit");
  state.submitting = true;
  button.disabled = true;
  button.textContent = "Uploading…";

  try {
    let job;
    if (state.file) {
      const form = new FormData();
      form.append("file", state.file, state.file.name);
      if (topic) form.append("topic", topic);
      if (clips) form.append("clips", clips);
      if (framing) form.append("mode", framing);
      job = await api("/api/jobs", { method: "POST", body: form });
    } else {
      const form = new FormData();
      form.append("url", url);
      if (topic) form.append("topic", topic);
      if (clips) form.append("clips", clips);
      if (framing) form.append("mode", framing);
      job = await api("/api/jobs", { method: "POST", body: form });
    }
    chooseFile(null);
    $("#url").value = "";
    $("#topic").value = "";
    $("#clips").value = "";
    $("#mode").value = "";
    refresh([job, ...state.jobs.filter((item) => item.id !== job.id)]);
    schedulePoll();
  } catch (error) {
    showError(error.message);
  } finally {
    state.submitting = false;
    button.disabled = false;
    button.textContent = "Clip it";
  }
}

// --- rendering ------------------------------------------------------------

function clipCard(job, clip, existing) {
  // Patched in place, never rebuilt: replacing the <video> element would stop
  // playback every time the job was polled.
  const wrapper = existing || element("div", "clip");
  wrapper.dataset.clip = String(clip.index);

  let video = $("video", wrapper);
  if (!video) {
    video = element("video");
    video.controls = true;
    video.preload = "metadata";
    video.playsInline = true;
    wrapper.prepend(video);
  }
  // The span is part of the URL: when a clip is trimmed the browser has to
  // fetch it again instead of playing the copy it cached.
  const source = `/api/jobs/${job.id}/clips/${clip.index}?v=${clip.start}-${clip.end}`;
  if (video.dataset.src !== source) {
    video.dataset.src = source;
    video.src = source;
    video.poster = `/api/jobs/${job.id}/clips/${clip.index}/cover?v=${clip.start}-${clip.end}`;
  }

  let title = $(".clip-title", wrapper);
  if (!title) {
    title = element("p", "clip-title");
    wrapper.append(title);
  }
  title.textContent = clip.title || `Clip ${clip.index}`;

  let meta = $(".clip-meta", wrapper);
  if (!meta) {
    meta = element("div", "clip-meta");
    wrapper.append(meta);
  }
  let length = $(".clip-length", meta);
  if (!length) {
    length = element("span", "clip-length");
    meta.append(length);
  }
  length.textContent = clock(clip.end - clip.start);

  let link = $("a", meta);
  if (!link) {
    link = element("a");
    meta.append(link);
  }
  link.href = `/api/jobs/${job.id}/clips/${clip.index}?download=1`;
  link.textContent = "download";

  let drop = $(".clip-remove", meta);
  if (!drop) {
    drop = element("button", "quiet clip-remove");
    drop.type = "button";
    drop.textContent = "remove";
    meta.append(drop);
    drop.addEventListener("click", async () => {
      if (!window.confirm("Remove this clip?")) return;
      drop.disabled = true;
      try {
        const result = await api(`/api/jobs/${job.id}/clips/${clip.index}`, {
          method: "DELETE",
        });
        showError("");
        refresh(state.jobs.map((item) => (item.id === job.id ? result.job : item)));
      } catch (error) {
        showError(error.message);
      } finally {
        drop.disabled = false;
      }
    });
  }

  let trim = $(".trim", wrapper);
  if (!trim) {
    trim = element("details", "trim");
    const summary = element("summary");
    summary.textContent = "trim";
    const row = element("div", "trim-row");
    const start = element("input", "trim-start");
    start.type = "number";
    start.step = "0.1";
    start.min = "0";
    start.setAttribute("aria-label", "Start in the source, seconds");
    const arrow = element("span", "trim-sep");
    arrow.textContent = "→";
    const end = element("input", "trim-end");
    end.type = "number";
    end.step = "0.1";
    end.min = "0";
    end.setAttribute("aria-label", "End in the source, seconds");
    const apply = element("button", "quiet trim-apply");
    apply.type = "button";
    apply.textContent = "apply";
    row.append(start, arrow, end, apply);
    trim.append(summary, row);
    wrapper.append(trim);
    apply.addEventListener("click", async () => {
      apply.disabled = true;
      try {
        const result = await api(`/api/jobs/${job.id}/clips/${clip.index}/trim`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ start: Number(start.value), end: Number(end.value) }),
        });
        showError("");
        refresh(state.jobs.map((item) => (item.id === job.id ? result.job : item)));
      } catch (error) {
        showError(error.message);
      } finally {
        apply.disabled = false;
      }
    });
  }
  // Only rewritten when the field is not being edited, so a poll never pulls
  // the numbers out from under someone typing them.
  const startInput = $(".trim-start", trim);
  const endInput = $(".trim-end", trim);
  if (document.activeElement !== startInput) startInput.value = String(clip.start);
  if (document.activeElement !== endInput) endInput.value = String(clip.end);

  return wrapper;
}

function card(job) {
  const template = $("#job-template").content.firstElementChild;
  const node = template.cloneNode(true);
  node.dataset.job = job.id;
  node.querySelector(".cancel").addEventListener("click", () => cancel(job.id));
  node.querySelector(".remove").addEventListener("click", () => remove(job.id));
  return node;
}

function paint(node, job) {
  const status = job.status;
  node.querySelector(".job-name").textContent = job.source || job.source_url || job.id;
  const topic = node.querySelector(".job-topic");
  topic.hidden = !job.topic;
  topic.textContent = job.topic ? `“${job.topic}”` : "";
  node.querySelector(".job-time").textContent = when(job.created_at);

  const badge = node.querySelector(".badge");
  badge.textContent = status;
  badge.dataset.state = status;

  const cancel = node.querySelector(".cancel");
  const remove = node.querySelector(".remove");
  const pack = node.querySelector(".package");
  const open = status === "queued" || status === "running";
  cancel.hidden = !open;
  remove.hidden = open;
  pack.hidden = !(status === "done" && (job.clips || []).length);
  pack.href = `/api/jobs/${job.id}/package`;

  const progress = Math.round(Math.max(0, Math.min(1, job.progress || 0)) * 100);
  const bar = node.querySelector(".bar");
  bar.setAttribute("aria-valuenow", String(progress));
  bar.setAttribute("aria-valuetext", stageLabel(job));
  node.querySelector(".bar-fill").style.width = `${progress}%`;
  node.querySelector(".job-stage").textContent =
    `${stageLabel(job)} · ${progress}%`;

  const error = node.querySelector(".job-error");
  error.hidden = !job.error;
  error.textContent = job.error || "";

  const clips = node.querySelector(".clips");
  const wanted = new Set((job.clips || []).map((clip) => String(clip.index)));
  for (const existing of [...clips.children]) {
    if (!wanted.has(existing.dataset.clip)) existing.remove();
  }
  for (const clip of job.clips || []) {
    const already = [...clips.children].find((item) => item.dataset.clip === String(clip.index));
    const painted = clipCard(job, clip, already || null);
    if (!already) clips.append(painted);
  }

  const log = node.querySelector(".log");
  log.hidden = !(job.log || []).length;
  const lines = node.querySelector(".log-lines");
  lines.replaceChildren(
    ...(job.log || []).map((line) => {
      const item = element("li");
      item.textContent = line.replace(/^\S+\s/, "");
      return item;
    })
  );
}

function refresh(jobs) {
  state.jobs = jobs;
  const container = $("#jobs");
  const empty = $("#empty");
  empty.hidden = jobs.length > 0;

  const seen = new Set();
  for (const job of jobs) {
    seen.add(job.id);
    let node = state.cards.get(job.id);
    if (!node) {
      node = card(job);
      state.cards.set(job.id, node);
    }
    paint(node, job);
    container.append(node);
  }
  for (const [id, node] of [...state.cards]) {
    if (!seen.has(id)) {
      node.remove();
      state.cards.delete(id);
    }
  }
}

// --- polling --------------------------------------------------------------

function openJobs() {
  return state.jobs.some((job) => job.status === "queued" || job.status === "running");
}

async function poll() {
  try {
    const detail = await Promise.all(
      state.jobs
        .filter((job) => job.status === "queued" || job.status === "running")
        .map((job) => api(`/api/jobs/${job.id}`))
    );
    if (detail.length) {
      const byId = new Map(detail.map((job) => [job.id, job]));
      refresh(state.jobs.map((job) => byId.get(job.id) || job));
    }
  } catch (error) {
    // A poll that fails is not worth a modal: the next one usually works.
    console.warn("poll failed:", error.message);
  } finally {
    schedulePoll();
  }
}

function schedulePoll() {
  clearTimeout(state.timer);
  const waiting = openJobs();
  const visible = document.visibilityState === "visible";
  state.timer = setTimeout(poll, waiting && visible ? POLL_MS : POLL_MS * 3);
}

// --- actions --------------------------------------------------------------

async function cancel(id) {
  try {
    await api(`/api/jobs/${id}`, { method: "DELETE" });
    schedulePoll();
  } catch (error) {
    showError(error.message);
  }
}

async function remove(id) {
  try {
    await api(`/api/jobs/${id}`, { method: "DELETE" });
    const node = state.cards.get(id);
    if (node) node.remove();
    state.cards.delete(id);
    refresh(state.jobs.filter((job) => job.id !== id));
  } catch (error) {
    showError(error.message);
  }
}

// --- wiring ---------------------------------------------------------------

function wire() {
  const drop = $("#drop");
  const input = $("#file");

  drop.addEventListener("click", () => input.click());
  drop.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      input.click();
    }
  });
  input.addEventListener("change", () => chooseFile(input.files[0] || null));

  for (const type of ["dragenter", "dragover"]) {
    drop.addEventListener(type, (event) => {
      event.preventDefault();
      drop.classList.add("over");
    });
  }
  for (const type of ["dragleave", "drop"]) {
    drop.addEventListener(type, (event) => {
      event.preventDefault();
      drop.classList.remove("over");
    });
  }
  drop.addEventListener("drop", (event) => {
    const file = event.dataTransfer?.files?.[0];
    if (file) chooseFile(file);
  });

  $("#url").addEventListener("input", () => {
    if ($("#url").value.trim() && state.file) chooseFile(null);
  });

  $("#form").addEventListener("submit", submit);
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") schedulePoll();
  });
}

async function boot() {
  wire();
  try {
    state.config = await api("/api/config");
    const engine = $("#engine");
    engine.textContent = state.config.transcriber
      ? `engine ready · ${state.config.transcriber}`
      : "engine ready · no speech recogniser";
    $("#limits").textContent =
      `up to ${state.config.max_upload_mb} MB · ` +
      `${state.config.clip_min_seconds}–${state.config.clip_max_seconds}s clips · ` +
      `${state.config.clips_per_job} per video`;
  } catch (error) {
    $("#engine").textContent = "engine unreachable";
    showError(`The API did not answer: ${error.message}`);
  }

  try {
    const list = await api("/api/jobs?limit=20");
    refresh(list.jobs || []);
  } catch (error) {
    showError(error.message);
  }
  schedulePoll();
}

boot();
