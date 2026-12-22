/* dsh-pet-web — a small LAN web pet.
 *
 * The host side keeps the persona, memory and action markers.  This file is
 * deliberately plain ES modules: no build step, no framework, no CDN.
 */

const els = {
  app: document.getElementById("app"),
  stage: document.getElementById("stage"),
  ocean: document.getElementById("ocean"),
  wallpaperLayer: document.getElementById("wallpaperLayer"),
  wallpaperImage: document.getElementById("wallpaperImage"),
  wallpaperFrame: document.getElementById("wallpaperFrame"),
  wallpaperLottery: document.getElementById("wallpaperLottery"),
  wallpaperLotteryTitle: document.getElementById("wallpaperLotteryTitle"),
  wallpaperLotteryGrid: document.getElementById("wallpaperLotteryGrid"),
  wallpaperLotteryResult: document.getElementById("wallpaperLotteryResult"),
  pet: document.getElementById("pet"),
  petMedia: document.getElementById("petMedia"),
  petLoading: document.getElementById("petLoading"),
  petError: document.getElementById("petError"),
  videoA: document.getElementById("videoA"),
  videoB: document.getElementById("videoB"),
  bubble: document.getElementById("bubble"),
  bubbleMeme: document.getElementById("bubbleMeme"),
  bubbleText: document.getElementById("bubbleText"),
  bubbleSpeak: document.getElementById("bubbleSpeak"),
  scheduleNotebook: document.getElementById("scheduleNotebook"),
  notebookTab: document.getElementById("notebookTab"),
  notebookDate: document.getElementById("notebookDate"),
  notebookScroll: document.getElementById("notebookScroll"),
  notebookList: document.getElementById("notebookList"),
  notebookFoot: document.getElementById("notebookFoot"),
  bubbles: document.getElementById("bubbles"),
  petName: document.getElementById("petName"),
  appName: document.getElementById("appName"),
  status: document.getElementById("status"),
  statusText: document.getElementById("statusText"),
  soundBtn: document.getElementById("soundBtn"),
  soundIcon: document.getElementById("soundIcon"),
  chatPanel: document.getElementById("chatPanel"),
  chatList: document.getElementById("chatList"),
  chatEmpty: document.getElementById("chatEmpty"),
  chatMeta: document.getElementById("chatMeta"),
  clearBtn: document.getElementById("clearBtn"),
  closeChatBtn: document.getElementById("closeChatBtn"),
  historyBtn: document.getElementById("historyBtn"),
  scheduleBtn: document.getElementById("scheduleBtn"),
  debugBtn: document.getElementById("debugBtn"),
  debugViewer: document.getElementById("debugViewer"),
  debugViewerBackdrop: document.getElementById("debugViewerBackdrop"),
  debugClose: document.getElementById("debugClose"),
  debugBrowseSchedule: document.getElementById("debugBrowseSchedule"),
  debugRandomAction: document.getElementById("debugRandomAction"),
  debugMusic: document.getElementById("debugMusic"),
  debugVideo: document.getElementById("debugVideo"),
  debugWallpaper: document.getElementById("debugWallpaper"),
  debugRefreshWallpaper: document.getElementById("debugRefreshWallpaper"),
  debugOpenWindow: document.getElementById("debugOpenWindow"),
  debugWindowApp: document.getElementById("debugWindowApp"),
  debugRefreshStatic: document.getElementById("debugRefreshStatic"),
  headWindow: document.getElementById("headWindow"),
  headWindowTitle: document.getElementById("headWindowTitle"),
  headWindowBody: document.getElementById("headWindowBody"),
  headWindowClose: document.getElementById("headWindowClose"),
  headWindowExternal: document.getElementById("headWindowExternal"),
  scheduleViewer: document.getElementById("scheduleViewer"),
  scheduleViewerBackdrop: document.getElementById("scheduleViewerBackdrop"),
  scheduleViewerClose: document.getElementById("scheduleViewerClose"),
  scheduleViewerTabs: document.getElementById("scheduleViewerTabs"),
  scheduleViewerMeta: document.getElementById("scheduleViewerMeta"),
  scheduleViewerDate: document.getElementById("scheduleViewerDate"),
  scheduleViewerList: document.getElementById("scheduleViewerList"),
  chatForm: document.getElementById("chatForm"),
  chatInput: document.getElementById("chatInput"),
  sendBtn: document.getElementById("sendBtn"),
  micBtn: document.getElementById("micBtn"),
  micFile: document.getElementById("micFile"),
  actionBtn: document.getElementById("actionBtn"),
  whisperBtn: document.getElementById("whisperBtn"),
  toast: document.getElementById("toast"),
  memeViewer: document.getElementById("memeViewer"),
  memeViewerImg: document.getElementById("memeViewerImg"),
  memeViewerClose: document.getElementById("memeViewerClose"),
  boot: document.getElementById("boot"),
  bootText: document.getElementById("bootText"),
};

const SILENT_WAV =
  "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YQAAAAA=";

const prefersReducedMotion = Boolean(
  window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches
);

function safeGet(key) {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}

function safeSet(key, value) {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* private mode / disabled storage: ignore */
  }
}

function makeId() {
  const values = new Uint32Array(4);
  try {
    crypto.getRandomValues(values);
    return "c-" + Array.from(values, (n) => n.toString(36)).join("");
  } catch {
    return "c-" + Math.random().toString(36).slice(2) + Date.now().toString(36);
  }
}

function getClientId() {
  let id = safeGet("petweb.client");
  if (!id) {
    id = makeId();
    safeSet("petweb.client", id);
  }
  return id;
}

const CLIENT_ID = getClientId();

const WALLPAPER_SUCCESS_ACTIONS = [
  "点击回应-开心跃动",
  "点击回应-挠痒咯咯笑",
  "点击回应-元气挥手",
];

const state = {
  boot: null,
  anim: null,
  formats: new Set(),
  messages: [],
  lastMessageId: 0,
  serverChatCount: null,
  serverChatMaxId: null,
  chatClearSeq: null,
  seenBubbleId: null,
  chatOpen: false,
  sending: false,
  whispering: false,
  localBusy: false,
  busy: false,
  offline: false,
  llmAvailable: false,
  voiceEnabled: false,
  voiceWhisperEnabled: false,
  voiceName: "",
  voiceVolume: 0.95,
  asrEnabled: false,
  asrAvailable: false,
  asrMaxSeconds: 30,
  micRecording: false,
  micTranscribing: false,
  micFallbackHintShown: false,
  soundEnabled: safeGet("petweb.sound") !== "0",
  soundUnlocked: false,
  nightActive: false,
  nightMuted: false,
  sleeping: false,
  seenAnimationId: null,
  seenWindowId: null,
  headWindowOpen: false,
  headWindowCommand: null,
  headWindowApp: null,
  headWindowPaused: false,
  headWindowMedia: null,
  headWindowAnimation: null,
  headWindowLoadTimer: null,
  headWindowTtlTimer: null,
  headWindowToken: 0,
  headWindowConfig: { enabled: false, apps: [] },
  headWindowApps: new Map(),
  clickSoundEnabled: true,
  clickSoundVolume: 0.35,
  clickSoundUrl: "/assets/sound/click-duck.wav",
  randomActionEnabled: true,
  randomActionMin: 25,
  randomActionMax: 70,
  scheduleBrowseChance: 0.18,
  wallpaperChangeChance: 0.1,
  wallpaper: null,
  wallpaperCurrentId: null,
  wallpaperChanging: false,
  wallpaperApplyToken: 0,
  wallpaperLotteryToken: 0,
  wallpaperCodeCache: new Map(),
  lastRandomAction: null,
  scheduleViewerOpen: false,
  scheduleViewerLoading: false,
  scheduleViewerOffset: 0,
  scheduleViewerData: null,
  scheduleViewerToken: 0,
  scheduleNotebookOpen: false,
  scheduleNotebookDay: 0,
  scheduleNotebookData: null,
  scheduleNotebookDays: [],
  scheduleNotebookPaused: false,
  scheduleNotebookHovered: false,
  scheduleNotebookPausedByTouch: false,
  scheduleNotebookSession: 0,
  scheduleNotebookWaiters: [],
  nextWhisperSec: null,
  whisperEnabled: true,
  whisperInterval: 300,
  petName: "蓝毛小女仆",
  appName: "大肥鱼 Web 宠物",
  chatActionEnabled: true,
  memoryRounds: 10,
  memeIndex: new Map(),
  memesEnabled: false,
  memesChatEnabled: false,
  polling: false,
  pollTimer: null,
  pending: null,
  isPointerDown: false,
  currentBubbleText: "",
  currentBubbleKind: "",
  bubbleHeight: 0,
  audioHintShown: false,
  initial: {
    idle: "待机呼吸休闲",
    thinking: "工作状态-思考冒泡",
    drag: "被鼠标拖拽悬空反馈",
    impact: "碰撞回应-眩晕扶额",
    clicks: [],
    whisper: [],
    sleep: { start: "", loop: "", wake: "" },
    temper: "",
    categories: [],
    actions: [],
    actionSet: new Set(),
    allNames: new Set(),
  },
};

let renderer = null;
let petAudio = null;
let clickAudio = null;
let speechSeq = 0;
let speechAbort = null;
let speechUrl = null;
let toastTimer = null;
let bubbleTimer = null;
let physicsRaf = null;
const mic = {
  stream: null,
  recorder: null,
  chunks: [],
  stopTimer: null,
  cancelled: false,
  startedAt: 0,
  abort: null,
};
let physics = {
  active: false,
  vx: 0,
  vy: 0,
  lastTs: 0,
  startedAt: 0,
  lastImpactAt: 0,
};

/* -------------------------------------------------------------------------
 * Small helpers
 * ---------------------------------------------------------------------- */
function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function clamp(value, min, max) {
  return Math.min(max, Math.max(min, value));
}

function randInt(min, max) {
  const lo = Math.ceil(min);
  const hi = Math.floor(max);
  return Math.floor(Math.random() * (hi - lo + 1)) + lo;
}

function formatClock(ts) {
  const date = new Date(Number(ts) * 1000);
  if (Number.isNaN(date.getTime())) return "";
  const now = new Date();
  const hh = String(date.getHours()).padStart(2, "0");
  const mm = String(date.getMinutes()).padStart(2, "0");
  if (date.toDateString() === now.toDateString()) return `${hh}:${mm}`;
  const y = date.getFullYear() === now.getFullYear() ? "" : `${date.getFullYear()}/`;
  return `${y}${date.getMonth() + 1}/${date.getDate()} ${hh}:${mm}`;
}

function formatCountdown(seconds) {
  const total = Math.max(0, Math.round(seconds));
  const m = Math.floor(total / 60);
  const s = total % 60;
  if (m <= 0) return `${s} 秒后`;
  return `${m} 分 ${String(s).padStart(2, "0")} 秒后`;
}

function memeUrl(name) {
  const key = String(name || "").trim();
  if (!key) return "";
  const entry = state.memeIndex.get(key);
  return entry?.url || `/assets/memes/${encodeURIComponent(key)}.png`;
}

function openMemeViewer(url, alt = "") {
  if (!url) return;
  els.memeViewerImg.src = url;
  els.memeViewerImg.alt = alt;
  els.memeViewer.hidden = false;
}

function closeMemeViewer() {
  if (els.memeViewer.hidden) return;
  els.memeViewer.hidden = true;
  els.memeViewerImg.removeAttribute("src");
  els.memeViewerImg.alt = "";
}

function prefersMov() {
  const ua = navigator.userAgent || "";
  const iOS =
    /iPhone|iPad|iPod/i.test(ua) ||
    (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
  if (iOS) return true;
  const isMac = /Macintosh/i.test(ua);
  const isSafari =
    /Safari/i.test(ua) &&
    !/Chrome|Chromium|CriOS|FxiOS|Edg|OPR/i.test(ua);
  return isMac && isSafari;
}

async function fetchJSON(url, options = {}) {
  const response = await fetch(url, { cache: "no-store", ...options });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const error = new Error(data.detail || `请求失败（HTTP ${response.status}）`);
    error.status = response.status;
    error.data = data;
    throw error;
  }
  return data;
}

function showToast(message, type = "info", duration = 3200) {
  clearTimeout(toastTimer);
  els.toast.textContent = message;
  els.toast.classList.toggle("is-error", type === "error");
  els.toast.classList.add("is-show");
  toastTimer = setTimeout(() => {
    els.toast.classList.remove("is-show");
  }, duration);
}

function updateStatus() {
  const busy =
    state.busy || state.sending || state.whispering || state.micRecording || state.micTranscribing;
  els.status.classList.toggle("is-busy", busy && !state.offline);
  els.status.classList.toggle("is-offline", state.offline);
  if (state.offline) {
    els.statusText.textContent = "离线";
    els.status.title = "连接断开，正在重试";
  } else if (state.micRecording) {
    els.statusText.textContent = "聆听中…";
    els.status.title = "正在录音，再点一下麦克风结束";
  } else if (state.micTranscribing) {
    els.statusText.textContent = "识别中…";
    els.status.title = "SenseVoice 正在把语音转成文字";
  } else if (busy) {
    els.statusText.textContent = "思考中…";
    els.status.title = "正在生成回复";
  } else if (state.sleeping) {
    els.statusText.textContent = "睡觉中…";
    els.status.title = state.nightMuted
      ? "夜间静音中，别吵醒她"
      : "还在睡，快到起床时间了";
  } else if (state.nightActive) {
    els.statusText.textContent = "夜间";
    els.status.title = "夜间模式，点击会触发她的小脾气";
  } else if (!state.llmAvailable) {
    els.statusText.textContent = "模型未配置";
    els.status.title = "请在 .env 配置 DEEPSEEK_API_KEY";
  } else {
    els.statusText.textContent = "在线";
    els.status.title = "服务连接正常";
  }
}

function updateSoundUI() {
  if (state.nightMuted) {
    els.soundIcon.textContent = "🌙";
    els.soundBtn.title = "夜间静音中";
    els.soundBtn.setAttribute("aria-label", "夜间静音中");
  } else {
    els.soundIcon.textContent = state.soundEnabled ? "🔊" : "🔇";
    els.soundBtn.title = state.soundEnabled ? "关闭声音" : "开启声音";
    els.soundBtn.setAttribute("aria-label", state.soundEnabled ? "关闭声音" : "开启声音");
  }
  els.soundBtn.setAttribute("aria-pressed", String(state.soundEnabled));
}

function canUseLiveMic() {
  return Boolean(
    window.isSecureContext &&
      navigator.mediaDevices &&
      navigator.mediaDevices.getUserMedia &&
      window.MediaRecorder
  );
}

function updateMicUI() {
  if (!els.micBtn) return;
  els.micBtn.hidden = !state.asrEnabled;
  els.micBtn.disabled =
    !state.asrAvailable ||
    state.micTranscribing ||
    state.sending ||
    state.whispering;
  els.micBtn.classList.toggle("is-recording", state.micRecording);
  els.micBtn.classList.toggle("is-transcribing", state.micTranscribing);
  els.micBtn.setAttribute("aria-pressed", String(state.micRecording));

  let title = "语音输入";
  if (state.micRecording) {
    title = "点击结束录音";
  } else if (state.micTranscribing) {
    title = "正在识别…";
  } else if (!state.asrAvailable) {
    title = "语音识别未就绪";
  } else if (canUseLiveMic()) {
    title = "点击说话";
  } else {
    title = "录音上传（当前 HTTP 页面不能直接开麦）";
  }
  els.micBtn.title = title;
  els.micBtn.setAttribute("aria-label", title);
}

function updateChatMeta() {
  if (!els.chatMeta) return;
  const total = state.serverChatCount ?? state.messages.length;
  els.chatMeta.textContent = total > 0 ? `共 ${total} 条` : "";
}

function updateWhisperTitle() {
  if (state.nightActive) {
    els.whisperBtn.title = state.sleeping
      ? state.nightMuted
        ? "夜间静音中，点一下会收到她困困的小脾气"
        : "还在睡，点一下会收到她困困的小脾气"
      : "夜间模式，点一下算打扰";
    return;
  }
  if (!state.whisperEnabled) {
    els.whisperBtn.title = "自动碎碎念已关闭";
    return;
  }
  if (!state.llmAvailable) {
    els.whisperBtn.title = "模型未配置";
    return;
  }
  if (typeof state.nextWhisperSec === "number") {
    els.whisperBtn.title = `下次自动碎碎念约 ${formatCountdown(state.nextWhisperSec)}`;
  } else {
    els.whisperBtn.title = "让她随口说一句";
  }
}

/* -------------------------------------------------------------------------
 * Audio
 * ---------------------------------------------------------------------- */
function ensureAudioObjects() {
  if (!petAudio) {
    petAudio = new Audio();
    petAudio.preload = "auto";
  }
  if (!clickAudio) {
    clickAudio = new Audio(state.clickSoundUrl);
    clickAudio.preload = "auto";
  }
  clickAudio.volume = clamp(state.clickSoundVolume, 0, 1);
}

function onUserGesture() {
  unlockAudio();
  if (renderer) renderer.resumeVideo();
}

function unlockAudio() {
  if (state.nightMuted) return;
  if (state.soundUnlocked || !state.soundEnabled) return;
  ensureAudioObjects();
  state.soundUnlocked = true;
  try {
    if (petAudio.paused) {
      petAudio.src = SILENT_WAV;
      petAudio.volume = 0.001;
      const promise = petAudio.play();
      if (promise && promise.catch) {
        promise.catch(() => {
          state.soundUnlocked = false;
        });
      }
    }
  } catch {
    state.soundUnlocked = false;
  }
}

function cleanupSpeech() {
  if (!petAudio) return;
  petAudio.onended = null;
  petAudio.onerror = null;
  try {
    petAudio.pause();
  } catch {
    /* ignore */
  }
  if (speechUrl) {
    URL.revokeObjectURL(speechUrl);
    speechUrl = null;
  }
  try {
    petAudio.removeAttribute("src");
    petAudio.load();
  } catch {
    /* ignore */
  }
  if ("speechSynthesis" in window) {
    try {
      window.speechSynthesis.cancel();
    } catch {
      /* ignore */
    }
  }
}

function stopSpeech() {
  speechSeq += 1;
  if (speechAbort) {
    speechAbort.abort();
    speechAbort = null;
  }
  const hasAudio = petAudio && petAudio.src.startsWith("blob:");
  if (hasAudio) {
    cleanupSpeech();
  } else {
    if ("speechSynthesis" in window) {
      try {
        window.speechSynthesis.cancel();
      } catch {
        /* ignore */
      }
    }
  }
}

function fallbackSpeech(text) {
  if (state.nightMuted) return;
  if (!("speechSynthesis" in window)) return;
  try {
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = "zh-CN";
    utterance.rate = 1.05;
    utterance.pitch = 1.12;
    utterance.volume = clamp(state.voiceVolume, 0, 1);
    const voices = window.speechSynthesis.getVoices();
    const chinese =
      voices.find((voice) => /^zh/i.test(voice.lang) && /Xiaoyi|Xiaoxiao|Yaoyao/i.test(voice.name)) ||
      voices.find((voice) => /^zh/i.test(voice.lang));
    if (chinese) utterance.voice = chinese;
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(utterance);
  } catch (error) {
    console.warn("browser speech failed", error);
  }
}

async function speakText(text, { force = false } = {}) {
  if (state.nightMuted) return;
  if (!state.voiceEnabled || !text || !text.trim()) return;
  if (!force && !state.soundEnabled) return;
  ensureAudioObjects();
  stopSpeech();
  const seq = ++speechSeq;
  const controller = new AbortController();
  speechAbort = controller;
  const url = new URL("/api/tts", window.location.origin);
  url.searchParams.set("text", text);
  if (state.voiceName) url.searchParams.set("voice", state.voiceName);

  try {
    const response = await fetch(url, { signal: controller.signal });
    if (seq !== speechSeq) return;
    if (response.status === 423) {
      applyNightState({ active: true, muted: true, sleeping: true });
      return;
    }
    if (!response.ok) {
      const data = await response.json().catch(() => ({}));
      throw new Error(data.detail || `语音合成失败（HTTP ${response.status}）`);
    }
    const blob = await response.blob();
    if (seq !== speechSeq) return;
    speechUrl = URL.createObjectURL(blob);
    petAudio.src = speechUrl;
    petAudio.volume = clamp(state.voiceVolume, 0, 1);
    petAudio.onended = () => {
      if (seq === speechSeq) cleanupSpeech();
    };
    petAudio.onerror = () => {
      if (seq === speechSeq) {
        cleanupSpeech();
        fallbackSpeech(text);
      }
    };
    try {
      await petAudio.play();
    } catch (error) {
      if (seq !== speechSeq || error.name === "AbortError") return;
      cleanupSpeech();
      if (error.name === "NotAllowedError" && !state.audioHintShown) {
        state.audioHintShown = true;
        showToast("轻点一下 🔊 就能听到声音啦");
      }
      fallbackSpeech(text);
    }
  } catch (error) {
    if (error.name === "AbortError" || seq !== speechSeq) return;
    console.warn("edge-tts failed, trying browser speech", error);
    fallbackSpeech(text);
  } finally {
    if (speechAbort === controller) speechAbort = null;
  }
}

function autoSpeakBubble(msg) {
  if (!msg || !msg.content) return;
  if (state.nightMuted) return;
  if (msg.kind === "whisper" && !state.voiceWhisperEnabled) return;
  if (!state.soundEnabled || !state.voiceEnabled) return;
  speakText(msg.content);
}

function speakBubble() {
  if (state.currentBubbleText) speakText(state.currentBubbleText, { force: true });
}

function playClickSound() {
  if (state.nightMuted) return;
  if (!state.soundEnabled || !state.clickSoundEnabled) return;
  ensureAudioObjects();
  if (!clickAudio) return;
  try {
    clickAudio.currentTime = 0;
    clickAudio.volume = clamp(state.clickSoundVolume, 0, 1);
    const promise = clickAudio.play();
    if (promise && promise.catch) promise.catch(() => {});
  } catch {
    /* ignore */
  }
}

function toggleSound() {
  state.soundEnabled = !state.soundEnabled;
  safeSet("petweb.sound", state.soundEnabled ? "1" : "0");
  updateSoundUI();
  if (!state.soundEnabled) {
    stopSpeech();
    showToast("声音已关闭");
  } else if (state.nightMuted) {
    unlockAudio();
    showToast("已打开声音开关，但夜间静音中仍保持安静");
  } else {
    unlockAudio();
    showToast("声音已开启");
  }
}

/* -------------------------------------------------------------------------
 * Bootstrap
 * ---------------------------------------------------------------------- */
async function loadInitialData() {
  let lastError = null;
  for (let attempt = 0; attempt < 8; attempt += 1) {
    try {
      const [boot, anim, memes] = await Promise.all([
        fetchJSON("/api/bootstrap"),
        fetchJSON("/api/animations"),
        fetchJSON("/api/memes").catch(() => null),
      ]);
      return { boot, anim, memes };
    } catch (error) {
      lastError = error;
      els.bootText.textContent = "连接服务中…";
      await sleep(1000);
    }
  }
  throw lastError || new Error("无法连接服务");
}

function applyBootstrap(boot, anim, memes) {
  state.boot = boot;
  state.anim = anim;
  state.memeIndex = new Map();
  const memeList = Array.isArray(memes?.library)
    ? memes.library
    : Array.isArray(memes?.memes)
      ? memes.memes
      : [];
  for (const entry of memeList) {
    if (entry && entry.name && entry.url) {
      state.memeIndex.set(entry.name, entry);
    }
  }
  state.memesEnabled = Boolean(memes?.enabled ?? boot.memes?.enabled);
  state.memesChatEnabled = Boolean(
    memes?.chat_enabled ?? boot.memes?.chat_enabled
  );
  state.formats = new Set([...(boot.formats || []), ...(anim.formats || [])]);
  state.petName = boot.pet?.name || "蓝毛小女仆";
  state.appName = boot.app?.name || "大肥鱼 Web 宠物";
  state.llmAvailable = Boolean(boot.llm?.available);
  state.voiceEnabled = Boolean(boot.voice?.enabled);
  state.voiceWhisperEnabled = Boolean(boot.voice?.whisper_enabled);
  state.voiceName = boot.voice?.name || "";
  state.voiceVolume = Number(boot.voice?.volume ?? 0.95);
  state.asrEnabled = Boolean(boot.asr?.enabled);
  state.asrAvailable = Boolean(boot.asr?.available);
  state.asrMaxSeconds = Number(boot.asr?.max_seconds ?? 30);
  state.micRecording = false;
  state.micTranscribing = false;
  state.clickSoundEnabled = boot.pet?.click_sound_enabled !== false;
  state.clickSoundVolume = Number(boot.pet?.click_sound_volume ?? 0.35);
  state.clickSoundUrl = anim.click_sound || "/assets/sound/click-duck.wav";
  state.randomActionEnabled = boot.pet?.random_action_enabled !== false;
  state.randomActionMin = Number(boot.pet?.random_action_min_sec ?? 25);
  state.randomActionMax = Number(boot.pet?.random_action_max_sec ?? 70);
  state.scheduleBrowseChance = Number(boot.pet?.schedule_browse_chance ?? 0.18);
  state.wallpaperChangeChance = Number(boot.pet?.wallpaper_change_chance ?? 0.1);
  state.wallpaper = boot.wallpaper || null;
  state.wallpaperCurrentId = null;
  state.wallpaperChanging = false;
  state.wallpaperApplyToken += 1;
  state.wallpaperLotteryToken += 1;
  state.wallpaperCodeCache = new Map();
  state.whisperEnabled = Boolean(boot.pet?.whisper_enabled);
  state.whisperInterval = Number(boot.pet?.whisper_interval_sec ?? 300);
  state.chatActionEnabled = Boolean(boot.pet?.chat_action_enabled);
  state.memoryRounds = Number(boot.pet?.memory_rounds ?? 10);
  if (clickAudio) clickAudio.src = state.clickSoundUrl;
  state.nextWhisperSec =
    typeof boot.next_whisper_sec === "number" ? boot.next_whisper_sec : null;
  state.soundEnabled = safeGet("petweb.sound") !== "0";
  state.soundUnlocked = false;
  state.nightActive = Boolean(boot.night?.active);
  state.nightMuted = Boolean(boot.night?.muted);
  state.sleeping = Boolean(boot.night?.sleeping || boot.night?.muted);
  state.seenAnimationId = boot.latest_animation?.id ?? null;
  state.seenWindowId = boot.latest_window?.id ?? null;
  state.headWindowConfig = boot.headwindow || { enabled: false, apps: [] };

  const idle = (anim.idle && anim.idle[0]) || "待机呼吸休闲";
  const thinking = anim.thinking || "工作状态-思考冒泡";
  const drag = (anim.drag && anim.drag[0]) || "被鼠标拖拽悬空反馈";
  const impact = (anim.impacts && anim.impacts[0]) || "碰撞回应-眩晕扶额";
  const clicks = Array.isArray(anim.clicks) ? anim.clicks.slice() : [];
  const whisper = Array.isArray(anim.whisper) ? anim.whisper.slice() : [];
  const sleep = {
    start: anim.sleep?.start || "",
    loop: anim.sleep?.loop || "",
    wake: anim.sleep?.wake || "",
  };
  const temper = anim.temper || "";
  const categories = Array.isArray(anim.categories) ? anim.categories.slice() : [];
  const actions = Array.isArray(anim.actions) ? anim.actions.slice() : [];
  const activities =
    anim.activities && typeof anim.activities === "object" ? anim.activities : {};
  const actionSet = new Set(actions);
  const allNames = new Set();
  for (const name of [
    idle,
    thinking,
    drag,
    impact,
    ...clicks,
    ...whisper,
    sleep.start,
    sleep.loop,
    sleep.wake,
    temper,
    ...actions,
  ]) {
    if (name) allNames.add(name);
  }
  for (const category of categories) {
    for (const name of category.actions || []) allNames.add(name);
  }
  for (const names of Object.values(activities)) {
    if (!Array.isArray(names)) continue;
    for (const name of names) {
      if (name) allNames.add(name);
    }
  }
  state.initial = {
    idle,
    thinking,
    drag,
    impact,
    clicks,
    whisper,
    sleep,
    temper,
    categories,
    actions,
    activities,
    actionSet,
    allNames,
  };

  const messages = Array.isArray(boot.messages) ? boot.messages.slice(-200) : [];
  messages.sort((a, b) => Number(a.id) - Number(b.id));
  state.messages = messages;
  state.lastMessageId = messages.length
    ? Number(messages[messages.length - 1].id) || 0
    : 0;
  state.serverChatCount = null;
  state.serverChatMaxId = null;
  state.chatClearSeq =
    boot.chat_clear_seq === undefined ? null : Number(boot.chat_clear_seq);
  state.seenBubbleId =
    boot.latest_bubble_id === undefined ? null : boot.latest_bubble_id;
  state.currentBubbleText = "";
  state.currentBubbleKind = "";
  state.isPointerDown = false;
  state.pending = null;
  state.sending = false;
  state.whispering = false;
  state.localBusy = false;
  state.offline = false;

  document.title = `${state.petName} · ${state.appName}`;
  els.petName.textContent = state.petName;
  els.appName.textContent = state.appName;
  els.chatInput.placeholder = `和${state.petName}说点什么…`;
  els.pet.setAttribute("aria-label", `桌宠${state.petName}`);
  document.body.classList.toggle("no-voice", !state.voiceEnabled);
  updateSoundUI();
  updateMicUI();
  updateStatus();
  updateWhisperTitle();
  updateChatMeta();
}

function setupBackgroundBubbles() {
  if (!els.bubbles) return;
  if (prefersReducedMotion) return;
  const count = 24;
  for (let i = 0; i < count; i += 1) {
    const bubble = document.createElement("span");
    bubble.className = "bg-bubble";
    const size = randInt(4, 16);
    bubble.style.width = `${size}px`;
    bubble.style.height = `${size}px`;
    bubble.style.left = `${randInt(0, 100)}%`;
    bubble.style.animationDuration = `${randInt(13, 30)}s`;
    bubble.style.animationDelay = `${-randInt(0, 30)}s`;
    bubble.style.setProperty("--drift", `${randInt(-28, 28)}px`);
    els.bubbles.appendChild(bubble);
  }
}

/* -------------------------------------------------------------------------
 * Pet renderer
 * ---------------------------------------------------------------------- */
class PetRenderer {
  constructor() {
    this.pet = els.pet;
    this.stage = els.stage;
    this.videos = [els.videoA, els.videoB];
    this.activeIndex = 0;
    this.inactiveIndex = 1;
    this.requestId = 0;
    this.loadChain = Promise.resolve();
    this.op = 0;
    this.seq = 0;
    this.mode = "idle";
    this.currentClipName = null;
    this.actionSource = null;
    this.endedCleanup = null;
    this.pendingAction = null;
    this.position = null;
    this.stageW = 0;
    this.stageH = 0;
    this.petW = 0;
    this.petH = 0;
    this.initialized = false;
    this.resizeObserver = null;
    this.tapTimer = null;
    this.formats = state.formats;
    this.ext = this.pickFormat();
    this.idleName = state.initial.idle;
    this.thinkingName = state.initial.thinking;
    this.dragName = state.initial.drag;
    this.impactName = state.initial.impact;
    this.clickNames = state.initial.clicks;
    this.whisperNames = state.initial.whisper;
    this.sleepNames = state.initial.sleep || { start: "", loop: "", wake: "" };
    this.temperName = state.initial.temper || "";
    this.sleeping = Boolean(state.sleeping);
    this.actionNames = state.initial.actionSet;
    this.allNames = state.initial.allNames;

    for (const video of this.videos) {
      video.muted = true;
      video.playsInline = true;
      video.preload = "auto";
      video.setAttribute("muted", "");
      video.setAttribute("playsinline", "");
      video.addEventListener("ended", () => {
        /* ended is handled per-clip via armEnded */
      });
    }
    this.videos[0].classList.add("is-active");
    this.videos[1].classList.remove("is-active");
  }

  pickFormat() {
    const hasWebm = this.formats.has("webm");
    const hasMov = this.formats.has("mov");
    if (prefersMov() && hasMov) return "mov";
    if (hasWebm) return "webm";
    if (hasMov) return "mov";
    return null;
  }

  urlFor(name, ext = this.ext) {
    return `/assets/${ext}/${encodeURIComponent(name)}.${ext}`;
  }

  hasClip(name) {
    return Boolean(name) && this.allNames.has(name);
  }

  hasChatAction(name) {
    return Boolean(name) && this.actionNames.has(name);
  }

  setupPosition() {
    this.stageW = this.stage.clientWidth;
    this.stageH = this.stage.clientHeight;
    this.petW = this.pet.offsetWidth;
    this.petH = this.pet.offsetHeight;
    if (!this.position) {
      this.position = {
        x: this.stageW / 2,
        y: this.stageH - this.petH / 2 - 12,
      };
    }
    this.clampPosition();
    this.applyPosition();
    this.initialized = true;
  }

  clampPosition() {
    if (!this.position) return;
    const halfW = this.petW / 2;
    const halfH = this.petH / 2;
    if (this.stageW <= this.petW) {
      this.position.x = this.stageW / 2;
    } else {
      this.position.x = clamp(this.position.x, halfW, this.stageW - halfW);
    }
    if (this.stageH <= this.petH) {
      this.position.y = this.stageH / 2;
    } else {
      this.position.y = clamp(this.position.y, halfH, this.stageH - halfH);
    }
  }

  applyPosition() {
    if (!this.position) return;
    this.pet.style.left = `${this.position.x}px`;
    this.pet.style.top = `${this.position.y}px`;
    this.updateBubbleSide();
    if (state.headWindowOpen) positionHeadWindow();
  }

  setPosition(x, y) {
    if (!this.position) return;
    this.position.x = x;
    this.position.y = y;
    this.clampPosition();
    this.applyPosition();
  }

  updateBubbleSide() {
    if (!this.position) return;
    const bubble = els.bubble;
    // 气泡永远留在人物上方：位置不够时向下压进人物区域，而不是翻到脚下。
    bubble.classList.remove("is-below");
    if (bubble.hidden) {
      bubble.style.removeProperty("--bubble-shift");
      return;
    }
    const petRect = this.pet.getBoundingClientRect();
    const stageRect = this.stage.getBoundingClientRect();
    const bubbleHeight = bubble.offsetHeight || state.bubbleHeight || 0;
    // CSS 里气泡底边在人物高度的 84% 处；换算成视口坐标后求出自然顶边。
    const naturalBottom = petRect.top + petRect.height * 0.16 + 2;
    const naturalTop = naturalBottom - bubbleHeight;
    const minTop = stageRect.top + 8;
    // 允许气泡压到人物头顶，但不能压到人物脚下，也不能被舞台顶部裁掉。
    const maxShift = Math.max(0, petRect.bottom - 4 - naturalBottom);
    const shift = Math.min(Math.max(0, minTop - naturalTop), maxShift);
    bubble.style.setProperty("--bubble-shift", `${shift}px`);
    if (els.scheduleNotebook) {
      els.scheduleNotebook.classList.remove("is-below");
    }
  }

  handleResize() {
    if (!this.initialized) return;
    const oldStageH = this.stageH;
    const oldPetH = this.petH;
    const wasAtBottom =
      this.mode !== "drag" &&
      this.position &&
      this.position.y >= oldStageH - oldPetH / 2 - 22;
    this.stageW = this.stage.clientWidth;
    this.stageH = this.stage.clientHeight;
    this.petW = this.pet.offsetWidth;
    this.petH = this.pet.offsetHeight;
    if (!this.position) return;
    if (!els.bubble.hidden) {
      state.bubbleHeight = els.bubble.offsetHeight || state.bubbleHeight;
    }
    if (wasAtBottom) {
      this.position.y = this.stageH - this.petH / 2 - 12;
    }
    this.clampPosition();
    this.applyPosition();
  }

  async start() {
    if (!this.ext) {
      els.petLoading.hidden = true;
      els.petError.hidden = false;
      els.petError.textContent = "没有找到动画素材";
      return false;
    }
    this.setupPosition();
    if ("ResizeObserver" in window) {
      this.resizeObserver = new ResizeObserver(() => this.handleResize());
      this.resizeObserver.observe(this.stage);
      this.resizeObserver.observe(this.pet);
    } else {
      window.addEventListener("resize", () => this.handleResize());
    }
    const initialName =
      this.sleeping && this.hasClip(this.sleepNames.loop)
        ? this.sleepNames.loop
        : this.idleName;
    this.mode = this.sleeping ? "sleep" : "idle";
    const ok = await this.playClip(initialName, { loop: true, initial: true });
    if (!ok) {
      els.petLoading.hidden = true;
      els.petError.hidden = false;
      return false;
    }
    els.petLoading.hidden = true;
    els.petError.hidden = true;
    return true;
  }

  playClip(name, { loop = false, once = false, onEnded = null, initial = false } = {}) {
    const requestId = ++this.requestId;
    const run = async () => {
      if (requestId !== this.requestId) return false;
      return this._playClip(name, { loop, once, onEnded, requestId, initial });
    };
    const promise = this.loadChain.then(run, run);
    this.loadChain = promise.catch(() => false);
    return promise;
  }

  async _playClip(name, { loop, once, onEnded, requestId, initial }) {
    if (!this.hasClip(name) || !this.ext) return false;
    this.clearEnded();
    const video = this.videos[this.inactiveIndex];
    const ext = this.ext;
    let loaded = false;
    try {
      await this.loadInto(video, name, ext);
      loaded = true;
    } catch (error) {
      if (requestId !== this.requestId) return false;
      if (ext === "mov" && this.formats.has("webm")) {
        try {
          await this.loadInto(video, name, "webm");
          loaded = true;
        } catch (error2) {
          console.warn("animation failed in mov and webm", name, error, error2);
        }
      } else if (ext === "webm" && this.formats.has("mov")) {
        try {
          await this.loadInto(video, name, "mov");
          loaded = true;
        } catch (error2) {
          console.warn("animation failed in webm and mov", name, error, error2);
        }
      } else {
        console.warn("animation failed to load", name, error);
      }
    }
    if (!loaded || requestId !== this.requestId) {
      if (initial) els.petLoading.hidden = true;
      return false;
    }

    const previous = this.videos[this.activeIndex];
    video.loop = Boolean(loop);
    video.classList.add("is-active");
    previous.classList.remove("is-active");
    this.activeIndex = this.inactiveIndex;
    this.inactiveIndex = 1 - this.activeIndex;
    this.currentClipName = name;
    this.seq += 1;
    try {
      video.currentTime = 0;
    } catch {
      /* ignore */
    }
    try {
      await video.play();
    } catch (error) {
      if (requestId !== this.requestId) return false;
      console.warn("video play failed", name, error);
    }
    if (requestId !== this.requestId) return false;
    if (once) this.armEnded(video, requestId, name, onEnded);
    if (initial) els.petLoading.hidden = true;
    els.petError.hidden = true;
    return true;
  }

  loadInto(video, name, ext) {
    return new Promise((resolve, reject) => {
      let settled = false;
      let timer = null;
      const onReady = () => finish(null);
      const onError = () => finish(new Error("video load error"));
      const cleanup = () => {
        video.removeEventListener("loadeddata", onReady);
        video.removeEventListener("error", onError);
        if (timer) clearTimeout(timer);
      };
      const finish = (error) => {
        if (settled) return;
        settled = true;
        cleanup();
        if (error) reject(error);
        else resolve();
      };
      video.addEventListener("loadeddata", onReady);
      video.addEventListener("error", onError);
      timer = setTimeout(() => finish(new Error("video load timeout")), 12000);
      video.classList.remove("is-active");
      video.src = this.urlFor(name, ext);
      video.load();
    });
  }

  armEnded(video, requestId, name, onEnded) {
    this.clearEnded();
    let fired = false;
    const finish = () => {
      if (fired) return;
      fired = true;
      this.clearEnded();
      if (requestId !== this.requestId) return;
      if (this.currentClipName !== name) return;
      if (typeof onEnded === "function") onEnded();
    };
    const onEndedEvent = () => finish();
    video.addEventListener("ended", onEndedEvent);
    let duration = Number(video.duration);
    if (!Number.isFinite(duration) || duration <= 0.2) duration = 6;
    const timer = setTimeout(finish, Math.max(900, duration * 1000 + 700));
    this.endedCleanup = () => {
      video.removeEventListener("ended", onEndedEvent);
      clearTimeout(timer);
      this.endedCleanup = null;
    };
  }

  clearEnded() {
    if (this.endedCleanup) {
      const cleanup = this.endedCleanup;
      this.endedCleanup = null;
      cleanup();
    }
  }

  async playSleepLoop() {
    if (!this.sleeping) return;
    const loop = this.sleepNames.loop;
    if (!loop || !this.hasClip(loop)) {
      console.warn("睡眠循环动画缺失", loop);
      return;
    }
    const op = ++this.op;
    this.mode = "sleep";
    const ok = await this.playClip(loop, { loop: true });
    if (op !== this.op) return;
    if (!ok) {
      els.petError.hidden = false;
    }
  }

  async enterSleep() {
    this.sleeping = true;
    if (this.mode === "drag") return;
    if (this.mode === "sleep" || this.mode === "sleep-start") return;
    const op = ++this.op;
    const start = this.sleepNames.start;
    if (start && this.hasClip(start)) {
      this.mode = "sleep-start";
      const ok = await this.playClip(start, {
        once: true,
        onEnded: () => {
          if (op !== this.op) return;
          if (!this.sleeping) return;
          this.playSleepLoop();
        },
      });
      if (op !== this.op) return;
      if (!ok) this.playSleepLoop();
    } else {
      this.playSleepLoop();
    }
  }

  async wakeUp() {
    this.sleeping = false;
    if (this.mode === "drag") return;
    const op = ++this.op;
    const wake = this.sleepNames.wake;
    if (wake && this.hasClip(wake)) {
      this.mode = "wake";
      const ok = await this.playClip(wake, {
        once: true,
        onEnded: () => {
          if (op !== this.op) return;
          if (this.sleeping) return;
          this.mode = "idle";
          this.playIdle();
        },
      });
      if (op !== this.op) return;
      if (!ok) {
        this.mode = "idle";
        this.playIdle();
      }
    } else {
      this.mode = "idle";
      this.playIdle();
    }
  }

  async playIdle() {
    if (this.mode === "drag") return;
    if (this.sleeping) {
      this.playSleepLoop();
      return;
    }
    const op = ++this.op;
    this.mode = "idle";
    this.actionSource = null;
    const ok = await this.playClip(this.idleName, { loop: true });
    if (op !== this.op) return;
    if (!ok) {
      els.petError.hidden = false;
    }
  }

  async playThinking() {
    if (this.sleeping) return;
    if (this.mode === "drag") return;
    const op = ++this.op;
    this.mode = "thinking";
    this.actionSource = null;
    const ok = await this.playClip(this.thinkingName, { loop: true });
    if (op !== this.op) return;
    if (!ok) {
      this.mode = "idle";
      this.playIdle();
    }
  }

  async playAction(name, { source = "action" } = {}) {
    if (!this.hasClip(name)) {
      if (this.sleeping) this.playSleepLoop();
      else this.playIdle();
      return false;
    }
    if (this.mode === "drag") {
      this.pendingAction = name;
      return false;
    }
    const op = ++this.op;
    this.mode = "action";
    this.actionSource = source;
    const ok = await this.playClip(name, {
      once: true,
      onEnded: () => {
        if (op !== this.op) return;
        if (this.mode !== "action") return;
        if (this.sleeping) {
          this.playSleepLoop();
        } else {
          this.mode = "idle";
          this.playIdle();
        }
      },
    });
    if (op !== this.op) return false;
    if (!ok) {
      if (this.sleeping) {
        this.playSleepLoop();
      } else {
        this.mode = "idle";
        this.playIdle();
      }
      return false;
    }
    return true;
  }

  playImpact() {
    if (this.mode !== "idle") return;
    this.playAction(this.impactName, { source: "impact" });
  }

  beginDrag() {
    this.pendingAction = null;
    this.op += 1;
    this.mode = "drag";
    this.actionSource = null;
    this.playClip(this.dragName, { loop: true }).catch(() => {});
  }

  endDrag() {
    if (this.mode !== "drag") return;
    const pending = this.pendingAction;
    this.pendingAction = null;
    if (pending) {
      this.playAction(pending, { source: "pending" });
    } else if (this.sleeping) {
      this.playSleepLoop();
    } else {
      this.mode = "idle";
      this.playIdle();
    }
  }

  resumeVideo() {
    const video = this.videos[this.activeIndex];
    if (!video || video.readyState < 2) return;
    if (video.paused) {
      const promise = video.play();
      if (promise && promise.catch) promise.catch(() => {});
    }
  }

  tapBounce() {
    els.petMedia.classList.remove("is-tapped");
    void els.petMedia.offsetWidth;
    els.petMedia.classList.add("is-tapped");
    clearTimeout(this.tapTimer);
    this.tapTimer = setTimeout(() => {
      els.petMedia.classList.remove("is-tapped");
    }, 320);
  }
}

/* -------------------------------------------------------------------------
 * Physics and pointer interaction
 * ---------------------------------------------------------------------- */
function rendererBounds() {
  if (!renderer || !renderer.position) return null;
  const halfW = renderer.petW / 2;
  const halfH = renderer.petH / 2;
  return {
    minX: renderer.stageW <= renderer.petW ? renderer.stageW / 2 : halfW,
    maxX: renderer.stageW <= renderer.petW ? renderer.stageW / 2 : renderer.stageW - halfW,
    minY: renderer.stageH <= renderer.petH ? renderer.stageH / 2 : halfH,
    maxY: renderer.stageH <= renderer.petH ? renderer.stageH / 2 : renderer.stageH - halfH,
  };
}

function stopPhysics() {
  physics.active = false;
  physics.vx = 0;
  physics.vy = 0;
  if (physicsRaf) {
    cancelAnimationFrame(physicsRaf);
    physicsRaf = null;
  }
}

function startPhysics(vx, vy) {
  if (!renderer || !renderer.position) return;
  const bounds = rendererBounds();
  if (!bounds) return;
  const atFloor = renderer.position.y >= bounds.maxY - 0.5;
  if (atFloor && Math.hypot(vx, vy) < 40) return;
  physics.active = true;
  physics.vx = clamp(vx, -2400, 2400);
  physics.vy = clamp(vy, -2400, 2400);
  physics.lastTs = 0;
  physics.startedAt = performance.now();
  if (!physicsRaf) {
    physicsRaf = requestAnimationFrame(physicsFrame);
  }
}

function physicsFrame(timestamp) {
  if (!physics.active || !renderer || !renderer.position) {
    physicsRaf = null;
    return;
  }
  if (!physics.lastTs) physics.lastTs = timestamp;
  const dt = Math.min(0.033, Math.max(0.001, (timestamp - physics.lastTs) / 1000));
  physics.lastTs = timestamp;
  const bounds = rendererBounds();
  if (!bounds) {
    stopPhysics();
    return;
  }
  const p = renderer.position;
  physics.vy += 2100 * dt;
  physics.vx *= Math.pow(0.995, dt * 60);
  p.x += physics.vx * dt;
  p.y += physics.vy * dt;

  let collided = false;
  let impactSpeed = 0;
  if (p.x < bounds.minX) {
    p.x = bounds.minX;
    physics.vx = Math.abs(physics.vx) * 0.62;
    collided = true;
  } else if (p.x > bounds.maxX) {
    p.x = bounds.maxX;
    physics.vx = -Math.abs(physics.vx) * 0.62;
    collided = true;
  }
  if (p.y < bounds.minY) {
    p.y = bounds.minY;
    physics.vy = Math.abs(physics.vy) * 0.5;
    collided = true;
  } else if (p.y > bounds.maxY) {
    p.y = bounds.maxY;
    impactSpeed = Math.abs(physics.vy);
    physics.vy = impactSpeed > 80 ? -impactSpeed * 0.48 : 0;
    physics.vx *= 0.88;
    collided = true;
  }

  const atFloor = p.y >= bounds.maxY - 0.5;
  if (atFloor) {
    if (Math.abs(physics.vy) < 35) physics.vy = 0;
    physics.vx *= Math.pow(0.9, dt * 60);
    if (Math.abs(physics.vx) < 10) physics.vx = 0;
  }

  if (impactSpeed > 220 && timestamp - physics.lastImpactAt > 700) {
    physics.lastImpactAt = timestamp;
    renderer.playImpact();
    if (navigator.vibrate) {
      try {
        navigator.vibrate(8);
      } catch {
        /* ignore */
      }
    }
  }

  renderer.applyPosition();

  const settled =
    atFloor &&
    Math.abs(physics.vx) < 12 &&
    Math.abs(physics.vy) < 20;
  const tooLong = timestamp - physics.startedAt > 12000;
  if (settled || tooLong) {
    if (tooLong) {
      renderer.position.y = bounds.maxY;
      renderer.applyPosition();
    }
    physics.active = false;
    physics.vx = 0;
    physics.vy = 0;
    physicsRaf = null;
    return;
  }
  physicsRaf = requestAnimationFrame(physicsFrame);
}

function setupPetInteraction() {
  let drag = null;

  const finishPointer = (event, cancelled) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const current = drag;
    drag = null;
    state.isPointerDown = false;
    els.pet.classList.remove("is-dragging");
    try {
      els.pet.releasePointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }

    if (!current.moved) {
      if (!cancelled) {
        handlePetClick();
        startPhysics(0, 0);
      }
      return;
    }

    const now = performance.now();
    current.samples.push({ x: event.clientX, y: event.clientY, t: now });
    const recent = current.samples.filter((sample) => now - sample.t <= 130);
    let vx = 0;
    let vy = 0;
    if (recent.length >= 2) {
      const first = recent[0];
      const last = recent[recent.length - 1];
      const dt = Math.max(0.012, (last.t - first.t) / 1000);
      vx = (last.x - first.x) / dt;
      vy = (last.y - first.y) / dt;
    }
    if (cancelled) {
      vx = 0;
      vy = 0;
    }
    renderer.endDrag();
    startPhysics(vx * 0.9, vy * 0.9);
    if (!cancelled && state.nightActive) {
      void notifyDisturb("drag");
    }
  };

  els.pet.addEventListener("pointerdown", (event) => {
    if (event.pointerType === "mouse" && event.button !== 0) return;
    if (event.target.closest("#bubble, #scheduleNotebook")) return;
    if (drag) return;
    event.preventDefault();
    if (state.scheduleNotebookOpen) {
      closeScheduleNotebook({ restoreIdle: false });
    }
    unlockAudio();
    stopPhysics();
    drag = {
      pointerId: event.pointerId,
      startClientX: event.clientX,
      startClientY: event.clientY,
      startPetX: renderer.position.x,
      startPetY: renderer.position.y,
      moved: false,
      samples: [{ x: event.clientX, y: event.clientY, t: performance.now() }],
    };
    state.isPointerDown = true;
    try {
      els.pet.setPointerCapture(event.pointerId);
    } catch {
      /* ignore */
    }
  });

  els.pet.addEventListener("pointermove", (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const dx = event.clientX - drag.startClientX;
    const dy = event.clientY - drag.startClientY;
    if (!drag.moved) {
      if (Math.hypot(dx, dy) < 7) return;
      drag.moved = true;
      els.pet.classList.add("is-dragging");
      renderer.beginDrag();
    }
    event.preventDefault();
    renderer.setPosition(drag.startPetX + dx, drag.startPetY + dy);
    drag.samples.push({ x: event.clientX, y: event.clientY, t: performance.now() });
    if (drag.samples.length > 8) drag.samples.shift();
  });

  els.pet.addEventListener("pointerup", (event) => {
    finishPointer(event, false);
  });
  els.pet.addEventListener("pointercancel", (event) => {
    finishPointer(event, true);
  });
  els.pet.addEventListener("contextmenu", (event) => event.preventDefault());
  window.addEventListener("blur", () => {
    if (!drag) return;
    const current = drag;
    drag = null;
    state.isPointerDown = false;
    els.pet.classList.remove("is-dragging");
    try {
      els.pet.releasePointerCapture(current.pointerId);
    } catch {
      /* ignore */
    }
    renderer.endDrag();
    startPhysics(0, 0);
  });
}

function applyNightState(night) {
  if (!night) return;
  const nextActive = Boolean(night.active);
  const nextMuted = Boolean(night.muted);
  const nextSleeping = Boolean(night.sleeping || night.muted);
  const wasMuted = state.nightMuted;
  const wasSleeping = state.sleeping;
  state.nightActive = nextActive;
  state.nightMuted = nextMuted;
  state.sleeping = nextSleeping;

  if (nextMuted && !wasMuted) {
    stopSpeech();
  }
  if ((nextActive || nextMuted) && state.headWindowOpen) {
    closeHeadWindow({ restoreIdle: false, reason: "night" });
  }
  if (nextActive && state.scheduleNotebookOpen) {
    closeScheduleNotebook({ restoreIdle: false });
  }
  if (renderer) {
    if (nextSleeping && !wasSleeping) {
      renderer.enterSleep();
    } else if (!nextSleeping && wasSleeping) {
      renderer.wakeUp();
    }
  }
  updateSoundUI();
  updateStatus();
  updateWhisperTitle();
}

async function notifyDisturb(trigger) {
  if (!state.nightActive) return null;
  try {
    const data = await fetchJSON("/api/disturb", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ trigger, client_id: CLIENT_ID }),
    });
    if (data.night) applyNightState(data.night);
    if (data.message) {
      handleIncomingBubble(data.message, { source: "disturb" });
      autoSpeakBubble(data.message);
    }
    return data.message || null;
  } catch (error) {
    console.warn("disturb request failed", error);
    return null;
  }
}

function handlePetClick() {
  unlockAudio();
  if (state.scheduleNotebookOpen) {
    closeScheduleNotebook({ restoreIdle: false });
  }
  if (state.nightActive) {
    playClickSound();
    void notifyDisturb("click");
    return;
  }
  playClickSound();
  if (renderer) renderer.tapBounce();
  if (!renderer) return;
  const clicks = state.initial.clicks;
  if (!clicks.length) return;
  let name = clicks[Math.floor(Math.random() * clicks.length)];
  if (clicks.length > 1 && name === state.lastClickAction) {
    name = clicks[(clicks.indexOf(name) + 1) % clicks.length];
  }
  state.lastClickAction = name;
  renderer.playAction(name, { source: "click" });
}

/* -------------------------------------------------------------------------
 * Schedule reading (human viewer + pet notebook)
 * ---------------------------------------------------------------------- */
function localDateKey(value = new Date()) {
  const date = value instanceof Date ? value : dateFromKey(value);
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function dateFromKey(key) {
  const [year, month, day] = String(key).split("-").map(Number);
  return new Date(year || 1970, (month || 1) - 1, day || 1);
}

function addDays(value, offset) {
  const date = value instanceof Date ? new Date(value.getTime()) : dateFromKey(value);
  date.setDate(date.getDate() + Number(offset || 0));
  return date;
}

function weekdayLabel(key) {
  const date = dateFromKey(key);
  return `周${"日一二三四五六"[date.getDay()]}`;
}

function formatMonthDay(key) {
  const date = dateFromKey(key);
  return `${date.getMonth() + 1}月${date.getDate()}日`;
}

function fetchScheduleRange(startKey, endKey) {
  const params = new URLSearchParams();
  if (startKey) params.set("start", startKey);
  if (endKey) params.set("end", endKey);
  return fetchJSON(`/api/schedule?${params.toString()}`);
}

function scheduleEventIcon(action) {
  const name = String(action || "");
  if (name.startsWith("night.")) return "🌙";
  if (name.startsWith("mute.")) return "🔇";
  if (name.startsWith("greeting.goodnight")) return "🌛";
  if (name.startsWith("greeting.goodmorning")) return "☀️";
  if (name.startsWith("greeting.")) return "👋";
  if (name.startsWith("reminder")) return "📝";
  if (name.startsWith("random.whisper")) return "💭";
  if (name.startsWith("random.meme")) return "🖼️";
  if (name.startsWith("random.action")) return "🎵";
  if (name.startsWith("weather.")) return "🌤️";
  if (name.startsWith("system.")) return "⚙️";
  return "•";
}

function scheduleStatusLabel(status) {
  switch (status) {
    case "done":
      return "已完成";
    case "skipped":
      return "已跳过";
    case "canceled":
      return "已取消";
    case "failed":
      return "失败";
    default:
      return "";
  }
}

function scheduleEventClasses(event) {
  const classes = [];
  if (event.internal) classes.push("is-internal");
  if (event.status) classes.push(`is-${event.status}`);
  return classes;
}

function makeScheduleBadge(text, extra = "") {
  const badge = document.createElement("span");
  badge.className = `schedule-badge${extra ? ` ${extra}` : ""}`;
  badge.textContent = text;
  return badge;
}

function buildNotebookItem(event) {
  const item = document.createElement("li");
  item.className = ["notebook-item", ...scheduleEventClasses(event)].join(" ");
  const time = document.createElement("span");
  time.className = "notebook-time";
  time.textContent = event.time || "--:--";
  const main = document.createElement("div");
  main.className = "notebook-main";
  const title = document.createElement("div");
  title.className = "notebook-title";
  const icon = document.createElement("span");
  icon.setAttribute("aria-hidden", "true");
  icon.textContent = scheduleEventIcon(event.action);
  title.appendChild(icon);
  const label = document.createElement("span");
  label.textContent = event.title || "未命名安排";
  title.appendChild(label);
  if (event.status === "done") {
    const mark = document.createElement("span");
    mark.className = "notebook-done-mark";
    mark.setAttribute("aria-label", "已完成");
    mark.textContent = "✓";
    title.appendChild(mark);
  }
  main.appendChild(title);
  if (event.text) {
    const note = document.createElement("div");
    note.className = "notebook-note";
    note.textContent = event.text;
    main.appendChild(note);
  }
  item.append(time, main);
  return item;
}

function buildScheduleViewerItem(event) {
  const item = document.createElement("li");
  item.className = [
    "schedule-viewer-item",
    ...scheduleEventClasses(event),
  ].join(" ");
  const time = document.createElement("span");
  time.className = "schedule-viewer-time";
  time.textContent = event.time || "--:--";
  const dot = document.createElement("span");
  dot.className = "schedule-viewer-dot";
  dot.setAttribute("aria-hidden", "true");
  const main = document.createElement("div");
  main.className = "schedule-viewer-main";
  const titleRow = document.createElement("div");
  titleRow.className = "schedule-viewer-title-row";
  const icon = document.createElement("span");
  icon.setAttribute("aria-hidden", "true");
  icon.textContent = scheduleEventIcon(event.action);
  titleRow.appendChild(icon);
  const label = document.createElement("span");
  label.textContent = event.title || "未命名安排";
  titleRow.appendChild(label);
  if (event.internal) {
    titleRow.appendChild(makeScheduleBadge("内部", "is-system"));
  }
  main.appendChild(titleRow);

  let noteText = event.text || "";
  if (!noteText && event.skip_reason) noteText = `跳过原因：${event.skip_reason}`;
  if (!noteText && event.error) noteText = `执行失败：${event.error}`;
  if (noteText) {
    const note = document.createElement("div");
    note.className = "schedule-viewer-note";
    note.textContent = noteText;
    main.appendChild(note);
  }

  const statusText = scheduleStatusLabel(event.status);
  item.append(time, dot, main);
  if (statusText) {
    const status = makeScheduleBadge(
      statusText,
      `schedule-viewer-status is-${event.status}`
    );
    item.appendChild(status);
  }
  return item;
}

function makeScheduleEmpty(title, detail) {
  const empty = document.createElement("li");
  empty.className = "schedule-viewer-empty";
  const strong = document.createElement("strong");
  strong.textContent = title;
  const span = document.createElement("span");
  span.textContent = detail;
  empty.append(strong, span);
  return empty;
}

function renderNotebookDay(dayIndex, { animate = false } = {}) {
  const day = state.scheduleNotebookDays[dayIndex];
  if (!day) return;
  state.scheduleNotebookDay = dayIndex;
  const todayKey = localDateKey();
  const label =
    day.date === todayKey
      ? "今天"
      : day.date === localDateKey(addDays(todayKey, 1))
        ? "明天"
        : formatMonthDay(day.date);
  els.notebookTab.textContent = label;
  els.notebookDate.textContent = `${formatMonthDay(day.date)} · ${weekdayLabel(day.date)}`;
  const events = Array.isArray(day.events) ? day.events : [];
  const fragment = document.createDocumentFragment();
  if (!events.length) {
    const empty = document.createElement("li");
    empty.className = "notebook-empty";
    const strong = document.createElement("strong");
    strong.textContent = `${label}没有安排`;
    const detail = document.createElement("span");
    detail.textContent = "空空的，正好发呆。";
    empty.append(strong, detail);
    fragment.appendChild(empty);
  } else {
    for (const event of events) fragment.appendChild(buildNotebookItem(event));
  }
  els.notebookList.replaceChildren(fragment);
  els.notebookScroll.scrollTop = 0;
  if (animate) {
    els.scheduleNotebook.classList.remove("is-flipping");
    void els.scheduleNotebook.offsetWidth;
    els.scheduleNotebook.classList.add("is-flipping");
  }
}

function renderScheduleViewer() {
  const buttons = els.scheduleViewerTabs.querySelectorAll("button[data-offset]");
  for (const button of buttons) {
    button.classList.toggle(
      "is-active",
      Number(button.dataset.offset) === state.scheduleViewerOffset
    );
  }
  const data = state.scheduleViewerData;
  if (state.scheduleViewerLoading || !data) {
    els.scheduleViewerMeta.textContent = state.scheduleViewerLoading
      ? "正在翻本本…"
      : "";
    els.scheduleViewerDate.replaceChildren();
    els.scheduleViewerList.replaceChildren();
    return;
  }

  const days = Array.isArray(data.days) ? data.days : [];
  const total = days.reduce(
    (sum, day) => sum + (Array.isArray(day.events) ? day.events.length : 0),
    0
  );
  els.scheduleViewerMeta.textContent = `${formatMonthDay(data.start)} - ${formatMonthDay(
    data.end
  )} · 共 ${total} 项安排`;

  const targetKey = localDateKey(addDays(localDateKey(), state.scheduleViewerOffset));
  let day = days.find((entry) => entry.date === targetKey);
  if (!day) {
    day = days[state.scheduleViewerOffset + 1] || null;
  }
  if (!day) {
    els.scheduleViewerDate.replaceChildren();
    els.scheduleViewerList.replaceChildren(
      makeScheduleEmpty("这一天没有安排", "换个日期看看吧。")
    );
    return;
  }

  const label =
    state.scheduleViewerOffset === -1
      ? "昨日"
      : state.scheduleViewerOffset === 0
        ? "今天"
        : state.scheduleViewerOffset === 1
          ? "明天"
          : state.scheduleViewerOffset === 2
            ? "后天"
            : formatMonthDay(day.date);
  const events = Array.isArray(day.events) ? day.events : [];
  const dateTitle = document.createElement("strong");
  dateTitle.textContent = label;
  const dateMeta = document.createElement("span");
  dateMeta.textContent = `${formatMonthDay(day.date)} · ${weekdayLabel(
    day.date
  )} · ${events.length} 项`;
  els.scheduleViewerDate.replaceChildren(dateTitle, dateMeta);

  const fragment = document.createDocumentFragment();
  if (!events.length) {
    fragment.appendChild(
      makeScheduleEmpty(
        `${label}没有安排`,
        "没有要忙的事，可以放心发会儿呆。"
      )
    );
  } else {
    for (const event of events) {
      fragment.appendChild(buildScheduleViewerItem(event));
    }
  }
  els.scheduleViewerList.replaceChildren(fragment);
}

async function openScheduleViewer() {
  if (state.scheduleViewerOpen) return;
  closeScheduleNotebook();
  state.scheduleViewerOpen = true;
  state.scheduleViewerLoading = true;
  state.scheduleViewerOffset = 0;
  state.scheduleViewerData = null;
  const token = ++state.scheduleViewerToken;
  els.scheduleViewer.hidden = false;
  renderScheduleViewer();
  els.scheduleViewerClose.focus({ preventScroll: true });

  const today = new Date();
  const start = localDateKey(addDays(today, -1));
  const end = localDateKey(addDays(today, 2));
  try {
    const data = await fetchScheduleRange(start, end);
    if (!state.scheduleViewerOpen || token !== state.scheduleViewerToken) return;
    state.scheduleViewerData = data;
    state.scheduleViewerLoading = false;
    renderScheduleViewer();
  } catch (error) {
    if (!state.scheduleViewerOpen || token !== state.scheduleViewerToken) return;
    state.scheduleViewerLoading = false;
    els.scheduleViewerMeta.textContent = "日程读取失败";
    els.scheduleViewerDate.replaceChildren();
    els.scheduleViewerList.replaceChildren(
      makeScheduleEmpty(
        "没翻到日程",
        error.message || "检查一下服务是不是还在运行。"
      )
    );
  }
}

function closeScheduleViewer() {
  if (!state.scheduleViewerOpen) return;
  state.scheduleViewerOpen = false;
  state.scheduleViewerToken += 1;
  state.scheduleViewerLoading = false;
  els.scheduleViewer.hidden = true;
  els.scheduleBtn.focus({ preventScroll: true });
}

function openDebugViewer() {
  if (els.debugWindowApp) {
    els.debugWindowApp.replaceChildren();
    const randomOption = document.createElement("option");
    randomOption.value = "";
    randomOption.textContent = "🎲 随机已启用窗口";
    els.debugWindowApp.appendChild(randomOption);
    for (const app of state.headWindowApps.values()) {
      if (app.enabled === false) continue;
      const option = document.createElement("option");
      option.value = app.id;
      option.textContent = app.title || app.id;
      els.debugWindowApp.appendChild(option);
    }
  }
  els.debugViewer.hidden = false;
  els.debugClose.focus({ preventScroll: true });
}

function closeDebugViewer() {
  if (els.debugViewer.hidden) return;
  els.debugViewer.hidden = true;
  els.debugBtn.focus({ preventScroll: true });
}

async function requestDebugEvent(kind, options = {}) {
  const labels = {
    browse: "自己翻看日程本",
    random_action: "自己做个随机动作",
    music: "播放音乐",
    video: "播放视频",
    wallpaper: "自己换背景",
    window: "打开头顶窗口",
    refresh_static: "更新静态壁纸",
  };
  try {
    const result = await fetchJSON("/api/debug/events/request", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        kind,
        app_id: options.appId || null,
        delay_sec: Number.isFinite(Number(options.delaySec)) ? Number(options.delaySec) : 5,
        refresh_static: Boolean(options.refreshStatic),
      }),
    });
    const delay = Number(options.delaySec ?? 5);
    showToast(`${delay} 秒后${labels[kind] || "执行调试动作"}`, "info", 2400);
    return result;
  } catch (error) {
    showToast(error.message || "调试事件请求失败", "error", 4200);
    return null;
  }
}

function scheduleNotebookSessionActive(token) {
  return state.scheduleNotebookOpen && state.scheduleNotebookSession === token;
}

function waitNotebook(ms, token) {
  return new Promise((resolve) => {
    let elapsed = 0;
    let last = performance.now();
    let timer = 0;
    const entry = { token, finish: null };
    const finish = (value) => {
      clearTimeout(timer);
      const index = state.scheduleNotebookWaiters.indexOf(entry);
      if (index >= 0) state.scheduleNotebookWaiters.splice(index, 1);
      resolve(value);
    };
    entry.finish = finish;
    state.scheduleNotebookWaiters.push(entry);
    const tick = () => {
      if (!scheduleNotebookSessionActive(token)) {
        finish(false);
        return;
      }
      const now = performance.now();
      if (!state.scheduleNotebookPaused) elapsed += Math.min(100, now - last);
      last = now;
      if (elapsed >= ms) {
        finish(true);
        return;
      }
      timer = setTimeout(tick, 65);
    };
    tick();
  });
}

async function animateNotebookScroll(target, duration, token) {
  const scroll = els.notebookScroll;
  const start = scroll.scrollTop;
  const distance = target - start;
  if (Math.abs(distance) < 0.5) return true;
  const tick = 60;
  let elapsed = 0;
  let previousEased = 0;
  while (elapsed < duration) {
    const ok = await waitNotebook(tick, token);
    if (!ok) return false;
    elapsed += tick;
    const t = Math.min(1, elapsed / duration);
    const eased = t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
    scroll.scrollTop += distance * (eased - previousEased);
    previousEased = eased;
  }
  scroll.scrollTop += distance * (1 - previousEased);
  return true;
}

async function autoScrollNotebook(token) {
  const scroll = els.notebookScroll;
  const max = scroll.scrollHeight - scroll.clientHeight;
  if (max <= 4) {
    return waitNotebook(1900, token);
  }
  const steps = 3;
  for (let index = 1; index <= steps; index += 1) {
    if (!scheduleNotebookSessionActive(token)) return false;
    const target = index === steps ? max : (max / steps) * index;
    if (!(await animateNotebookScroll(target, 1000, token))) return false;
    if (!(await waitNotebook(650, token))) return false;
  }
  return true;
}

async function runNotebookSequence(token) {
  const days = state.scheduleNotebookDays;
  if (!days.length) {
    closeScheduleNotebook();
    return;
  }
  for (let dayIndex = 0; dayIndex < days.length; dayIndex += 1) {
    if (!scheduleNotebookSessionActive(token)) return;
    renderNotebookDay(dayIndex, { animate: dayIndex > 0 });
    if (!(await waitNotebook(dayIndex === 0 ? 650 : 420, token))) return;
    if (!(await autoScrollNotebook(token))) return;
    if (!(await waitNotebook(720, token))) return;
  }
  if (scheduleNotebookSessionActive(token)) {
    closeScheduleNotebook();
  }
}

function updateNotebookPause() {
  if (!state.scheduleNotebookOpen) {
    state.scheduleNotebookPaused = false;
    return;
  }
  state.scheduleNotebookPaused =
    state.scheduleNotebookHovered ||
    Boolean(state.scheduleNotebookPausedByTouch);
}

function canBrowseSchedule() {
  if (!renderer || state.nightActive || state.sleeping) return false;
  if (renderer.mode !== "idle") return false;
  if (document.visibilityState !== "visible") return false;
  if (state.chatOpen || state.scheduleViewerOpen) return false;
  if (state.sending || state.whispering || state.localBusy || state.busy) return false;
  if (state.isPointerDown || physics.active) return false;
  if (!els.bubble.hidden) return false;
  if (!els.memeViewer.hidden) return false;
  return true;
}

async function openScheduleNotebook() {
  if (state.scheduleNotebookOpen) return true;
  if (!canBrowseSchedule()) return false;
  return openHeadWindow({
    app_id: "schedule-notebook",
    title: "翻看日程本",
    ttl_sec: Number(state.headWindowConfig?.ttl_sec) || 60,
  });
}

async function mountScheduleNotebookContent() {
  const token = ++state.scheduleNotebookSession;
  state.scheduleNotebookOpen = true;
  state.scheduleNotebookPaused = false;
  state.scheduleNotebookHovered = false;
  state.scheduleNotebookPausedByTouch = false;
  state.scheduleNotebookData = null;
  state.scheduleNotebookDays = [];
  state.scheduleNotebookDay = 0;
  els.scheduleNotebook.hidden = true;
  if (renderer && !state.nightActive && !state.sleeping) renderer.playThinking();

  const today = new Date();
  const start = localDateKey(today);
  const end = localDateKey(addDays(today, 1));
  try {
    const data = await fetchScheduleRange(start, end);
    if (token !== state.scheduleNotebookSession || !state.scheduleNotebookOpen) {
      return false;
    }
    const days = Array.isArray(data.days) ? data.days : [];
    if (!days.some((day) => Array.isArray(day.events) && day.events.length)) {
      return false;
    }
    state.scheduleNotebookData = data;
    state.scheduleNotebookDays = days;
    els.scheduleNotebook.hidden = false;
    renderNotebookDay(0);
    renderer?.updateBubbleSide();
    void runNotebookSequence(token);
    return true;
  } catch (error) {
    return false;
  }
}

function cleanupScheduleNotebook({ restoreIdle = true } = {}) {
  const wasOpen = state.scheduleNotebookOpen;
  state.scheduleNotebookOpen = false;
  state.scheduleNotebookSession += 1;
  for (const waiter of state.scheduleNotebookWaiters.splice(0)) {
    waiter.finish(false);
  }
  if (els.scheduleNotebook) {
    els.scheduleNotebook.hidden = true;
    els.scheduleNotebook.classList.remove("is-below", "is-flipping");
  }
  state.scheduleNotebookPaused = false;
  state.scheduleNotebookHovered = false;
  state.scheduleNotebookPausedByTouch = false;
  if (
    wasOpen &&
    restoreIdle &&
    renderer &&
    renderer.mode === "thinking" &&
    !state.nightActive &&
    !state.sleeping
  ) {
    renderer.playIdle();
  }
  renderer?.updateBubbleSide();
}

function closeScheduleNotebook({ restoreIdle = true, reason = "" } = {}) {
  if (state.headWindowOpen && state.headWindowApp?.id === "schedule-notebook") {
    closeHeadWindow({ restoreIdle, reason });
    return;
  }
  cleanupScheduleNotebook({ restoreIdle });
}

/* -------------------------------------------------------------------------
 * Random actions
 * ---------------------------------------------------------------------- */
function pickRandomAction() {
  const categories = state.initial.categories.filter(
    (category) => Array.isArray(category.actions) && category.actions.length
  );
  if (!categories.length) return null;
  const total = categories.reduce(
    (sum, category) => sum + Math.max(1, Number(category.weight) || 1),
    0
  );
  let roll = Math.random() * total;
  let chosen = categories[categories.length - 1];
  for (const category of categories) {
    roll -= Math.max(1, Number(category.weight) || 1);
    if (roll <= 0) {
      chosen = category;
      break;
    }
  }
  const names = (chosen.actions || []).filter((name) => renderer.hasClip(name));
  if (!names.length) return null;
  let name = names[Math.floor(Math.random() * names.length)];
  if (names.length > 1 && name === state.lastRandomAction) {
    name = names[(names.indexOf(name) + 1) % names.length];
  }
  state.lastRandomAction = name;
  return name;
}

function triggerRandomAction({ silent = false } = {}) {
  if (!renderer) return;
  if (state.nightActive) {
    if (!silent) void notifyDisturb("action");
    return;
  }
  if (renderer.mode === "drag") return;
  if (state.sending || state.whispering) {
    if (!silent) showToast("她正在想事情，稍等一下");
    return;
  }
  if (state.scheduleNotebookOpen) {
    closeScheduleNotebook({ restoreIdle: false });
  }
  const name = pickRandomAction();
  if (!name) {
    if (!silent) showToast("还没有可用的动作素材");
    return;
  }
  renderer.playAction(name, { source: "random" });
}

/* -------------------------------------------------------------------------
 * Head-top window host
 * ---------------------------------------------------------------------- */
function normalizeHeadWindowKind(kind) {
  const text = String(kind || "iframe").trim().toLowerCase();
  if (["music", "audio"].includes(text)) return "media";
  if (text === "video") return "media";
  if (["web", "link", "url", "page", "html", "game"].includes(text)) return "iframe";
  if (["dom", "iframe", "media"].includes(text)) return text;
  return "iframe";
}

function resolveHeadWindowSource(source) {
  const text = String(source || "").trim();
  if (!text) return "";
  if (/^[a-zA-Z][a-zA-Z0-9+.-]*:/.test(text) || text.startsWith("//") || text.startsWith("/")) {
    return text;
  }
  const normalized = text.replace(/\\/g, "/").replace(/^\.?\//, "");
  return `/api/headwindow/local/${normalized
    .split("/")
    .map((part) => encodeURIComponent(part))
    .join("/")}`;
}

function headWindowIframeAllow(app) {
  if (app.allow) return String(app.allow);
  return [
    "autoplay",
    "fullscreen",
    "picture-in-picture",
    "encrypted-media",
    "clipboard-read",
    "clipboard-write",
    "gamepad",
    "camera",
    "microphone",
    "geolocation",
    "payment",
    "display-capture",
    "web-share",
    "xr-spatial-tracking",
  ].join("; ");
}

function registerHeadWindowApp(app) {
  if (!app || !app.id) return;
  const kind = normalizeHeadWindowKind(app.kind);
  state.headWindowApps.set(String(app.id), {
    ...app,
    id: String(app.id),
    kind,
    title: String(app.title || app.id),
  });
}

function registerHeadWindowBuiltins() {
  registerHeadWindowApp({
    id: "schedule-notebook",
    title: "翻看日程本",
    kind: "dom",
    width: 340,
    height: 260,
    element: () => els.scheduleNotebook,
    mount: () => mountScheduleNotebookContent(),
    unmount: (options) => cleanupScheduleNotebook(options || {}),
  });
  registerHeadWindowApp({
    id: "wallpaper-lottery",
    title: "换背景",
    kind: "dom",
    width: 300,
    height: 190,
    element: () => els.wallpaperLottery,
    mount: (context) => mountWallpaperLotteryContent(context?.payload || {}),
    unmount: () => cleanupWallpaperLottery(),
  });
}

function registerConfiguredHeadWindowApps(config) {
  const apps = Array.isArray(config?.apps) ? config.apps : [];
  for (const app of apps) {
    if (!app?.id) continue;
    // Built-in DOM hosts are always authoritative for these ids.
    if (state.headWindowApps.has(String(app.id))) continue;
    registerHeadWindowApp({
      ...app,
      source: resolveHeadWindowSource(app.source || app.url || app.src),
    });
  }
}

function defaultHeadWindowTtlMs() {
  const seconds = Number(state.headWindowConfig?.ttl_sec);
  return Math.max(1, Number.isFinite(seconds) && seconds > 0 ? seconds : 60) * 1000;
}

function clearHeadWindowTtl() {
  clearTimeout(state.headWindowTtlTimer);
  state.headWindowTtlTimer = null;
}

function scheduleHeadWindowTtl(ttlSeconds) {
  clearHeadWindowTtl();
  const seconds = Number(ttlSeconds);
  const ms = Number.isFinite(seconds) && seconds > 0 ? seconds * 1000 : defaultHeadWindowTtlMs();
  state.headWindowTtlTimer = setTimeout(() => {
    if (state.headWindowOpen) closeHeadWindow({ reason: "ttl" });
  }, ms);
}

function positionHeadWindow() {
  if (!state.headWindowOpen || !els.headWindow) return;
  const app = state.headWindowApp || {};
  const host = els.headWindow;
  const body = els.headWindowBody;
  const margin = 10;
  const gap = 10;
  const minBodyHeight = 96;
  const minBodyWidth = 160;

  const requestedWidth = Math.max(minBodyWidth, Number(app.width) || 320);
  const requestedHeight = Math.max(minBodyHeight, Number(app.height) || 240);
  // 用视口短边作基准限制头顶窗口，手机/平板上不会因为原始尺寸过大而被迫掉到脚下。
  const shortSide = Math.min(window.innerWidth, window.innerHeight);
  const maxHostSide = Math.max(180, shortSide * 0.8);
  const maxHostWidth = Math.max(120, Math.min(window.innerWidth - margin * 2, maxHostSide));
  const maxHostHeight = Math.max(120, Math.min(window.innerHeight - margin * 2, maxHostSide));
  const bar = host.querySelector(".head-window-bar");
  const chrome = Math.max(0, (bar ? bar.offsetHeight : 38) + 2);
  const maxBodyHeight = Math.max(minBodyHeight, maxHostHeight - chrome);

  let scale = Math.min(1, maxHostWidth / requestedWidth, maxBodyHeight / requestedHeight);
  let width = Math.min(maxHostWidth, Math.max(minBodyWidth, requestedWidth * scale));
  let height = Math.min(maxBodyHeight, Math.max(minBodyHeight, requestedHeight * scale));

  const pet = els.pet.getBoundingClientRect();
  const aboveBody = pet.top - margin - gap - chrome;
  const belowBody = window.innerHeight - pet.bottom - margin - gap - chrome;
  const leftSpace = pet.left - margin - gap;
  const rightSpace = window.innerWidth - pet.right - margin - gap;
  const sideSpace = Math.max(leftSpace, rightSpace);

  // 优先头顶；头顶放不下时优先侧边，最后才退到脚下。
  let placement = "above";
  if (aboveBody < minBodyHeight) {
    const sideScale = Math.min(scale, Math.max(0, sideSpace) / requestedWidth);
    const sideFits = sideSpace >= minBodyWidth && requestedHeight * sideScale >= minBodyHeight;
    if (sideFits) {
      placement = "side";
    } else if (belowBody >= minBodyHeight) {
      placement = "below";
    } else {
      placement = aboveBody >= belowBody ? "above" : "below";
    }
  }

  if (placement === "side") {
    const fitScale = Math.min(scale, Math.max(0, sideSpace) / requestedWidth);
    width = Math.max(minBodyWidth, requestedWidth * fitScale);
    height = Math.max(minBodyHeight, requestedHeight * fitScale);
  } else {
    const available = Math.max(0, placement === "above" ? aboveBody : belowBody);
    if (available < height) {
      const fitScale = Math.min(1, available / requestedHeight);
      width = Math.max(minBodyWidth, requestedWidth * fitScale);
      height = Math.max(minBodyHeight, requestedHeight * fitScale);
    }
  }
  width = Math.min(width, maxHostWidth);
  height = Math.min(height, maxBodyHeight);

  host.style.width = `${Math.round(width)}px`;
  if (app.kind === "dom") {
    body.style.height = "";
    body.style.maxHeight = `${Math.round(height)}px`;
  } else {
    body.style.height = `${Math.round(height)}px`;
    body.style.maxHeight = "";
  }

  const actualWidth = host.offsetWidth || width;
  const actualHeight = host.offsetHeight || chrome + height;
  let left;
  let top;
  if (placement === "above") {
    left = pet.left + pet.width / 2 - actualWidth / 2;
    top = pet.top - actualHeight - gap;
  } else if (placement === "below") {
    left = pet.left + pet.width / 2 - actualWidth / 2;
    top = pet.bottom + gap;
  } else {
    left = rightSpace >= leftSpace ? pet.right + gap : pet.left - gap - actualWidth;
    top = pet.top - 8;
  }
  left = clamp(left, margin, Math.max(margin, window.innerWidth - actualWidth - margin));
  top = clamp(top, margin, Math.max(margin, window.innerHeight - actualHeight - margin));
  host.style.left = `${Math.round(left)}px`;
  host.style.top = `${Math.round(top)}px`;
  host.dataset.placement = placement;
}

function headWindowClosedExternal() {
  if (!els.headWindowExternal) return;
  els.headWindowExternal.hidden = true;
  els.headWindowExternal.href = "#";
}

function mountIframeWindow(app) {
  const source = resolveHeadWindowSource(app.source || app.url || app.src);
  if (!source) return false;
  const frame = document.createElement("iframe");
  frame.className = "head-window-frame";
  frame.src = source;
  frame.allow = headWindowIframeAllow(app);
  frame.loading = "eager";
  frame.referrerPolicy = "no-referrer-when-downgrade";
  frame.addEventListener("load", () => {
    if (state.headWindowOpen) positionHeadWindow();
  });
  els.headWindowBody.appendChild(frame);
  if (els.headWindowExternal) {
    els.headWindowExternal.href = source;
    els.headWindowExternal.hidden = false;
  }
  return true;
}

function mountMusicVisualizerWindow(app, source) {
  const visualizerUrl = new URL("/static/music-visualizer/index.html", window.location.origin);
  visualizerUrl.searchParams.set("src", source);
  visualizerUrl.searchParams.set("v", "0.5.1.9");
  const title = String(app.title || "音乐");
  visualizerUrl.searchParams.set("title", title);
  const frame = document.createElement("iframe");
  frame.className = "head-window-frame head-window-visualizer-frame";
  frame.src = visualizerUrl.toString();
  frame.title = `${title} · 频谱`;
  frame.allow = headWindowIframeAllow(app);
  frame.loading = "eager";
  frame.referrerPolicy = "no-referrer-when-downgrade";
  frame.addEventListener("load", () => {
    if (state.headWindowOpen) positionHeadWindow();
  });
  els.headWindowBody.className = "head-window-body is-iframe is-visualizer";
  els.headWindowBody.appendChild(frame);
  if (els.headWindowExternal) {
    els.headWindowExternal.href = source;
    els.headWindowExternal.hidden = false;
  }
  return true;
}

function mountMediaWindow(app) {
  const source = resolveHeadWindowSource(app.source || app.url || app.src);
  if (!source) return false;
  const mediaType =
    app.media_type === "video" || /\.(mp4|webm|ogv|mov|m4v)(\?|#|$)/i.test(source)
      ? "video"
      : "audio";
  if (mediaType === "audio" && app.visualizer !== false) {
    return mountMusicVisualizerWindow(app, source);
  }
  const media = document.createElement(mediaType);
  media.className = "head-window-media";
  media.src = source;
  media.controls = true;
  media.preload = "metadata";
  media.playsInline = true;
  if (mediaType === "video") media.muted = Boolean(app.muted);
  media.autoplay = app.autoplay !== false;
  const fallback = document.createElement("a");
  fallback.className = "head-window-media-fallback";
  fallback.href = source;
  fallback.target = "_blank";
  fallback.rel = "noopener noreferrer";
  fallback.textContent = "自动播放被浏览器拦截了，点这里打开/播放";
  fallback.hidden = true;
  media.addEventListener("error", () => {
    fallback.hidden = false;
  });
  els.headWindowBody.appendChild(media);
  els.headWindowBody.appendChild(fallback);
  state.headWindowMedia = media;
  if (els.headWindowExternal) {
    els.headWindowExternal.href = source;
    els.headWindowExternal.hidden = false;
  }
  if (app.autoplay !== false) {
    const tryPlay = async (muted) => {
      media.muted = Boolean(muted) || Boolean(app.muted);
      try {
        await media.play();
        return true;
      } catch {
        return false;
      }
    };
    void tryPlay(Boolean(app.muted)).then(async (played) => {
      if (played) return;
      if (!app.muted && mediaType === "video" && (await tryPlay(true))) return;
      fallback.hidden = false;
    });
  }
  return true;
}

async function openHeadWindow({ app_id, title, payload = {}, ttl_sec, animation } = {}) {
  const app = state.headWindowApps.get(String(app_id || ""));
  if (!app || app.enabled === false) {
    showToast("没有找到这个头顶窗口", "error", 3600);
    return false;
  }
  if (state.headWindowOpen) {
    closeHeadWindow({ restoreIdle: false });
  }
  state.headWindowAnimation = null;
  const commandToken = ++state.headWindowToken;
  state.headWindowOpen = true;
  state.headWindowCommand = {
    app_id: app.id,
    title: String(title || app.title || app.id),
    payload: payload && typeof payload === "object" ? payload : {},
    animation: animation ? String(animation) : null,
    ttl_sec,
  };
  state.headWindowApp = app;
  state.headWindowPaused = false;
  els.headWindow.hidden = false;
  els.headWindowTitle.textContent = state.headWindowCommand.title;
  headWindowClosedExternal();
  els.headWindowBody.replaceChildren();
  els.headWindowBody.className = `head-window-body is-${app.kind}`;
  els.headWindowBody.style.height = "";
  els.headWindowBody.style.maxHeight = "";
  if (app.kind === "dom") {
    const element = typeof app.element === "function" ? app.element() : app.element;
    if (!element) {
      closeHeadWindow({ restoreIdle: false });
      return false;
    }
    els.headWindowBody.appendChild(element);
  }
  positionHeadWindow();
  let mounted = false;
  try {
    if (app.kind === "dom") {
      mounted = Boolean(await app.mount({ payload: state.headWindowCommand.payload }));
    } else if (app.kind === "iframe") {
      mounted = mountIframeWindow(app);
    } else if (app.kind === "media") {
      mounted = mountMediaWindow(app);
    } else {
      mounted = false;
    }
  } catch (error) {
    console.warn("head window mount failed", error);
    mounted = false;
  }
  if (commandToken !== state.headWindowToken || !state.headWindowOpen) return false;
  if (!mounted) {
    closeHeadWindow({ restoreIdle: false });
    return false;
  }
  requestAnimationFrame(positionHeadWindow);
  scheduleHeadWindowTtl(ttl_sec);
  const reaction = animation ? String(animation).trim() : "";
  state.headWindowAnimation =
    reaction &&
    renderer &&
    !state.nightActive &&
    !state.sleeping &&
    renderer.mode === "idle" &&
    renderer.hasClip(reaction)
      ? reaction
      : null;
  if (state.headWindowAnimation) {
    renderer.playAction(state.headWindowAnimation, { source: "window" });
  }
  return true;
}

function closeHeadWindow({ restoreIdle = true, reason = "" } = {}) {
  if (!state.headWindowOpen && !state.headWindowApp) {
    clearHeadWindowTtl();
    return;
  }
  const app = state.headWindowApp;
  const windowAnimation = state.headWindowAnimation;
  state.headWindowAnimation = null;
  state.headWindowToken += 1;
  clearHeadWindowTtl();
  if (app?.unmount) {
    try {
      app.unmount({ restoreIdle, reason });
    } catch (error) {
      console.warn("head window unmount failed", error);
    }
  }
  if (app?.kind === "dom") {
    const element = typeof app.element === "function" ? app.element() : app.element;
    if (element) {
      element.hidden = true;
      if (els.stage && element.parentElement !== els.stage) {
        els.stage.appendChild(element);
      }
    }
  }
  if (state.headWindowMedia) {
    try {
      state.headWindowMedia.pause();
      state.headWindowMedia.removeAttribute("src");
      state.headWindowMedia.load();
    } catch {
      /* ignore */
    }
    state.headWindowMedia = null;
  }
  state.headWindowOpen = false;
  state.headWindowPaused = false;
  state.headWindowApp = null;
  state.headWindowCommand = null;
  els.headWindow.hidden = true;
  els.headWindowBody.replaceChildren();
  els.headWindowBody.className = "head-window-body";
  els.headWindowBody.style.height = "";
  els.headWindowBody.style.maxHeight = "";
  delete els.headWindow.dataset.placement;
  els.headWindowTitle.textContent = "";
  headWindowClosedExternal();
  if (
    windowAnimation &&
    renderer &&
    renderer.mode === "action" &&
    renderer.actionSource === "window" &&
    !state.nightActive &&
    !state.sleeping
  ) {
    // 动作是窗口的“陪玩/陪听”反应，窗口关了就不要继续做下去。
    renderer.playIdle();
  } else if (
    restoreIdle &&
    renderer &&
    renderer.mode === "thinking" &&
    !state.nightActive &&
    !state.sleeping
  ) {
    renderer.playIdle();
  }
  if (state.wallpaperChanging && app?.id === "wallpaper-lottery") {
    state.wallpaperChanging = false;
  }
}

function handleLatestWindow(data) {
  if (!data || data.id === undefined || data.id === null) return false;
  const id = String(data.id);
  if (id === state.seenWindowId) return false;
  state.seenWindowId = id;
  const created = Number(data.created_at || 0);
  const ttl = Number(data.ttl_sec || state.headWindowConfig?.ttl_sec || 60);
  if (created && ttl > 0 && Date.now() / 1000 > created + ttl) return false;
  if (!isPetReady()) return false;
  void openHeadWindow({
    app_id: data.app_id,
    title: data.title,
    payload: data.payload || {},
    ttl_sec: data.ttl_sec,
    animation: data.animation,
  }).then((opened) => {
    if (!opened && data.app_id === "wallpaper-lottery") {
      state.wallpaperChanging = false;
    }
  });
  return true;
}

function isPetReady() {
  if (!renderer || !renderer.initialized) return false;
  if (document.visibilityState !== "visible") return false;
  if (!els.boot.hidden) return false;
  if (state.nightActive || state.sleeping) return false;
  if (renderer.mode !== "idle") return false;
  if (state.isPointerDown || physics.active) return false;
  if (state.sending || state.whispering || state.localBusy || state.busy) return false;
  if (state.scheduleViewerOpen) return false;
  if (state.headWindowOpen) return false;
  if (state.wallpaperChanging) return false;
  return true;
}

/* -------------------------------------------------------------------------
 * Wallpapers and the head-top lottery
 * ---------------------------------------------------------------------- */
function fallbackToOcean() {
  if (els.wallpaperFrame) {
    els.wallpaperFrame.srcdoc = "";
    els.wallpaperFrame.hidden = true;
  }
  if (els.wallpaperImage) {
    els.wallpaperImage.removeAttribute("src");
    els.wallpaperImage.hidden = true;
  }
  if (els.wallpaperLayer) els.wallpaperLayer.hidden = true;
  if (els.ocean) els.ocean.hidden = false;
  state.wallpaperCurrentId = "builtin.ocean";
}

function waitForImageAsset(image, url, timeoutMs = 3500) {
  if (
    image.getAttribute("src") === url &&
    image.complete &&
    image.naturalWidth > 0
  ) {
    return Promise.resolve(true);
  }
  return new Promise((resolve) => {
    let settled = false;
    const finish = (ok) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      image.removeEventListener("load", onLoad);
      image.removeEventListener("error", onError);
      resolve(ok);
    };
    const onLoad = () => finish(image.naturalWidth > 0);
    const onError = () => finish(false);
    const timer = setTimeout(() => finish(image.naturalWidth > 0), timeoutMs);
    image.addEventListener("load", onLoad);
    image.addEventListener("error", onError);
    image.src = url;
  });
}

async function ensureWallpaperCode(item) {
  if (!item?.code_url) throw new Error("动态壁纸缺少代码地址");
  if (state.wallpaperCodeCache.has(item.id)) {
    return state.wallpaperCodeCache.get(item.id);
  }
  const data = await fetchJSON(item.code_url, { cache: "force-cache" });
  const html = String(data?.html || "");
  if (!html) throw new Error("动态壁纸内容为空");
  state.wallpaperCodeCache.set(item.id, html);
  return html;
}

function waitForFrameDocument(frame, html, timeoutMs = 1800) {
  return new Promise((resolve) => {
    let settled = false;
    const finish = (ok) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      frame.removeEventListener("load", onLoad);
      resolve(ok);
    };
    const onLoad = () => finish(true);
    const timer = setTimeout(() => finish(false), timeoutMs);
    frame.addEventListener("load", onLoad);
    frame.srcdoc = html;
  });
}

async function applyWallpaper(item) {
  const token = ++state.wallpaperApplyToken;
  if (!item || item.preview === "ocean" || item.id === "builtin.ocean") {
    fallbackToOcean();
    return true;
  }
  if (!item.image_url && !item.code_url) {
    fallbackToOcean();
    return true;
  }
  if (els.ocean) els.ocean.hidden = true;
  if (els.wallpaperLayer) els.wallpaperLayer.hidden = false;
  try {
    if (item.kind === "static" && item.image_url) {
      if (els.wallpaperFrame) {
        els.wallpaperFrame.srcdoc = "";
        els.wallpaperFrame.hidden = true;
      }
      if (!els.wallpaperImage) throw new Error("找不到静态壁纸画布");
      els.wallpaperImage.hidden = false;
      const ok = await waitForImageAsset(els.wallpaperImage, item.image_url);
      if (token !== state.wallpaperApplyToken) return false;
      if (!ok) throw new Error("静态壁纸加载失败");
    } else if (item.kind === "dynamic" && item.code_url) {
      const html = await ensureWallpaperCode(item);
      if (token !== state.wallpaperApplyToken) return false;
      if (!els.wallpaperFrame) throw new Error("找不到动态壁纸画布");
      if (els.wallpaperImage) {
        els.wallpaperImage.removeAttribute("src");
        els.wallpaperImage.hidden = true;
      }
      els.wallpaperFrame.hidden = false;
      const ok = await waitForFrameDocument(els.wallpaperFrame, html);
      if (token !== state.wallpaperApplyToken) return false;
      if (!ok) throw new Error("动态壁纸加载超时");
    } else {
      throw new Error("没有可显示的壁纸");
    }
    state.wallpaperCurrentId = item.id;
    return true;
  } catch (error) {
    if (token === state.wallpaperApplyToken) {
      fallbackToOcean();
      showToast(`壁纸没换成：${error.message || error}`, "error", 4600);
    }
    return false;
  }
}

function makeWallpaperLotteryCell(item) {
  const cell = document.createElement("div");
  cell.className = "wallpaper-lottery-cell";
  cell.dataset.id = item.id;
  cell.title = item.title || "壁纸";
  if (item.preview === "ocean" || item.builtin === "ocean" || !item.image_url && !item.code_url) {
    const ocean = document.createElement("div");
    ocean.className = "wallpaper-lottery-ocean";
    cell.appendChild(ocean);
    return cell;
  }
  if (item.kind === "static" && item.image_url) {
    const image = document.createElement("img");
    image.src = item.image_url;
    image.alt = "";
    image.loading = "lazy";
    image.draggable = false;
    cell.appendChild(image);
    return cell;
  }
  const frame = document.createElement("iframe");
  frame.className = "wallpaper-lottery-frame";
  frame.setAttribute("sandbox", "allow-scripts");
  frame.setAttribute("referrerpolicy", "no-referrer");
  frame.setAttribute("scrolling", "no");
  frame.setAttribute("aria-hidden", "true");
  frame.tabIndex = -1;
  cell.classList.add("is-loading");
  cell.appendChild(frame);
  void ensureWallpaperCode(item)
    .then((html) => {
      if (!cell.isConnected) return;
      frame.srcdoc = html;
      cell.classList.remove("is-loading");
    })
    .catch(() => {
      cell.classList.remove("is-loading");
      cell.classList.add("is-missing");
    });
  return cell;
}

function positionWallpaperLottery() {
  if (!els.wallpaperLottery || els.wallpaperLottery.hidden) return;
  // 头顶窗口里由宿主负责排版；不能再套用独立抽奖卡片的 fixed 坐标，
  // 否则残留的 left/top 会把内容推出可视区并触发宿主滚动条。
  if (els.wallpaperLottery.closest(".head-window")) {
    els.wallpaperLottery.style.removeProperty("left");
    els.wallpaperLottery.style.removeProperty("top");
    return;
  }
  const pet = els.pet.getBoundingClientRect();
  const width = els.wallpaperLottery.offsetWidth || 260;
  const height = els.wallpaperLottery.offsetHeight || 140;
  const left = clamp(
    pet.left + pet.width / 2,
    width / 2 + 10,
    Math.max(width / 2 + 10, window.innerWidth - width / 2 - 10)
  );
  const idealBottom = pet.top - 8;
  const top = clamp(idealBottom, height + 10, window.innerHeight - 10);
  els.wallpaperLottery.style.left = `${Math.round(left)}px`;
  els.wallpaperLottery.style.top = `${Math.round(top)}px`;
}

function buildWallpaperLotteryGrid(items) {
  els.wallpaperLotteryGrid.replaceChildren();
  for (const item of items) {
    els.wallpaperLotteryGrid.appendChild(makeWallpaperLotteryCell(item));
  }
}

function openWallpaperLottery(items, { pending = false, refreshStatic = false } = {}) {
  const token = ++state.wallpaperLotteryToken;
  els.wallpaperLottery.hidden = false;
  els.wallpaperLottery.classList.toggle("is-pending", pending);
  els.wallpaperLottery.classList.remove("is-thinking", "is-resolved");
  els.wallpaperLotteryTitle.textContent = pending
    ? refreshStatic
      ? "翻找新壁纸"
      : "准备抽奖"
    : "换背景";
  els.wallpaperLotteryResult.textContent = pending
    ? refreshStatic
      ? "正在同步更新静态壁纸…"
      : "正在准备图库…"
    : "转起来啦…";
  buildWallpaperLotteryGrid(items);
  requestAnimationFrame(positionWallpaperLottery);
  return token;
}

function cleanupWallpaperLottery() {
  state.wallpaperLotteryToken += 1;
  if (!els.wallpaperLottery) return;
  els.wallpaperLottery.hidden = true;
  els.wallpaperLottery.classList.remove("is-pending", "is-thinking", "is-resolved");
  els.wallpaperLotteryGrid.replaceChildren();
  if (state.wallpaperChanging) state.wallpaperChanging = false;
}

function closeWallpaperLottery() {
  if (state.headWindowOpen && state.headWindowApp?.id === "wallpaper-lottery") {
    closeHeadWindow({ restoreIdle: true });
    return;
  }
  cleanupWallpaperLottery();
}

async function runWallpaperLottery(items, selected, token) {
  if (token !== state.wallpaperLotteryToken) return false;
  buildWallpaperLotteryGrid(items);
  els.wallpaperLottery.classList.remove("is-pending");
  els.wallpaperLottery.classList.add("is-thinking");
  els.wallpaperLotteryTitle.textContent = "换背景";
  els.wallpaperLotteryResult.textContent = "转起来啦…";
  requestAnimationFrame(positionWallpaperLottery);
  await sleep(380);
  if (token !== state.wallpaperLotteryToken) return false;
  const cells = Array.from(
    els.wallpaperLotteryGrid.querySelectorAll(".wallpaper-lottery-cell")
  );
  if (!cells.length) return false;
  let previous = null;
  for (let step = 0; step < 18; step += 1) {
    if (token !== state.wallpaperLotteryToken) return false;
    if (previous) previous.classList.remove("is-win");
    const cell = cells[Math.floor(Math.random() * cells.length)];
    cell.classList.add("is-win");
    previous = cell;
    els.wallpaperLotteryResult.textContent = `抽取中… ${step + 1}/18`;
    await sleep(45 + step * 9);
  }
  if (previous) previous.classList.remove("is-win");
  const winner =
    cells.find((cell) => cell.dataset.id === selected?.id) || cells[0];
  winner.classList.add("is-win");
  els.wallpaperLottery.classList.remove("is-thinking");
  els.wallpaperLottery.classList.add("is-resolved");
  els.wallpaperLotteryResult.textContent = `抽中：${selected?.title || winner.title || "这张"}`;
  await sleep(760);
  return token === state.wallpaperLotteryToken;
}

function celebrateWallpaperChange() {
  if (!renderer || renderer.sleeping) return false;
  if (renderer.mode !== "thinking" && renderer.mode !== "idle") return false;
  if (state.sending || state.whispering || state.busy) return false;
  const name = WALLPAPER_SUCCESS_ACTIONS.find((candidate) => renderer.hasClip(candidate));
  if (!name) return false;
  return renderer.playAction(name, { source: "wallpaper" });
}

async function mountWallpaperLotteryContent(payload = {}) {
  const items = Array.isArray(payload.items)
    ? payload.items
    : Array.isArray(state.wallpaper?.items)
      ? state.wallpaper.items
      : [];
  const selected = payload.selected || payload.current;
  if (!items.length || !selected) {
    cleanupWallpaperLottery();
    return false;
  }
  state.wallpaperChanging = true;
  const token = openWallpaperLottery(items, {
    pending: true,
    refreshStatic: Boolean(payload.refresh),
  });
  if (renderer && !state.nightActive && !state.sleeping) renderer.playThinking();
  void (async () => {
    const completed = await runWallpaperLottery(items, selected, token);
    if (!completed) return;
    state.wallpaper = {
      ...(state.wallpaper || {}),
      current: payload.current || selected,
      items,
    };
    const applied = await applyWallpaper(selected);
    if (payload.refresh && payload.refresh.ok === false) {
      showToast("静态壁纸刷新失败，先用现有图库抽", "error", 5000);
    }
    await sleep(900);
    if (token === state.wallpaperLotteryToken) {
      if (state.headWindowApp?.id === "wallpaper-lottery") {
        closeHeadWindow({ restoreIdle: false });
      } else {
        cleanupWallpaperLottery();
      }
    }
    if (applied) celebrateWallpaperChange();
    if (
      renderer &&
      !state.sending &&
      !state.whispering &&
      !state.busy &&
      (renderer.mode === "thinking" || renderer.mode === "idle")
    ) {
      renderer.playIdle();
    }
  })();
  return true;
}

/* -------------------------------------------------------------------------
 * Messages and bubbles
 * ---------------------------------------------------------------------- */
function isNearBottom() {
  return (
    els.chatList.scrollHeight - els.chatList.scrollTop - els.chatList.clientHeight < 90
  );
}

function scrollChatToBottom(force = false) {
  if (!state.chatOpen) return;
  if (!force && !isNearBottom()) return;
  requestAnimationFrame(() => {
    els.chatList.scrollTop = els.chatList.scrollHeight;
  });
}

function makeMessageElement(msg, { pending = false } = {}) {
  const row = document.createElement("div");
  row.className = `msg ${msg.role}${pending ? " is-pending" : ""}`;
  if (msg.id) row.dataset.id = String(msg.id);
  const inner = document.createElement("div");
  inner.className = "msg-inner";
  const text = document.createElement("div");
  text.className = "msg-text";
  text.textContent = msg.content || "";
  const foot = document.createElement("div");
  foot.className = "msg-foot";

  let memeButton = null;
  if (msg.role === "assistant" && msg.meme) {
    const url = memeUrl(msg.meme);
    memeButton = document.createElement("button");
    memeButton.type = "button";
    memeButton.className = "msg-meme-btn";
    memeButton.title = "查看表情包大图";
    memeButton.setAttribute("aria-label", `查看表情包：${msg.meme}`);
    const img = document.createElement("img");
    img.className = "msg-meme";
    img.src = url;
    img.alt = msg.meme;
    img.loading = "lazy";
    img.addEventListener("error", () => {
      memeButton.hidden = true;
    });
    memeButton.appendChild(img);
    memeButton.addEventListener("click", () => openMemeViewer(url, msg.meme));
  }

  if (msg.role === "assistant" && !pending) {
    const replay = document.createElement("button");
    replay.type = "button";
    replay.className = "replay-btn";
    replay.title = "再念一遍";
    replay.setAttribute("aria-label", "再念一遍");
    replay.textContent = "🔊";
    replay.addEventListener("click", () => {
      speakText(msg.content, { force: true });
    });
    foot.appendChild(replay);
  }

  const time = document.createElement("time");
  if (pending) {
    time.textContent = "发送中…";
  } else {
    const ts = Number(msg.created_at) || Date.now() / 1000;
    time.dateTime = new Date(ts * 1000).toISOString();
    time.textContent = formatClock(ts);
    time.title = new Date(ts * 1000).toLocaleString("zh-CN");
  }
  foot.appendChild(time);
  inner.appendChild(text);
  if (memeButton) inner.appendChild(memeButton);
  inner.appendChild(foot);
  row.appendChild(inner);
  return row;
}

function appendMessageToUI(msg, { pending = false } = {}) {
  const element = makeMessageElement(msg, { pending });
  if (els.chatEmpty.parentNode === els.chatList) {
    els.chatEmpty.remove();
  }
  els.chatEmpty.hidden = true;
  // Keep confirmed messages in id order; the optimistic pending message stays last.
  let inserted = false;
  if (msg.id) {
    const children = els.chatList.querySelectorAll(".msg[data-id]");
    for (const child of children) {
      if (Number(child.dataset.id) > Number(msg.id)) {
        els.chatList.insertBefore(element, child);
        inserted = true;
        break;
      }
    }
  }
  if (!inserted) {
    if (state.pending?.element && state.pending.element.parentNode === els.chatList) {
      els.chatList.insertBefore(element, state.pending.element);
    } else {
      els.chatList.appendChild(element);
    }
  }
  return element;
}

function updateEmptyChat() {
  const hasContent = state.messages.length > 0 || Boolean(state.pending?.element);
  els.chatEmpty.hidden = hasContent;
  if (!hasContent) {
    if (els.chatEmpty.parentNode !== els.chatList) {
      els.chatList.appendChild(els.chatEmpty);
    }
  } else if (els.chatEmpty.parentNode === els.chatList) {
    els.chatEmpty.remove();
  }
}

function renderAllMessages() {
  els.chatList.replaceChildren();
  const sorted = state.messages.slice().sort((a, b) => Number(a.id) - Number(b.id));
  if (!sorted.length && !state.pending?.element) {
    els.chatList.appendChild(els.chatEmpty);
    els.chatEmpty.hidden = false;
  } else {
    els.chatEmpty.hidden = true;
    for (const msg of sorted) {
      els.chatList.appendChild(makeMessageElement(msg));
    }
    if (state.pending?.element) {
      els.chatList.appendChild(state.pending.element);
    }
  }
  updateChatMeta();
}

function addMessage(msg, { forceScroll = false } = {}) {
  if (!msg || !Number(msg.id)) return false;
  if (state.messages.some((existing) => Number(existing.id) === Number(msg.id))) {
    return false;
  }
  const wasNearBottom = isNearBottom();
  if (
    state.pending &&
    msg.role === "user" &&
    msg.content === state.pending.text
  ) {
    removePendingElement();
  }
  state.messages.push(msg);
  state.messages.sort((a, b) => Number(a.id) - Number(b.id));
  state.lastMessageId = Math.max(state.lastMessageId, Number(msg.id));
  appendMessageToUI(msg);
  updateChatMeta();
  if (state.chatOpen && (forceScroll || wasNearBottom)) {
    scrollChatToBottom(true);
  }
  return true;
}

function removePendingElement() {
  if (!state.pending) return;
  if (state.pending.element && state.pending.element.parentNode) {
    state.pending.element.remove();
  }
  state.pending = null;
  updateEmptyChat();
}

function syncBubbleHeight() {
  state.bubbleHeight = els.bubble.offsetHeight || 0;
  renderer?.updateBubbleSide();
}

function setBubbleMeme(name) {
  const key = String(name || "").trim();
  els.bubbleMeme.onload = null;
  els.bubbleMeme.onerror = null;
  if (!key) {
    els.bubbleMeme.hidden = true;
    els.bubbleMeme.removeAttribute("src");
    els.bubbleMeme.alt = "";
    els.bubble.classList.remove("has-meme");
    return;
  }
  els.bubble.classList.add("has-meme");
  els.bubbleMeme.onload = syncBubbleHeight;
  els.bubbleMeme.onerror = () => {
    els.bubbleMeme.hidden = true;
    els.bubble.classList.remove("has-meme");
    syncBubbleHeight();
  };
  els.bubbleMeme.alt = key;
  els.bubbleMeme.src = memeUrl(key);
  els.bubbleMeme.hidden = false;
}

function showBubble(msg) {
  if (!msg) return;
  if (state.scheduleNotebookOpen) {
    closeScheduleNotebook({ restoreIdle: false });
  }
  state.currentBubbleText = msg.content || "";
  state.currentBubbleKind = msg.kind || "chat";
  setBubbleMeme(msg.meme);
  els.bubbleText.textContent = state.currentBubbleText;
  els.bubble.classList.toggle("is-whisper", msg.kind === "whisper");
  els.bubble.hidden = false;
  els.bubble.style.animation = "none";
  void els.bubble.offsetWidth;
  els.bubble.style.animation = "";
  syncBubbleHeight();
  clearTimeout(bubbleTimer);
  bubbleTimer = setTimeout(() => {
    hideBubble();
  }, msg.kind === "whisper" ? 15000 : 20000);
}

function hideBubble() {
  clearTimeout(bubbleTimer);
  els.bubble.hidden = true;
  els.bubble.style.removeProperty("--bubble-shift");
  state.currentBubbleText = "";
  state.currentBubbleKind = "";
}

function handleIncomingBubble(msg, { source = "state" } = {}) {
  if (!msg || !Number(msg.id)) return false;
  if (Number(msg.id) === Number(state.seenBubbleId)) return false;
  state.seenBubbleId = Number(msg.id);
  showBubble(msg);
  if (msg.action && renderer?.hasClip(msg.action)) {
    renderer.playAction(msg.action, { source });
  } else if (
    renderer &&
    renderer.mode !== "wake" &&
    renderer.mode !== "sleep" &&
    renderer.mode !== "sleep-start"
  ) {
    renderer.playIdle();
  }
  if (msg.kind === "whisper") {
    autoSpeakBubble(msg);
  }
  return true;
}

/* -------------------------------------------------------------------------
 * Chat
 * ---------------------------------------------------------------------- */
function updateChatOpenState(open) {
  state.chatOpen = open;
  els.chatPanel.hidden = !open;
  const label = els.historyBtn.querySelector("span");
  if (label) label.textContent = open ? "收起记录" : "对话记录";
  els.historyBtn.classList.toggle("is-open", open);
  if (open) {
    requestAnimationFrame(() => scrollChatToBottom(true));
  }
}

function openChat() {
  if (state.scheduleNotebookOpen) closeScheduleNotebook();
  if (!state.chatOpen) updateChatOpenState(true);
}

function closeChat() {
  if (state.chatOpen) updateChatOpenState(false);
}

function toggleChat() {
  updateChatOpenState(!state.chatOpen);
}

/* -------------------------------------------------------------------------
 * Voice input
 * ---------------------------------------------------------------------- */
function pickRecordingMime() {
  if (!window.MediaRecorder || !MediaRecorder.isTypeSupported) return "";
  const candidates = [
    "audio/webm;codecs=opus",
    "audio/webm",
    "audio/mp4",
    "audio/ogg;codecs=opus",
  ];
  return candidates.find((type) => MediaRecorder.isTypeSupported(type)) || "";
}

function stopMicTracks() {
  if (!mic.stream) return;
  for (const track of mic.stream.getTracks()) {
    try {
      track.stop();
    } catch {
      /* already stopped */
    }
  }
  mic.stream = null;
}

function clearMicTimer() {
  if (mic.stopTimer) {
    clearTimeout(mic.stopTimer);
    mic.stopTimer = null;
  }
}

async function startMicRecording() {
  if (state.micRecording || state.micTranscribing) return;
  state.micRecording = true;
  state.micTranscribing = false;
  mic.chunks = [];
  mic.cancelled = false;
  mic.startedAt = Date.now();
  mic.recorder = null;
  updateMicUI();
  updateStatus();
  showToast("我在听，再点一下麦克风结束", "info", 2400);

  try {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        echoCancellation: true,
        noiseSuppression: true,
        autoGainControl: true,
      },
    });
    if (!state.micRecording) {
      stream.getTracks().forEach((track) => track.stop());
      return;
    }
    mic.stream = stream;
    const mime = pickRecordingMime();
    let recorder;
    try {
      recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
    } catch {
      recorder = new MediaRecorder(stream);
    }
    mic.recorder = recorder;
    recorder.addEventListener("dataavailable", (event) => {
      if (event.data && event.data.size) mic.chunks.push(event.data);
    });
    recorder.addEventListener(
      "stop",
      () => {
        stopMicTracks();
        clearMicTimer();
        mic.recorder = null;
        const chunks = mic.chunks.slice();
        mic.chunks = [];
        const cancelled = mic.cancelled;
        mic.cancelled = false;
        state.micRecording = false;
        updateMicUI();
        updateStatus();
        if (cancelled) return;
        if (!chunks.length) {
          showToast("没录到声音，再试一次吧", "error", 3600);
          return;
        }
        const type = recorder.mimeType || mime || "audio/webm";
        void transcribeAudioBlob(new Blob(chunks, { type }));
      },
      { once: true }
    );
    recorder.start(250);
    const limitMs = Math.max(5, state.asrMaxSeconds) * 1000;
    mic.stopTimer = setTimeout(() => {
      if (state.micRecording) stopMicRecording(true);
    }, limitMs);
  } catch (error) {
    state.micRecording = false;
    stopMicTracks();
    clearMicTimer();
    mic.recorder = null;
    updateMicUI();
    updateStatus();
    if (error.name === "NotAllowedError" || error.name === "SecurityError") {
      showToast("麦克风权限没开，允许后再点一次麦克风", "error", 4200);
    } else if (error.name === "NotFoundError") {
      showToast("没有找到麦克风设备", "error", 4200);
    } else {
      showToast("麦克风打不开，可以先打字聊", "error", 4200);
    }
  }
}

function stopMicRecording(auto = false) {
  if (!state.micRecording) return;
  state.micRecording = false;
  clearMicTimer();
  updateMicUI();
  updateStatus();
  const recorder = mic.recorder;
  if (recorder && recorder.state !== "inactive") {
    try {
      recorder.stop();
    } catch {
      stopMicTracks();
    }
  } else {
    stopMicTracks();
    mic.chunks = [];
  }
  if (!auto) showToast("听到了，正在识别…", "info", 1800);
}

function cancelMicRecording(silent = false) {
  mic.cancelled = true;
  clearMicTimer();
  if (state.micRecording) {
    state.micRecording = false;
    const recorder = mic.recorder;
    if (recorder && recorder.state !== "inactive") {
      try {
        recorder.stop();
      } catch {
        /* ignore */
      }
    }
    stopMicTracks();
    mic.chunks = [];
  }
  if (state.micTranscribing) {
    state.micTranscribing = false;
    if (mic.abort) mic.abort.abort();
  }
  updateMicUI();
  updateStatus();
  if (!silent) showToast("录音已取消");
}

function onMicClick() {
  if (state.micTranscribing) return;
  if (state.micRecording) {
    stopMicRecording();
    return;
  }
  if (!state.asrEnabled || !state.asrAvailable) {
    showToast("语音识别还没准备好，先用文字聊吧", "error", 4200);
    return;
  }
  if (state.sending || state.whispering) {
    showToast("等她说完这句再开口吧");
    return;
  }
  stopSpeech();
  unlockAudio();
  if (canUseLiveMic()) {
    void startMicRecording();
    return;
  }
  if (!state.micFallbackHintShown) {
    state.micFallbackHintShown = true;
    showToast(
      "这个 HTTP 页面不能直接开麦克风；已打开系统录音/文件选择。电脑用 127.0.0.1 可以直接说话",
      "info",
      6500
    );
  }
  els.micFile.value = "";
  els.micFile.click();
}

function onMicFileChange() {
  const file = els.micFile.files && els.micFile.files[0];
  els.micFile.value = "";
  if (!file) return;
  if (!state.asrAvailable) {
    showToast("语音识别还没准备好", "error", 3600);
    return;
  }
  if (file.size > 20 * 1024 * 1024) {
    showToast("这个音频文件太大了", "error", 3600);
    return;
  }
  void transcribeAudioBlob(file);
}

async function decodeAudioToPcm16k(blob) {
  const buffer = await blob.arrayBuffer();
  const AudioContextClass = window.AudioContext || window.webkitAudioContext;
  if (!AudioContextClass) throw new Error("这个浏览器不支持音频解码");
  const context = new AudioContextClass();
  let decoded;
  try {
    decoded = await new Promise((resolve, reject) => {
      const maybe = context.decodeAudioData(buffer.slice(0), resolve, reject);
      if (maybe && typeof maybe.then === "function") maybe.then(resolve, reject);
    });
  } finally {
    try {
      await context.close();
    } catch {
      /* already closed */
    }
  }
  if (!decoded || !decoded.duration) throw new Error("这个音频读不出来");
  if (decoded.duration > state.asrMaxSeconds + 1) {
    throw new Error(`录音太长了，最多 ${state.asrMaxSeconds} 秒`);
  }

  const OfflineContextClass =
    window.OfflineAudioContext || window.webkitOfflineAudioContext;
  if (!OfflineContextClass) throw new Error("这个浏览器不支持音频重采样");
  const frames = Math.max(1, Math.ceil(decoded.duration * 16000));
  const offline = new OfflineContextClass(1, frames, 16000);
  const source = offline.createBufferSource();
  source.buffer = decoded;
  source.connect(offline.destination);
  source.start(0);
  const rendered = await offline.startRendering();
  const channel = rendered.getChannelData(0);
  const pcm = new Int16Array(channel.length);
  for (let i = 0; i < channel.length; i += 1) {
    const sample = Math.max(-1, Math.min(1, channel[i]));
    pcm[i] = sample < 0 ? sample * 0x8000 : sample * 0x7fff;
  }
  return pcm;
}

async function transcribeAudioBlob(blob) {
  if (!blob || blob.size < 600) {
    showToast("录音太短了，再说一次吧", "error", 3600);
    return;
  }
  if (state.micTranscribing) return;
  state.micTranscribing = true;
  updateMicUI();
  updateStatus();
  let timeout = null;
  try {
    const pcm = await decodeAudioToPcm16k(blob);
    if (pcm.length < 1600) {
      showToast("录音太短了，再说一次吧", "error", 3600);
      return;
    }
    mic.abort = new AbortController();
    timeout = setTimeout(() => mic.abort?.abort(), 45000);
    const response = await fetch("/api/asr", {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: pcm.buffer,
      signal: mic.abort.signal,
    });
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new Error(data.detail || `识别失败（HTTP ${response.status}）`);
    }
    const text = String(data.text || "").trim();
    if (!text) throw new Error("没听清，再说一次吧");
    state.micTranscribing = false;
    updateMicUI();
    updateStatus();
    els.chatInput.value = text;
    showToast("听到了，正在发送…", "info", 1600);
    await sendChat();
  } catch (error) {
    if (error.name === "AbortError") {
      if (!mic.cancelled) showToast("识别太久了，再试一次吧", "error", 3600);
    } else {
      showToast(error.message || "语音识别失败了，再试一次吧", "error", 4200);
    }
  } finally {
    if (timeout) clearTimeout(timeout);
    mic.abort = null;
    state.micTranscribing = false;
    updateMicUI();
    updateStatus();
  }
}

async function sendChat() {
  if (state.sending || state.whispering) return;
  const text = els.chatInput.value.trim();
  if (!text) {
    showToast("先说点什么吧");
    return;
  }
  if (!state.llmAvailable && !state.nightActive) {
    showToast("模型还没配置好，请检查 .env 里的 DEEPSEEK_API_KEY", "error", 4500);
    return;
  }
  if (state.micRecording) cancelMicRecording(true);
  if (state.scheduleNotebookOpen) {
    closeScheduleNotebook({ restoreIdle: false });
  }
  unlockAudio();
  stopSpeech();
  state.sending = true;
  state.localBusy = true;
  els.sendBtn.disabled = true;
  updateMicUI();
  updateStatus();
  els.chatInput.value = "";
  const pendingElement = makeMessageElement(
    { role: "user", content: text, id: 0 },
    { pending: true }
  );
  state.pending = { text, element: pendingElement };
  if (els.chatEmpty.parentNode === els.chatList) els.chatEmpty.remove();
  els.chatEmpty.hidden = true;
  els.chatList.appendChild(pendingElement);
  updateEmptyChat();
  scrollChatToBottom(true);
  if (!state.nightActive) renderer?.playThinking();

  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 220000);
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, client_id: CLIENT_ID }),
      signal: controller.signal,
    });
    const data = await response.json().catch(() => ({}));
    const wasNearBottom = isNearBottom();
    removePendingElement();
    if (!response.ok) {
      if (data.user) addMessage(data.user, { forceScroll: true });
      if (!data.user && !els.chatInput.value.trim()) {
        els.chatInput.value = text;
      }
      if (renderer?.mode === "thinking") renderer.playIdle();
      showToast(data.detail || "发送失败了，稍后再试试", "error", 4200);
      return;
    }
    if (data.user) addMessage(data.user, { forceScroll: true });
    if (data.night) applyNightState(data.night);
    if (data.assistant) {
      addMessage(data.assistant, { forceScroll: true });
      handleIncomingBubble(data.assistant, { source: "response" });
      autoSpeakBubble(data.assistant);
    }
    if (renderer?.mode === "thinking") renderer.playIdle();
    updateChatMeta();
    if (state.chatOpen && (wasNearBottom || data.user || data.assistant)) {
      scrollChatToBottom(true);
    }
  } catch (error) {
    removePendingElement();
    if (!els.chatInput.value.trim()) els.chatInput.value = text;
    if (renderer?.mode === "thinking") renderer.playIdle();
    if (error.name === "AbortError") {
      showToast("等太久了，先休息一下再试吧", "error", 4200);
    } else {
      showToast("网络出错了，请检查服务是否还在运行", "error", 4200);
    }
  } finally {
    clearTimeout(timeout);
    state.sending = false;
    state.localBusy = false;
    els.sendBtn.disabled = false;
    updateMicUI();
    updateStatus();
    updateChatMeta();
  }
}

async function triggerWhisper() {
  if (state.whispering || state.sending) {
    showToast("等她把手头的事做完吧");
    return;
  }
  if (!state.llmAvailable && !state.nightActive) {
    showToast("模型还没配置好，请检查 .env 里的 DEEPSEEK_API_KEY", "error", 4500);
    return;
  }
  if (state.micRecording) cancelMicRecording(true);
  if (state.scheduleNotebookOpen) {
    closeScheduleNotebook({ restoreIdle: false });
  }
  unlockAudio();
  stopSpeech();
  state.whispering = true;
  state.localBusy = true;
  els.whisperBtn.disabled = true;
  updateMicUI();
  updateStatus();
  if (!state.nightActive) renderer?.playThinking();
  try {
    const data = await fetchJSON("/api/whisper", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client_id: CLIENT_ID }),
    });
    if (data.message) {
      const displayed = handleIncomingBubble(data.message, { source: "response" });
      if (state.nightActive) autoSpeakBubble(data.message);
      if (!displayed && renderer?.mode === "thinking") renderer.playIdle();
    }
  } catch (error) {
    if (renderer?.mode === "thinking") renderer.playIdle();
    showToast(error.message || "碎碎念失败了", "error", 4200);
  } finally {
    state.whispering = false;
    state.localBusy = false;
    els.whisperBtn.disabled = false;
    updateMicUI();
    updateStatus();
  }
}

async function clearChat() {
  if (state.sending || state.whispering) {
    showToast("等她把手头的事做完再清空吧");
    return;
  }
  if (!state.messages.length) {
    showToast("还没有对话记录");
    return;
  }
  if (!window.confirm("清空所有对话记录？")) return;
  try {
    const data = await fetchJSON("/api/clear", { method: "POST" });
    state.messages = [];
    state.lastMessageId = 0;
    state.serverChatCount = 0;
    state.serverChatMaxId = 0;
    state.seenBubbleId = null;
    if (data.chat_clear_seq !== undefined) {
      state.chatClearSeq = Number(data.chat_clear_seq);
    }
    removePendingElement();
    hideBubble();
    stopSpeech();
    renderAllMessages();
    els.chatList.scrollTop = 0;
    updateWhisperTitle();
    showToast("对话记录已清空");
  } catch (error) {
    showToast(error.message || "清空失败", "error", 4200);
  }
}

/* -------------------------------------------------------------------------
 * Polling
 * ---------------------------------------------------------------------- */
async function pollState() {
  const visible = document.visibilityState === "visible";
  const ready = visible && isPetReady();
  const data = await fetchJSON(
    `/api/state?client_id=${encodeURIComponent(CLIENT_ID)}&visible=${visible ? 1 : 0}&ready=${ready ? 1 : 0}`
  );
  if (state.offline) {
    state.offline = false;
    showToast("已重新连接到服务");
  }
  const wasBusy = state.busy;
  state.busy = Boolean(data.busy);
  state.nextWhisperSec =
    typeof data.next_whisper_sec === "number" ? data.next_whisper_sec : null;
  if (data.night) applyNightState(data.night);
  handleLatestWindow(data.latest_window);
  const remoteWallpaper = data.wallpaper?.current;
  const lotteryOpen =
    state.headWindowOpen && state.headWindowApp?.id === "wallpaper-lottery";
  if (
    remoteWallpaper?.id &&
    remoteWallpaper.id !== state.wallpaper?.current?.id &&
    remoteWallpaper.id !== state.wallpaperCurrentId &&
    !state.wallpaperChanging &&
    !lotteryOpen
  ) {
    if (state.wallpaper) state.wallpaper.current = remoteWallpaper;
    void applyWallpaper(remoteWallpaper);
  }
  updateStatus();
  updateWhisperTitle();

  const seq = Number(data.chat_clear_seq ?? 0);
  if (state.chatClearSeq === null) {
    state.chatClearSeq = seq;
  } else if (seq !== state.chatClearSeq) {
    state.chatClearSeq = seq;
    state.messages = [];
    state.lastMessageId = 0;
    state.seenBubbleId = null;
    hideBubble();
    stopSpeech();
    removePendingElement();
    await reloadMessages();
    showToast("对话记录已在其他设备清空");
  }

  state.serverChatCount = Number(data.chat_count ?? 0);
  state.serverChatMaxId = Number(data.chat_max_id ?? 0);
  updateChatMeta();

  if (
    data.latest_animation &&
    data.latest_animation.id !== undefined &&
    data.latest_animation.name &&
    String(data.latest_animation.id) !== String(state.seenAnimationId)
  ) {
    state.seenAnimationId = data.latest_animation.id;
    if (
      !state.nightActive &&
      renderer?.hasClip(data.latest_animation.name)
    ) {
      renderer.playAction(data.latest_animation.name, { source: "schedule" });
    }
  }

  if (data.latest_bubble && Number(data.latest_bubble.id) !== Number(state.seenBubbleId)) {
    handleIncomingBubble(data.latest_bubble, { source: "state" });
  } else if (
    state.busy &&
    !wasBusy &&
    !state.localBusy &&
    !state.nightActive &&
    renderer?.mode === "idle"
  ) {
    renderer.playThinking();
  }
  if (
    !state.busy &&
    wasBusy &&
    !state.localBusy &&
    renderer?.mode === "thinking"
  ) {
    renderer.playIdle();
  }
  updateStatus();
}

async function pollMessages() {
  const data = await fetchJSON(
    `/api/messages?after_id=${state.lastMessageId}&limit=200`
  );
  const messages = Array.isArray(data.messages) ? data.messages : [];
  if (!messages.length) return;
  const wasNearBottom = isNearBottom();
  for (const msg of messages) {
    addMessage(msg);
  }
  updateChatMeta();
  if (state.chatOpen && wasNearBottom) scrollChatToBottom(true);
}

async function reloadMessages() {
  const data = await fetchJSON("/api/messages?limit=200");
  const messages = Array.isArray(data.messages) ? data.messages : [];
  messages.sort((a, b) => Number(a.id) - Number(b.id));
  state.messages = messages;
  state.lastMessageId = messages.length
    ? Number(messages[messages.length - 1].id) || 0
    : 0;
  renderAllMessages();
  if (state.chatOpen) scrollChatToBottom(true);
}

function schedulePoll(delayMs = 2000) {
  clearTimeout(state.pollTimer);
  state.pollTimer = setTimeout(pollOnce, delayMs);
}

async function pollOnce() {
  if (state.polling) {
    schedulePoll(300);
    return;
  }
  state.polling = true;
  try {
    await pollState();
    await pollMessages();
  } catch (error) {
    console.warn("poll failed", error);
    state.offline = true;
    updateStatus();
  } finally {
    state.polling = false;
    schedulePoll(2000);
  }
}

/* -------------------------------------------------------------------------
 * UI and init
 * ---------------------------------------------------------------------- */
function setupUI() {
  els.chatForm.addEventListener("submit", (event) => {
    event.preventDefault();
    sendChat();
  });
  els.chatInput.addEventListener("focus", () => {
    if (state.scheduleNotebookOpen) closeScheduleNotebook();
  });
  els.actionBtn.addEventListener("click", () => triggerRandomAction());
  els.whisperBtn.addEventListener("click", triggerWhisper);
  els.historyBtn.addEventListener("click", toggleChat);
  els.scheduleBtn.addEventListener("click", () => void openScheduleViewer());
  els.debugBtn.addEventListener("click", openDebugViewer);
  els.closeChatBtn.addEventListener("click", closeChat);
  els.clearBtn.addEventListener("click", clearChat);
  els.soundBtn.addEventListener("click", toggleSound);
  els.bubbleSpeak.addEventListener("click", speakBubble);
  els.micBtn.addEventListener("click", onMicClick);
  els.micFile.addEventListener("change", onMicFileChange);
  els.scheduleViewerBackdrop.addEventListener("click", closeScheduleViewer);
  els.scheduleViewerClose.addEventListener("click", closeScheduleViewer);
  els.debugViewerBackdrop.addEventListener("click", closeDebugViewer);
  els.debugClose.addEventListener("click", closeDebugViewer);
  els.debugBrowseSchedule.addEventListener("click", () => {
    closeDebugViewer();
    void requestDebugEvent("browse");
  });
  els.debugRandomAction.addEventListener("click", () => {
    closeDebugViewer();
    void requestDebugEvent("random_action");
  });
  els.debugMusic.addEventListener("click", () => {
    closeDebugViewer();
    if (state.headWindowOpen) closeHeadWindow({ restoreIdle: false, reason: "debug" });
    void requestDebugEvent("music");
  });
  els.debugVideo.addEventListener("click", () => {
    closeDebugViewer();
    if (state.headWindowOpen) closeHeadWindow({ restoreIdle: false, reason: "debug" });
    void requestDebugEvent("video");
  });
  els.debugWallpaper.addEventListener("click", () => {
    const refreshStatic = Boolean(els.debugRefreshWallpaper?.checked);
    closeDebugViewer();
    void requestDebugEvent("wallpaper", { refreshStatic });
  });
  els.debugOpenWindow.addEventListener("click", () => {
    const appId = els.debugWindowApp?.value;
    closeDebugViewer();
    if (state.headWindowOpen) closeHeadWindow({ restoreIdle: false, reason: "debug" });
    void requestDebugEvent("window", { appId });
  });
  els.debugRefreshStatic.addEventListener("click", () => {
    closeDebugViewer();
    void requestDebugEvent("refresh_static");
  });
  els.headWindowClose.addEventListener("click", () => {
    closeHeadWindow({ restoreIdle: true, reason: "button" });
  });
  els.scheduleViewerTabs.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-offset]");
    if (!button) return;
    state.scheduleViewerOffset = Number(button.dataset.offset);
    renderScheduleViewer();
  });
  els.scheduleNotebook.addEventListener("pointerenter", (event) => {
    if (event.pointerType === "touch") return;
    state.scheduleNotebookHovered = true;
    updateNotebookPause();
  });
  els.scheduleNotebook.addEventListener("pointerleave", (event) => {
    if (event.pointerType === "touch") {
      state.scheduleNotebookPausedByTouch = false;
    } else {
      state.scheduleNotebookHovered = false;
    }
    updateNotebookPause();
  });
  els.scheduleNotebook.addEventListener("pointerdown", (event) => {
    if (event.pointerType !== "touch" && event.pointerType !== "pen") return;
    state.scheduleNotebookPausedByTouch = true;
    updateNotebookPause();
  });
  const releaseNotebookTouch = (event) => {
    if (event.pointerType !== "touch" && event.pointerType !== "pen") return;
    state.scheduleNotebookPausedByTouch = false;
    updateNotebookPause();
  };
  els.scheduleNotebook.addEventListener("pointerup", releaseNotebookTouch);
  els.scheduleNotebook.addEventListener("pointercancel", releaseNotebookTouch);
  els.memeViewer.addEventListener("click", (event) => {
    if (event.target === els.memeViewer) closeMemeViewer();
  });
  els.memeViewerClose.addEventListener("click", closeMemeViewer);
  window.addEventListener("resize", () => {
    if (state.headWindowOpen) positionHeadWindow();
    if (!els.wallpaperLottery.hidden) positionWallpaperLottery();
  });
  window.addEventListener("pagehide", () => {
    cancelMicRecording(true);
    closeHeadWindow({ restoreIdle: false, reason: "pagehide" });
    closeWallpaperLottery();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (!els.memeViewer.hidden) {
      closeMemeViewer();
    } else if (!els.debugViewer.hidden) {
      closeDebugViewer();
    } else if (state.scheduleViewerOpen) {
      closeScheduleViewer();
    } else if (state.chatOpen) {
      closeChat();
    } else if (state.headWindowOpen) {
      closeHeadWindow({ restoreIdle: true, reason: "escape" });
    } else if (state.scheduleNotebookOpen) {
      closeScheduleNotebook();
    }
  });
  window.addEventListener("pointerdown", onUserGesture, { capture: true, passive: true });
  window.addEventListener("keydown", onUserGesture, { capture: true });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      cancelMicRecording(true);
      closeHeadWindow({ restoreIdle: false, reason: "hidden" });
      closeWallpaperLottery();
    } else {
      renderer?.resumeVideo();
      schedulePoll(150);
    }
  });
}

async function init() {
  ensureAudioObjects();
  updateSoundUI();
  updateMicUI();
  updateStatus();
  els.bootText.textContent = "叫醒大肥鱼…";
  setupBackgroundBubbles();
  try {
    const { boot, anim, memes } = await loadInitialData();
    applyBootstrap(boot, anim, memes);
    registerHeadWindowBuiltins();
    registerConfiguredHeadWindowApps(state.headWindowConfig);
    renderer = new PetRenderer();
    void applyWallpaper(state.wallpaper?.current);
    setupUI();
    setupPetInteraction();
    renderAllMessages();
    updateChatMeta();
    updateWhisperTitle();
    const startPromise = renderer.start();
    await Promise.race([startPromise, sleep(6000)]);
    els.boot.classList.add("is-done");
    setTimeout(() => {
      els.boot.hidden = true;
    }, 420);
    if (!state.llmAvailable && !state.nightActive) {
      showToast("模型还没配置好：请检查 .env 里的 DEEPSEEK_API_KEY", "error", 6000);
    } else if (state.asrEnabled && !state.asrAvailable) {
      showToast("语音识别模型没装好，先用文字聊；检查 models/sensevoice", "error", 6000);
    }
    schedulePoll(250);
  } catch (error) {
    console.error(error);
    els.bootText.textContent =
      "连接服务失败，请确认服务已启动，然后刷新页面";
  }
}

init();
