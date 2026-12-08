const $ = (selector) => document.querySelector(selector);
const LIBRARY_PROGRESS_PREFIX = "epub2audio.library.progress.v1";

const state = {
  jobId: null,
  job: null,
  chapters: [],
  details: new Map(),
  selected: new Set(),
  editing: null,
  editingBook: false,
  eventSource: null,
  pollTimer: null,
  selectionTimer: null,
  toastTimer: null,
  chaptersLoadedAt: 0,
  jobs: [],
  libraryBooks: [],
  libraryBookId: null,
  libraryBook: null,
  libraryTracks: [],
  libraryTrackIndex: -1,
  libraryResume: null,
  libraryRestoring: false,
  libraryProgressSavedAt: 0,
  jobQuery: "",
  jobStatus: "all",
  currentView: "conversion",
};

const STATUS_LABELS = {
  QUEUED: "排队中",
  PARSING: "解析中",
  AWAITING_REVIEW: "等待审阅",
  APPROVED: "已确认",
  SYNTHESIZING: "合成中",
  ASSEMBLING: "拼装校验",
  COMPLETED: "已完成",
  FAILED: "失败",
  CANCELLED: "已取消",
};

const LOCKED_JOB_STATUSES = new Set([
  "QUEUED",
  "PARSING",
  "SYNTHESIZING",
  "ASSEMBLING",
]);

const JOB_STATUS_FILTERS = {
  active: new Set(["QUEUED", "PARSING", "APPROVED", "SYNTHESIZING", "ASSEMBLING"]),
  review: new Set(["AWAITING_REVIEW"]),
  completed: new Set(["COMPLETED"]),
  failed: new Set(["FAILED", "CANCELLED"]),
};

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

function formatBytes(bytes) {
  const value = Number(bytes || 0);
  if (value < 1024) return `${value} B`;
  if (value < 1024 ** 2) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 ** 3) return `${(value / 1024 ** 2).toFixed(1)} MB`;
  return `${(value / 1024 ** 3).toFixed(2)} GB`;
}

function formatDuration(ms) {
  const seconds = Math.round(Number(ms || 0) / 1000);
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  return h ? `${h} 时 ${m} 分` : `${m} 分 ${s} 秒`;
}

function formatPlaybackTime(seconds) {
  const total = Math.max(0, Math.floor(Number(seconds || 0)));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h
    ? `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`
    : `${m}:${String(s).padStart(2, "0")}`;
}

function showToast(message, error = false) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.className = `toast${error ? " error" : ""}`;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => toast.classList.add("hidden"), 3600);
}

async function api(path, options = {}) {
  const response = await fetch(path, options);
  const contentType = response.headers.get("content-type") || "";
  const body = contentType.includes("application/json")
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    const message = typeof body === "object" ? body.detail || JSON.stringify(body) : body;
    throw new Error(message || `HTTP ${response.status}`);
  }
  return body;
}

function statusClass(status) {
  if (status === "COMPLETED") return "done";
  if (["FAILED", "CANCELLED"].includes(status)) return "error";
  if (["PARSING", "SYNTHESIZING", "ASSEMBLING", "QUEUED", "APPROVED"].includes(status)) return "running";
  return "";
}

function updateHash(jobId) {
  const next = jobId ? `#/job/${jobId}` : "#/";
  if (location.hash !== next) history.replaceState(null, "", next);
}

function stopWatching() {
  state.eventSource?.close();
  state.eventSource = null;
  clearInterval(state.pollTimer);
  state.pollTimer = null;
}

function jobTitle(job) {
  return job.book?.title || job.source_path?.split(/[\\/]/).pop() || job.job_id;
}

function renderJobList() {
  const jobs = state.jobs || [];
  const query = state.jobQuery.trim().toLocaleLowerCase("zh-CN");
  const statuses = JOB_STATUS_FILTERS[state.jobStatus];
  const visible = jobs.filter((job) => {
    if (statuses && !statuses.has(job.status)) return false;
    if (!query) return true;
    const searchable = [
      jobTitle(job),
      job.book?.author || "",
      job.job_id,
      STATUS_LABELS[job.status] || job.status || "",
    ].join(" ").toLocaleLowerCase("zh-CN");
    return searchable.includes(query);
  });
  const count = $("#jobCount");
  count.textContent = visible.length === jobs.length
    ? String(jobs.length)
    : `${visible.length}/${jobs.length}`;
  count.title = `显示 ${visible.length} 个，共 ${jobs.length} 个任务`;

  const list = $("#jobList");
  if (!jobs.length) {
    list.innerHTML = '<div class="empty-sidebar">还没有转换任务</div>';
    return;
  }
  if (!visible.length) {
    list.innerHTML = '<div class="empty-sidebar">没有匹配的任务，请调整搜索或筛选。</div>';
    return;
  }
  list.innerHTML = visible.map((job) => {
    const title = jobTitle(job);
    const active = job.job_id === state.jobId ? " active" : "";
    const status = STATUS_LABELS[job.status] || job.status || "未知";
    return `<button type="button" class="job-item${active}" data-job-id="${escapeHtml(job.job_id)}">
      <strong>${escapeHtml(title)}</strong>
      <small><span class="badge ${statusClass(job.status)}">${escapeHtml(status)}</span>${escapeHtml(job.job_id)}</small>
    </button>`;
  }).join("");
  list.querySelectorAll("[data-job-id]").forEach((button) => {
    button.addEventListener("click", () => loadJob(button.dataset.jobId));
  });
}

async function refreshJobs() {
  try {
    const data = await api("/api/jobs");
    state.jobs = data.jobs || [];
    renderJobList();
  } catch (error) {
    showToast(error.message, true);
  }
}

function libraryCoverUrl(book) {
  return `/api/library/${encodeURIComponent(book.id)}/cover${
    book.cover_sha256 ? `?v=${encodeURIComponent(book.cover_sha256)}` : ""
  }`;
}

function libraryTrackUrl(book, track) {
  return `/api/library/${encodeURIComponent(book.id)}/tracks/${encodeURIComponent(track.filename)}`;
}

function sortedLibraryTracks(book) {
  return [...(book.tracks || [])].sort((left, right) => {
    const leftTrack = left.track == null ? Number.MAX_SAFE_INTEGER : Number(left.track);
    const rightTrack = right.track == null ? Number.MAX_SAFE_INTEGER : Number(right.track);
    return leftTrack - rightTrack || String(left.filename).localeCompare(String(right.filename));
  });
}

function libraryTrackLabel(index, total) {
  return total ? `${index + 1}/${total}` : String(index + 1);
}

function renderLibrary() {
  const books = state.libraryBooks || [];
  const totalTracks = books.reduce((sum, book) => sum + Number(book.track_count || 0), 0);
  const totalBytes = books.reduce((sum, book) => sum + Number(book.total_size_bytes || 0), 0);
  $("#librarySummary").innerHTML = books.length
    ? `<span><strong>${books.length}</strong> 本有声书</span>
       <span><strong>${totalTracks}</strong> 个 MP3</span>
       <span>共 ${formatBytes(totalBytes)}</span>`
    : "";
  const grid = $("#libraryGrid");
  if (!books.length) {
    grid.innerHTML = '<div class="library-empty">图书库中还没有已合成的有声书。完成一次转换后会显示在这里。</div>';
    return;
  }
  grid.innerHTML = books.map((book) => {
    const chapterLabel = book.track_count === book.source_chapters
      ? `${book.track_count} 个 MP3`
      : `${book.track_count}/${book.source_chapters} 章`;
    return `<article class="library-card">
      <button class="library-cover" type="button" data-library-book="${escapeHtml(book.id)}" aria-label="打开《${escapeHtml(book.title)}》详情">
        <div class="cover-placeholder">E</div>
        <img src="${libraryCoverUrl(book)}" alt="${escapeHtml(book.title)}封面" loading="lazy" onerror="this.classList.add('hidden')" />
      </button>
      <div class="library-info">
        <h2>${escapeHtml(book.title)}</h2>
        <p class="library-author">${escapeHtml(book.author || "未知作者")}</p>
        <div class="library-meta">
          <span>${escapeHtml(chapterLabel)}</span>
          <span>${formatDuration(book.total_duration_ms)}</span>
          <span>${formatBytes(book.total_size_bytes)}</span>
        </div>
        <span class="library-folder">${escapeHtml(book.folder)}</span>
      </div>
    </article>`;
  }).join("");
  grid.querySelectorAll("[data-library-book]").forEach((button) => {
    button.addEventListener("click", () => loadLibraryBook(button.dataset.libraryBook, true));
  });
}

async function loadLibrary() {
  try {
    const data = await api("/api/library");
    state.libraryBooks = data.books || [];
    renderLibrary();
  } catch (error) {
    $("#libraryGrid").innerHTML = `<div class="library-empty">${escapeHtml(error.message)}</div>`;
    showToast(error.message, true);
  }
}

function libraryProgressKey(bookId) {
  return `${LIBRARY_PROGRESS_PREFIX}.${bookId}`;
}

function readLibraryProgress(bookId) {
  try {
    const value = JSON.parse(localStorage.getItem(libraryProgressKey(bookId)) || "null");
    if (!value || typeof value.filename !== "string") return null;
    if (!Number.isFinite(Number(value.currentTime))) return null;
    return value;
  } catch {
    return null;
  }
}

function writeLibraryProgress(bookId, value) {
  try {
    localStorage.setItem(libraryProgressKey(bookId), JSON.stringify(value));
  } catch {
    // Playback remains usable when browser storage is unavailable.
  }
}

function clearLibraryProgress(bookId) {
  try {
    localStorage.removeItem(libraryProgressKey(bookId));
  } catch {
    // Ignore unavailable browser storage.
  }
}

function updateLibraryPlayButton() {
  const button = $("#playAllButton");
  if (button) button.textContent = state.libraryResume ? "继续播放" : "从第一章播放";
}

function saveLibraryProgress({ force = false } = {}) {
  const audio = $("#libraryAudio");
  const track = state.libraryTracks[state.libraryTrackIndex];
  if (!state.libraryBook || !track || !audio.getAttribute("src") || state.libraryRestoring) return;
  const currentTime = Number(audio.currentTime);
  if (!Number.isFinite(currentTime) || currentTime < 0.5) return;
  const now = Date.now();
  if (!force && now - state.libraryProgressSavedAt < 2000) return;
  writeLibraryProgress(state.libraryBook.id, {
    filename: track.filename,
    trackIndex: state.libraryTrackIndex,
    currentTime,
    duration: Number.isFinite(audio.duration) ? audio.duration : null,
    title: track.title,
    updatedAt: new Date().toISOString(),
  });
  state.libraryProgressSavedAt = now;
}

function restoreLibraryProgress(book, tracks) {
  const saved = readLibraryProgress(book.id);
  const index = saved
    ? tracks.findIndex((track) => track.filename === saved.filename)
    : -1;
  const target = Number(saved?.currentTime || 0);
  if (index < 0 || !Number.isFinite(target) || target < 0.5) return false;
  const track = tracks[index];
  const audio = $("#libraryAudio");
  state.libraryTrackIndex = index;
  state.libraryResume = { index, currentTime: target };
  state.libraryRestoring = true;
  audio.addEventListener("loadedmetadata", () => {
    if (
      !state.libraryRestoring
      || state.libraryBook?.id !== book.id
      || state.libraryTrackIndex !== index
    ) return;
    const limit = Number.isFinite(audio.duration)
      ? Math.max(0, audio.duration - 0.25)
      : target;
    audio.currentTime = Math.min(target, limit);
    state.libraryRestoring = false;
    renderLibraryTrackState();
  }, { once: true });
  audio.src = libraryTrackUrl(book, track);
  audio.load();
  updateLibraryPlayButton();
  renderLibraryTrackState();
  return true;
}

function stopLibraryPlayback() {
  saveLibraryProgress({ force: true });
  const audio = $("#libraryAudio");
  if (!audio) return;
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  state.libraryTrackIndex = -1;
  state.libraryResume = null;
  state.libraryRestoring = false;
  updateLibraryPlayButton();
}

function renderLibraryTrackState() {
  const audio = $("#libraryAudio");
  const tracks = state.libraryTracks || [];
  const index = state.libraryTrackIndex;
  const track = tracks[index];
  if (track) {
    const label = libraryTrackLabel(index, tracks.length);
    $("#libraryNowPlaying").textContent = state.libraryResume?.index === index
      ? `继续播放 · ${label} ${track.title} · ${formatPlaybackTime(state.libraryResume.currentTime)}`
      : `${audio.paused ? "当前章节" : "正在播放"} · ${label} ${track.title}`;
  } else {
    $("#libraryNowPlaying").textContent = "选择章节开始播放";
  }
  $("#libraryChapterList").querySelectorAll("[data-play-track]").forEach((button) => {
    const active = Number(button.dataset.playTrack) === index;
    button.classList.toggle("active", active);
    if (active) button.setAttribute("aria-current", "true");
    else button.removeAttribute("aria-current");
    const action = button.querySelector(".chapter-action");
    if (action) action.textContent = active && !audio.paused ? "❚❚" : "▶";
  });
}

function playLibraryTrack(index) {
  const track = state.libraryTracks[index];
  if (!track || !state.libraryBook) return;
  state.libraryTrackIndex = index;
  state.libraryResume = null;
  state.libraryRestoring = false;
  updateLibraryPlayButton();
  const audio = $("#libraryAudio");
  audio.src = libraryTrackUrl(state.libraryBook, track);
  audio.play().catch((error) => {
    if (error.name !== "AbortError") showToast(`无法播放：${error.message}`, true);
  });
  renderLibraryTrackState();
}

function renderLibraryBook(book) {
  const tracks = sortedLibraryTracks(book);
  state.libraryTracks = tracks;
  state.libraryTrackIndex = -1;
  state.libraryResume = null;
  state.libraryRestoring = false;
  updateLibraryPlayButton();
  $("#libraryBookTitle").textContent = book.title;
  $("#libraryBookAuthor").textContent = book.author ? `作者：${book.author}` : "作者未知";
  const meta = [`${tracks.length} 个音频章节`];
  if (book.source_chapters && book.source_chapters !== tracks.length) {
    meta.push(`原书 ${book.source_chapters} 章`);
  }
  meta.push(
    formatDuration(book.total_duration_ms),
    formatBytes(book.total_size_bytes),
  );
  $("#libraryBookMeta").innerHTML = meta
    .map((item) => `<span class="meta-chip">${escapeHtml(item)}</span>`)
    .join("");
  $("#libraryBookCover").innerHTML = `
    <div class="cover-placeholder">E</div>
    <img src="${libraryCoverUrl(book)}" alt="${escapeHtml(book.title)}封面" onerror="this.classList.add('hidden')" />`;
  $("#libraryNowPlaying").textContent = "选择章节开始播放";
  $("#libraryAudio").removeAttribute("src");
  $("#libraryAudio").load();
  $("#playAllButton").disabled = !tracks.length;
  const list = $("#libraryChapterList");
  if (!tracks.length) {
    list.innerHTML = '<div class="library-empty">这本有声书没有可播放的 MP3 章节。</div>';
    return;
  }
  list.innerHTML = tracks.map((track, index) => `<button class="audiobook-chapter" type="button" data-play-track="${index}">
    <span class="chapter-index">${libraryTrackLabel(index, tracks.length)}</span>
    <span class="chapter-copy">
      <strong>${escapeHtml(track.title)}</strong>
      <small>${formatDuration(track.duration_ms)} · ${formatBytes(track.size_bytes)}</small>
    </span>
    <span class="chapter-action" aria-hidden="true">▶</span>
  </button>`).join("");
  list.querySelectorAll("[data-play-track]").forEach((button) => {
    button.addEventListener("click", () => playLibraryTrack(Number(button.dataset.playTrack)));
  });
  restoreLibraryProgress(book, tracks);
}

async function loadLibraryBook(bookId, pushHistory = false) {
  stopWatching();
  stopLibraryPlayback();
  state.currentView = "library-book";
  state.libraryBookId = bookId;
  if (pushHistory) {
    history.pushState(null, "", `#/library/${encodeURIComponent(bookId)}`);
  }
  document.body.classList.add("library-mode");
  $("#uploadView").classList.add("hidden");
  $("#jobView").classList.add("hidden");
  $("#libraryView").classList.add("hidden");
  $("#libraryBookView").classList.remove("hidden");
  setTopNav("library");
  $("#libraryBookTitle").textContent = "正在读取有声书…";
  $("#libraryBookAuthor").textContent = "";
  $("#libraryBookMeta").innerHTML = "";
  $("#libraryChapterList").innerHTML = '<div class="library-empty">正在读取章节…</div>';
  try {
    const data = await api("/api/library");
    state.libraryBooks = data.books || [];
    const book = state.libraryBooks.find((item) => item.id === bookId);
    if (!book) throw new Error("有声书不存在或已被移除");
    state.libraryBook = book;
    renderLibraryBook(book);
  } catch (error) {
    state.libraryBook = null;
    state.libraryTracks = [];
    $("#libraryBookTitle").textContent = "无法打开有声书";
    $("#libraryBookAuthor").textContent = error.message;
    $("#libraryChapterList").innerHTML = `<div class="library-empty">${escapeHtml(error.message)}</div>`;
    showToast(error.message, true);
  }
}

function showHome() {
  stopWatching();
  stopLibraryPlayback();
  state.currentView = "conversion";
  state.jobId = null;
  state.job = null;
  state.libraryBookId = null;
  state.libraryBook = null;
  state.libraryTracks = [];
  state.chapters = [];
  state.details.clear();
  state.selected.clear();
  state.result = null;
  state.editingBook = false;
  $("#bookEditor").classList.add("hidden");
  updateHash(null);
  document.body.classList.remove("library-mode");
  $("#uploadView").classList.remove("hidden");
  $("#jobView").classList.add("hidden");
  $("#libraryView").classList.add("hidden");
  $("#libraryBookView").classList.add("hidden");
  setTopNav("conversion");
  refreshJobs();
}

async function loadJob(jobId) {
  if (!jobId) return showHome();
  stopWatching();
  stopLibraryPlayback();
  state.currentView = "conversion";
  state.jobId = jobId;
  state.libraryBookId = null;
  state.libraryBook = null;
  state.libraryTracks = [];
  state.result = null;
  state.editingBook = false;
  $("#bookEditor").classList.add("hidden");
  updateHash(jobId);
  document.body.classList.remove("library-mode");
  $("#uploadView").classList.add("hidden");
  $("#jobView").classList.remove("hidden");
  $("#libraryView").classList.add("hidden");
  $("#libraryBookView").classList.add("hidden");
  setTopNav("conversion");
  $("#bookTitle").textContent = "正在加载任务…";
  $("#statusPill").textContent = "加载中";
  try {
    state.job = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
    hydrateSynthesisSettings();
    const loading = ["QUEUED", "PARSING"].includes(state.job.status);
    if (loading || ["SYNTHESIZING", "ASSEMBLING"].includes(state.job.status)) {
      watchJob();
    }
    if (state.job.book || ["AWAITING_REVIEW", "APPROVED", "FAILED", "CANCELLED", "SYNTHESIZING", "ASSEMBLING", "COMPLETED"].includes(state.job.status)) {
      await loadChapters();
    }
    if (state.job.status === "COMPLETED") {
      await loadResultIfReady();
    }
    render();
    refreshJobs();
  } catch (error) {
    showToast(error.message, true);
  }
}

function showLibrary() {
  stopWatching();
  stopLibraryPlayback();
  state.currentView = "library";
  state.libraryBookId = null;
  state.libraryBook = null;
  state.libraryTracks = [];
  if (location.hash !== "#/library") {
    history.replaceState(null, "", "#/library");
  }
  document.body.classList.add("library-mode");
  $("#uploadView").classList.add("hidden");
  $("#jobView").classList.add("hidden");
  $("#libraryView").classList.remove("hidden");
  $("#libraryBookView").classList.add("hidden");
  setTopNav("library");
  loadLibrary();
}

function setTopNav(view) {
  $("#conversionNavButton").classList.toggle("active", view === "conversion");
  $("#libraryNavButton").classList.toggle("active", view === "library");
}

function hydrateSynthesisSettings() {
  const job = state.job || {};
  if (job.provider && ["edge", "mock"].includes(job.provider)) {
    $("#providerSelect").value = job.provider;
  }
  if (job.voice) $("#voiceInput").value = job.voice;
  if (job.speed != null) $("#speedInput").value = job.speed;
  if (job.max_chars_per_segment != null) {
    $("#maxCharsInput").value = job.max_chars_per_segment;
  }
}

function watchJob() {
  stopWatching();
  try {
    const source = new EventSource(`/api/jobs/${encodeURIComponent(state.jobId)}/events`);
    state.eventSource = source;
    source.addEventListener("status", async (event) => {
      try {
        const next = JSON.parse(event.data);
        const previous = state.job || {};
        state.job = { ...previous, ...next, book: next.book || previous.book };
        if (
          !state.job.book?.title
          && !["QUEUED", "PARSING"].includes(state.job.status)
        ) {
          try {
            await refreshJobSnapshot();
          } catch (error) {
            console.warn("job snapshot unavailable", error.message);
          }
        }
        if (["AWAITING_REVIEW", "APPROVED"].includes(state.job.status) && !state.chapters.length) {
          await loadChapters();
        }
        if ((next.chapters_done || 0) !== (previous.chapters_done || 0)) {
          await loadChapters();
        }
        if (state.job.status === "COMPLETED" && previous.status !== "COMPLETED") {
          await loadChapters();
          await loadResultIfReady();
        }
        render();
        refreshJobs();
      } catch (error) {
        console.error(error);
      }
    });
    source.onerror = () => {
      source.close();
      state.eventSource = null;
      if (!state.pollTimer) {
        state.pollTimer = setInterval(async () => {
          if (!state.jobId) return;
          try {
            const previous = state.job || {};
            const next = await api(`/api/jobs/${encodeURIComponent(state.jobId)}`);
            state.job = next;
            if (next.status === "COMPLETED" && previous.status !== "COMPLETED") {
              await loadChapters();
              await loadResultIfReady();
            } else if ((next.chapters_done || 0) !== (previous.chapters_done || 0)) {
              await loadChapters();
            }
            render();
            if (["COMPLETED", "FAILED", "CANCELLED", "AWAITING_REVIEW", "APPROVED"].includes(state.job.status)) {
              stopWatching();
            }
          } catch {}
        }, 2500);
      }
    };
  } catch {
    state.pollTimer = setInterval(() => loadJob(state.jobId), 3000);
  }
}

async function loadChapters() {
  if (!state.jobId) return;
  try {
    const data = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/chapters`);
    state.chapters = data.chapters || [];
    state.selected = new Set(data.selection || state.chapters.filter((item) => item.selected).map((item) => item.chapter_id));
    state.chaptersLoadedAt = Date.now();
  } catch (error) {
    console.warn("chapters unavailable", error.message);
  }
}

async function refreshJobSnapshot() {
  if (!state.jobId) return null;
  const snapshot = await api(`/api/jobs/${encodeURIComponent(state.jobId)}`);
  state.job = {
    ...(state.job || {}),
    ...snapshot,
    book: snapshot.book || state.job?.book,
  };
  return state.job;
}

async function loadResultIfReady() {
  if (!state.jobId) return;
  try {
    state.result = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/result`);
  } catch (error) {
    state.result = null;
    if (!["COMPLETED", "ASSEMBLING"].includes(state.job?.status)) {
      showToast(error.message, true);
    }
  }
}

function renderTimeline(job) {
  const completed = new Set(job.phases_completed || []);
  const synthesizing = job.status === "SYNTHESIZING";
  const steps = [
    ["upload", "上传"],
    ["parsing", "解析"],
    ["review", "审阅"],
    ["synthesizing", "合成"],
    ["assembling", "拼装"],
    ["verifying", "校验"],
    ["completed", "交付"],
  ];
  let current = "upload";
  if (job.status === "PARSING") current = "parsing";
  else if (["AWAITING_REVIEW", "APPROVED"].includes(job.status)) current = "review";
  else if (job.status === "SYNTHESIZING") current = "synthesizing";
  else if (job.status === "ASSEMBLING") current = "verifying";
  else if (job.status === "COMPLETED") current = "completed";
  $("#timeline").innerHTML = steps.map(([key, label]) => {
    const done = (completed.has(key) && !(synthesizing && key === "synthesizing"))
      || (key === "upload" && job.status !== "FAILED");
    const active = key === current && !done;
    return `<div class="timeline-step ${done ? "done" : ""} ${active ? "active" : ""}">${label}</div>`;
  }).join("");
}

function renderHero() {
  const job = state.job || {};
  const book = job.book || {};
  $("#bookTitle").textContent = book.title || "正在解析图书信息…";
  $("#bookAuthor").textContent = book.author ? `作者：${book.author}` : "";
  const status = job.status || "QUEUED";
  $("#jobEyebrow").textContent = job.job_id ? `任务 ${job.job_id}` : "转换任务";
  const pill = $("#statusPill");
  pill.textContent = STATUS_LABELS[status] || status;
  pill.className = `status-pill ${statusClass(status)}`;
  const canEdit = Boolean(book.title) && !["QUEUED", "PARSING"].includes(status);
  $("#editBookButton").classList.toggle("hidden", !canEdit);
  const canDelete = Boolean(job.job_id) && !LOCKED_JOB_STATUSES.has(status);
  $("#deleteJobButton").classList.toggle("hidden", !canDelete);
  if (!canDelete) closeDeletePanel();
  if (!canEdit && state.editingBook) {
    state.editingBook = false;
    $("#bookEditor").classList.add("hidden");
  }
  const meta = [];
  if (book.chapters) meta.push(`<span class="meta-chip">${book.chapters} 章</span>`);
  if (job.chapters_selected != null) meta.push(`<span class="meta-chip">已选 ${job.chapters_selected} 章</span>`);
  if (book.language) meta.push(`<span class="meta-chip">${escapeHtml(book.language)}</span>`);
  if (job.voice) meta.push(`<span class="meta-chip">${escapeHtml(job.voice)}</span>`);
  $("#heroMeta").innerHTML = meta.join("");
  const cover = $("#coverWrap");
  const src = `/api/jobs/${encodeURIComponent(state.jobId)}/cover?v=${encodeURIComponent(job.updated_at || "")}`;
  cover.innerHTML = `<img src="${src}" alt="专辑封面" onerror="this.parentElement.innerHTML='<div class=&quot;cover-placeholder&quot;>E</div>'" />`;
  $("#phaseMessage").textContent = job.message || "任务已创建";
  const progress = Math.max(0, Math.min(100, Number(job.progress || 0)));
  $("#progressText").textContent = `${progress}%`;
  $("#progressFill").style.width = `${progress}%`;
  renderTimeline(job);
  const error = job.last_error || "";
  const resumable = ["FAILED", "CANCELLED"].includes(status);
  $("#errorBanner").classList.toggle("hidden", !error && !resumable);
  if (error || resumable) {
    const message = error || (status === "CANCELLED" ? "任务已取消，已完成片段会保留。" : "任务未完成。");
    $("#errorBanner").innerHTML = `<div>${escapeHtml(message)}</div>${resumable ? '<button class="button ghost" id="resumeButton" type="button">从检查点继续</button>' : ""}`;
    const resume = $("#resumeButton");
    if (resume) {
      resume.onclick = async () => {
        resume.disabled = true;
        try {
          await api(`/api/jobs/${encodeURIComponent(state.jobId)}/resume`, { method: "POST" });
          showToast("已从检查点继续");
          watchJob();
        } catch (error) {
          showToast(error.message, true);
          resume.disabled = false;
        }
      };
    }
  }
}

function renderProcessing() {
  const job = state.job || {};
  const active = ["SYNTHESIZING", "ASSEMBLING"].includes(job.status);
  $("#processingPanel").classList.toggle("hidden", !active);
  if (!active) return;
  $("#processingMetrics").innerHTML = [
    ["已选章节", job.chapters_selected || 0],
    ["完成章节", `${job.chapters_done || 0}/${job.chapters_selected || 0}`],
    ["完成片段", `${job.segments_done || 0}/${job.segments_total || 0}`],
    ["已处理字符", Number(job.chars_processed || 0).toLocaleString("zh-CN")],
  ].map(([label, value]) => `<div class="metric"><strong>${escapeHtml(value)}</strong><span>${label}</span></div>`).join("");
  $("#cancelButton").onclick = async () => {
    try {
      await api(`/api/jobs/${encodeURIComponent(state.jobId)}/cancel`, { method: "POST" });
      showToast("已请求取消，当前片段完成后停止");
    } catch (error) {
      showToast(error.message, true);
    }
  };
}

function chapterMp3Html(chapter) {
  const mp3 = chapter.mp3;
  if (!mp3) return "";
  const verified = (state.result?.chapters || []).find((item) => item.track === chapter.track);
  const warning = mp3.size_warning || verified?.size_warning;
  const statusBadge = verified
    ? (warning
      ? '<span class="badge changed">体积异常</span>'
      : '<span class="badge approved">体积正常</span>')
    : "";
  const chapterId = encodeURIComponent(chapter.chapter_id);
  const base = `/api/jobs/${encodeURIComponent(state.jobId)}/chapters/${chapterId}`;
  return `<div class="chapter-mp3">
    <div class="mp3-summary">
      <span class="mp3-file">${escapeHtml(mp3.file)}</span>
      <span class="mp3-stats">${formatDuration(mp3.duration_ms)} · ${formatBytes(mp3.size_bytes)}</span>
      ${statusBadge}
    </div>
    ${warning ? `<div class="mp3-warning">${escapeHtml(warning)}</div>` : ""}
    <div class="mp3-controls">
      <audio controls preload="none" src="${base}/audio"></audio>
      <a class="button ghost small" href="${base}/download" download>下载 MP3</a>
    </div>
  </div>`;
}

function renderChapters() {
  const visible = ["AWAITING_REVIEW", "APPROVED", "FAILED", "CANCELLED", "SYNTHESIZING", "ASSEMBLING", "COMPLETED"].includes(state.job?.status)
    || state.chapters.length > 0;
  $("#reviewPanel").classList.toggle("hidden", !visible);
  if (!visible) return;
  const completed = state.job?.status === "COMPLETED";
  $("#reviewHeading").classList.toggle("hidden", completed);
  $("#synthesisCard").classList.toggle("hidden", completed);
  const list = $("#chapterList");
  if (!state.chapters.length) {
    list.innerHTML = '<p class="muted">正在读取章节…</p>';
    return;
  }
  list.innerHTML = state.chapters.map((chapter) => {
    const selected = state.selected.has(chapter.chapter_id);
    const editing = state.editing === chapter.chapter_id;
    const checkLabel = completed
      ? (selected ? "已选择用于合成" : "未选择用于合成")
      : "选择章节";
    return `<article class="chapter-row">
      <div class="chapter-main">
        <input class="chapter-check" type="checkbox" data-select="${escapeHtml(chapter.chapter_id)}" ${selected ? "checked" : ""} ${completed ? "disabled" : ""} aria-label="${checkLabel}" />
        <div>
          <div class="chapter-title-line">
            <span class="track-chip">${String(chapter.track).padStart(2, "0")}/${chapter.total}</span>
            <strong>${escapeHtml(chapter.title)}</strong>
          </div>
          <div class="chapter-preview">
            <div class="preview-line"><span>开头</span><span>${escapeHtml(chapter.preview_start || "（无内容）")}</span></div>
            <div class="preview-line"><span>结尾</span><span>${escapeHtml(chapter.preview_end || "（无内容）")}</span></div>
          </div>
        </div>
        <div class="chapter-side">
          <span class="chapter-stats">${chapter.char_count.toLocaleString("zh-CN")} 字 · 过滤 ${chapter.removed_notes} 条</span>
          <button class="text-button" data-edit="${escapeHtml(chapter.chapter_id)}" type="button">${completed ? (editing ? "收起" : "查看") : (editing ? "收起" : "查看 / 编辑")}</button>
        </div>
      </div>
      ${chapterMp3Html(chapter)}
      ${editing ? '<div class="chapter-editor" data-editor-wrap></div>' : ""}
    </article>`;
  }).join("");
  if (!completed) {
    list.querySelectorAll("[data-select]").forEach((checkbox) => {
      checkbox.addEventListener("change", () => {
        if (checkbox.checked) state.selected.add(checkbox.dataset.select);
        else state.selected.delete(checkbox.dataset.select);
        scheduleSelectionSave();
        renderSelectionState();
      });
    });
  }
  list.querySelectorAll("[data-edit]").forEach((button) => {
    button.addEventListener("click", () => toggleEditor(button.dataset.edit));
  });
  if (state.editing) mountEditor(state.editing);
  renderSelectionState();
}

function renderSelectionState() {
  const total = state.chapters.length;
  const count = state.selected.size;
  $("#selectionCount").textContent = `${count} / ${total} 章`;
  const completed = state.job?.status === "COMPLETED";
  $("#selectAllButton").classList.toggle("hidden", completed);
  $("#selectNoneButton").classList.toggle("hidden", completed);
  const hint = completed
    ? "专辑已生成，可在章节列表中试听、单章下载或下载整张专辑"
    : !count
      ? "至少选择一章"
      : `将合成 ${count} 章；点击“生成有声书”即确认当前选择`;
  $("#approvalHint").textContent = hint;
  $("#synthesizeButton").disabled = completed || !count || ["SYNTHESIZING", "ASSEMBLING"].includes(state.job?.status);
}

async function toggleEditor(chapterId) {
  if (state.editing === chapterId) {
    state.editing = null;
    renderChapters();
    return;
  }
  state.editing = chapterId;
  try {
    if (!state.details.has(chapterId)) {
      state.details.set(chapterId, await api(`/api/jobs/${encodeURIComponent(state.jobId)}/chapters/${chapterId}`));
    }
    renderChapters();
  } catch (error) {
    state.editing = null;
    showToast(error.message, true);
  }
}

function mountEditor(chapterId) {
  const wrap = $("[data-editor-wrap]");
  const detail = state.details.get(chapterId);
  if (!wrap || !detail) return;
  const readOnly = state.job?.status === "COMPLETED";
  wrap.innerHTML = `<label class="editor-title-field">
      <span>章节名称</span>
      <input data-edit-title type="text" maxlength="300" value="${escapeHtml(detail.title)}" ${readOnly ? "readonly" : ""} />
    </label>
    <textarea aria-label="章节正文" ${readOnly ? "readonly" : ""}>${escapeHtml(detail.text)}</textarea>
    <div class="editor-actions">
      <span class="muted" data-live-count></span>
      <div>
        <button class="button ghost" type="button" data-cancel-edit>${readOnly ? "关闭" : "取消"}</button>
        ${readOnly ? "" : '<button class="button primary" type="button" data-save-edit>保存章节</button>'}
      </div>
    </div>`;
  const titleInput = wrap.querySelector("[data-edit-title]");
  const textarea = wrap.querySelector("textarea");
  const updateCount = () => {
    const count = [...textarea.value].filter((char) => !/\s/.test(char)).length;
    wrap.querySelector("[data-live-count]").textContent = `${count.toLocaleString("zh-CN")} 字（不计空白）`;
  };
  textarea.addEventListener("input", updateCount);
  updateCount();
  wrap.querySelector("[data-cancel-edit]").onclick = () => {
    state.editing = null;
    renderChapters();
  };
  if (readOnly) return;
  wrap.querySelector("[data-save-edit]").onclick = async () => {
    const title = titleInput.value.trim();
    if (!title) {
      titleInput.focus();
      return showToast("章节名称不能为空", true);
    }
    try {
      const updated = await api(
        `/api/jobs/${encodeURIComponent(state.jobId)}/chapters/${chapterId}`,
        {
          method: "PUT",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            text: textarea.value,
            title,
            base_sha256: detail.base_sha256,
          }),
        }
      );
      state.details.set(chapterId, updated);
      state.editing = null;
      await loadChapters();
      renderChapters();
      showToast("章节已保存");
    } catch (error) {
      showToast(error.message, true);
    }
  };
}

function scheduleSelectionSave() {
  if (state.job?.status === "COMPLETED") return;
  clearTimeout(state.selectionTimer);
  state.selectionTimer = setTimeout(async () => {
    try {
      await api(`/api/jobs/${encodeURIComponent(state.jobId)}/selection`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ chapter_ids: [...state.selected] }),
      });
      state.chapters.forEach((item) => { item.selected = state.selected.has(item.chapter_id); });
    } catch (error) {
      showToast(error.message, true);
    }
  }, 350);
}

function renderDeliverySummary() {
  const active = state.job?.status === "COMPLETED";
  const summary = $("#deliverySummary");
  summary.classList.toggle("hidden", !active || !state.result);
  if (!active || !state.result) return;
  const result = state.result;
  const errors = result.errors || [];
  const warnings = result.warnings || [];
  const partial = Boolean(result.partial);
  const selectedCount = state.job?.chapters_selected || state.chapters.length;
  const totalCount = state.job?.book?.chapters || state.job?.chapters_total || selectedCount;
  summary.innerHTML = `
    <div class="delivery-hero">
      <div class="delivery-copy">
        <div class="eyebrow">专辑交付</div>
        <h2>${escapeHtml(result.album || state.job?.book?.title || "")}</h2>
        <p class="book-author">${escapeHtml(result.author || "作者未知")} · ${partial ? `部分转换 ${result.track_count}/${totalCount} 章` : `${result.track_count} 章完整专辑`}</p>
        <div class="hero-meta">
          <span class="meta-chip">${result.track_count} 个 MP3</span>
          <span class="meta-chip">${formatDuration(result.total_duration_ms)}</span>
          <span class="meta-chip">${formatBytes(result.total_bytes)}</span>
          <span class="meta-chip">ID3v2.3 · APIC</span>
        </div>
        <div class="result-actions">
          <a class="button primary" href="/api/jobs/${encodeURIComponent(state.jobId)}/download">下载整张专辑 ZIP</a>
          <button class="button ghost" type="button" onclick="window.location.reload()">刷新校验</button>
        </div>
        ${warnings.length ? `<div class="result-warnings"><strong>警告</strong><br>${warnings.map(escapeHtml).join("<br>")}</div>` : ""}
        ${errors.length ? `<div class="result-errors"><strong>错误</strong><br>${errors.map(escapeHtml).join("<br>")}</div>` : ""}
      </div>
    </div>`;
}

function renderReviewFooter() {
  $("#selectAllButton").onclick = () => {
    if (state.job?.status === "COMPLETED") return;
    state.selected = new Set(state.chapters.map((item) => item.chapter_id));
    renderChapters();
    scheduleSelectionSave();
  };
  $("#selectNoneButton").onclick = () => {
    if (state.job?.status === "COMPLETED") return;
    state.selected.clear();
    renderChapters();
    scheduleSelectionSave();
  };
  $("#synthesizeButton").onclick = async () => {
    if (state.editing) return showToast("请先保存或取消当前章节编辑", true);
    const maxChars = Number($("#maxCharsInput").value);
    if (maxChars < 1 || maxChars > 1000) return showToast("单批上限必须在 1..1000 之间", true);
    $("#synthesizeButton").disabled = true;
    try {
      await api(`/api/jobs/${encodeURIComponent(state.jobId)}/synthesize`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          provider: $("#providerSelect").value,
          voice: $("#voiceInput").value.trim(),
          speed: Number($("#speedInput").value),
          max_chars_per_segment: maxChars,
          chapter_ids: [...state.selected],
        }),
      });
      showToast("已开始合成，长章节会自动分批处理");
      watchJob();
      state.job.status = "SYNTHESIZING";
      render();
    } catch (error) {
      showToast(error.message, true);
      $("#synthesizeButton").disabled = false;
    }
  };
}

function render() {
  renderHero();
  renderProcessing();
  renderDeliverySummary();
  renderChapters();
  renderReviewFooter();
}

function closeBookEditor() {
  state.editingBook = false;
  $("#bookEditor").classList.add("hidden");
}

function closeDeletePanel() {
  $("#deletePanel").classList.add("hidden");
}

function openDeletePanel() {
  if (!state.jobId || !state.job) return;
  const book = state.job.book || {};
  $("#deleteJobId").textContent = state.jobId;
  $("#deleteBookFolder").textContent = book.book_folder || "（尚未生成）";
  $("#deletePanel").classList.remove("hidden");
  $("#cancelDeleteJob").focus();
}

function bindDeleteJob() {
  $("#deleteJobButton").onclick = openDeletePanel;
  $("#cancelDeleteJob").onclick = closeDeletePanel;
  $("#confirmDeleteJob").onclick = async () => {
    const jobId = state.jobId;
    if (!jobId) return;
    const button = $("#confirmDeleteJob");
    button.disabled = true;
    try {
      await api(`/api/jobs/${encodeURIComponent(jobId)}`, { method: "DELETE" });
      closeDeletePanel();
      if (state.jobId === jobId) showHome();
      else refreshJobs();
      showToast("任务数据已删除，图书和已生成 MP3 保留");
    } catch (error) {
      showToast(error.message, true);
    } finally {
      button.disabled = false;
    }
  };
}

function bindBookEditor() {
  $("#editBookButton").onclick = () => {
    const book = state.job?.book || {};
    state.editingBook = true;
    $("#bookTitleInput").value = book.title || "";
    $("#bookAuthorInput").value = book.author || "";
    $("#bookEditor").classList.remove("hidden");
    $("#bookTitleInput").focus();
  };
  $("#cancelBookEdit").onclick = closeBookEditor;
  $("#bookEditor").addEventListener("submit", async (event) => {
    event.preventDefault();
    const title = $("#bookTitleInput").value.trim();
    const author = $("#bookAuthorInput").value.trim();
    if (!title) return showToast("有声书名称不能为空", true);
    const saveButton = $("#saveBookEdit");
    saveButton.disabled = true;
    try {
      const data = await api(`/api/jobs/${encodeURIComponent(state.jobId)}/book`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title, author }),
      });
      state.job = await api(`/api/jobs/${encodeURIComponent(state.jobId)}`);
      state.result = null;
      state.details.clear();
      closeBookEditor();
      await loadChapters();
      if (state.job.status === "COMPLETED") {
        await loadResultIfReady();
      }
      render();
      refreshJobs();
      showToast(
        data.updated_mp3
          ? `图书信息已更新，并同步 ${data.updated_mp3} 个 MP3`
          : "图书信息已更新"
      );
    } catch (error) {
      showToast(error.message, true);
    } finally {
      saveButton.disabled = false;
    }
  });
}

async function uploadFile(file) {
  if (!file) return;
  if (!file.name.toLowerCase().endsWith(".epub")) {
    showToast("请选择 .epub 文件", true);
    return;
  }
  $("#uploadOverlay").classList.remove("hidden");
  $("#uploadProgress").style.width = "0%";
  $("#uploadPercent").textContent = "0%";
  const form = new FormData();
  form.append("file", file);
  const request = new XMLHttpRequest();
  request.open("POST", "/api/jobs");
  request.upload.onprogress = (event) => {
    if (!event.lengthComputable) return;
    const percent = Math.round(event.loaded / event.total * 100);
    $("#uploadProgress").style.width = `${percent}%`;
    $("#uploadPercent").textContent = `${percent}%`;
  };
  request.onload = () => {
    $("#uploadOverlay").classList.add("hidden");
    try {
      const body = JSON.parse(request.responseText || "{}");
      if (request.status >= 400) throw new Error(body.detail || "上传失败");
      state.jobId = body.job_id;
      loadJob(body.job_id);
      refreshJobs();
    } catch (error) {
      showToast(error.message, true);
    }
  };
  request.onerror = () => {
    $("#uploadOverlay").classList.add("hidden");
    showToast("上传失败，请检查服务是否运行", true);
  };
  request.send(form);
}

function bindUpload() {
  const zone = $("#dropZone");
  const input = $("#fileInput");
  zone.addEventListener("click", () => input.click());
  input.addEventListener("change", () => uploadFile(input.files[0]));
  ["dragenter", "dragover"].forEach((name) => zone.addEventListener(name, (event) => {
    event.preventDefault();
    zone.classList.add("dragging");
  }));
  ["dragleave", "drop"].forEach((name) => zone.addEventListener(name, (event) => {
    event.preventDefault();
    zone.classList.remove("dragging");
  }));
  zone.addEventListener("drop", (event) => uploadFile(event.dataTransfer.files[0]));
}

function playFromLibraryStart() {
  if (!state.libraryResume) {
    playLibraryTrack(0);
    return;
  }
  const audio = $("#libraryAudio");
  if (audio.getAttribute("src")) {
    audio.play().catch((error) => {
      if (error.name !== "AbortError") showToast(`无法播放：${error.message}`, true);
    });
    return;
  }
  playLibraryTrack(state.libraryResume.index);
}

function bindLibrary() {
  $("#libraryBackButton").onclick = showLibrary;
  $("#playAllButton").onclick = playFromLibraryStart;
  const audio = $("#libraryAudio");
  audio.addEventListener("play", () => {
    state.libraryResume = null;
    updateLibraryPlayButton();
    renderLibraryTrackState();
  });
  audio.addEventListener("pause", () => {
    saveLibraryProgress({ force: true });
    if (
      !audio.ended
      && audio.currentTime > 0.5
      && state.libraryBook
      && state.libraryTrackIndex >= 0
      && audio.getAttribute("src")
    ) {
      state.libraryResume = {
        index: state.libraryTrackIndex,
        currentTime: audio.currentTime,
      };
      updateLibraryPlayButton();
    }
    renderLibraryTrackState();
  });
  audio.addEventListener("timeupdate", () => saveLibraryProgress());
  audio.addEventListener("seeked", () => {
    saveLibraryProgress({ force: true });
    if (audio.paused && audio.currentTime > 0.5 && state.libraryTrackIndex >= 0) {
      state.libraryResume = {
        index: state.libraryTrackIndex,
        currentTime: audio.currentTime,
      };
      updateLibraryPlayButton();
      renderLibraryTrackState();
    }
  });
  audio.addEventListener("ended", () => {
    const next = state.libraryTrackIndex + 1;
    if (next < state.libraryTracks.length) {
      playLibraryTrack(next);
    } else {
      if (state.libraryBook) clearLibraryProgress(state.libraryBook.id);
      state.libraryTrackIndex = -1;
      state.libraryResume = null;
      updateLibraryPlayButton();
      $("#libraryNowPlaying").textContent = "全部章节播放完毕";
      $("#libraryChapterList").querySelectorAll("[data-play-track]").forEach((button) => {
        button.classList.remove("active");
        button.removeAttribute("aria-current");
        const action = button.querySelector(".chapter-action");
        if (action) action.textContent = "▶";
      });
    }
  });
  window.addEventListener("beforeunload", () => saveLibraryProgress({ force: true }));
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden") saveLibraryProgress({ force: true });
  });
}

function routeFromHash() {
  const libraryBookMatch = location.hash.match(/^#\/library\/([^/]+)$/);
  if (libraryBookMatch) {
    loadLibraryBook(decodeURIComponent(libraryBookMatch[1]));
    return;
  }
  if (location.hash === "#/library") {
    showLibrary();
    return;
  }
  const match = location.hash.match(/^#\/job\/([^/]+)$/);
  if (match) loadJob(decodeURIComponent(match[1]));
  else showHome();
}

function bindJobFilters() {
  $("#jobSearchInput").addEventListener("input", (event) => {
    state.jobQuery = event.target.value;
    renderJobList();
  });
  $("#jobStatusFilter").addEventListener("change", (event) => {
    state.jobStatus = event.target.value;
    renderJobList();
  });
}

function init() {
  bindUpload();
  bindBookEditor();
  bindDeleteJob();
  bindJobFilters();
  bindLibrary();
  $("#brandButton").onclick = showHome;
  $("#conversionNavButton").onclick = () => {
    if (state.currentView === "conversion") return;
    if (state.jobId) loadJob(state.jobId);
    else showHome();
  };
  $("#libraryNavButton").onclick = () => {
    if (state.currentView !== "library") showLibrary();
  };
  $("#refreshButton").onclick = () => {
    if (state.currentView === "library-book") {
      loadLibraryBook(state.libraryBookId);
      return;
    }
    if (state.currentView === "library") {
      loadLibrary();
      return;
    }
    refreshJobs();
    if (state.jobId) loadJob(state.jobId);
  };
  window.addEventListener("hashchange", routeFromHash);
  window.addEventListener("popstate", routeFromHash);
  refreshJobs();
  setTopNav("conversion");
  if (location.hash) routeFromHash();
}

init();
