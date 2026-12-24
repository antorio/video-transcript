import { driveDialog } from "./drive.js";
import { api, attempt, clock, confirmRemoval, el, explain, length, number, say, sleep } from "./common.js";

const page = document.getElementById("page");
let visit = 0; // goes up when another page is opened, which ends the refreshing of the one before

/** Asks again until the app answers; the notice stays until then. */
async function insist(load) {
  const mine = visit;
  for (let lost = false; mine === visit; ) {
    try {
      const found = await load();
      if (lost && mine === visit) say("");
      return found;
    } catch (error) {
      if (mine !== visit) return;
      if (error.status) throw error;
      explain(error, true);
      lost = true;
      await sleep(2000);
    }
  }
}

// The list

const LANGUAGES = { id: "Indonesia", en: "Inggris", ar: "Arab", jw: "Jawa", su: "Sunda", auto: "Kenali otomatis" };
const MODELS = {
  "large-v3": "Paling akurat (large-v3)",
  "large-v3-turbo": "Lebih cepat (large-v3-turbo)",
  small: "Paling ringan (small)",
};
const FILTERS = { "": "Semua", waiting: "Menunggu", done: "Selesai", failed: "Gagal" };
const view = { filter: "", search: "" }; // kept while the page is open, also after reading a transcript

function stepName({ step, done, total }) {
  const part = total ? ` ${number((done / total) * 100)}%` : "";
  const names = {
    download: "Mengunduh dari Google Drive",
    audio: "Membuka suara",
    speech: "Mencari bagian yang ada ucapannya",
    model: "Mengunduh model Whisper, cukup sekali",
    load: "Menyiapkan Whisper",
    text: "Mentranskrip",
  };
  return step ? `${names[step]}${part}` : "Menyiapkan";
}

/** The current video from start to end: where people speak, and which parts already have their text. */
function drawStrip(canvas, step, color) {
  const { width, height } = canvas.getBoundingClientRect();
  const sharp = devicePixelRatio || 1;
  canvas.width = Math.round(width * sharp);
  canvas.height = Math.round(height * sharp);
  const paint = canvas.getContext("2d");
  paint.scale(sharp, sharp);
  if (step.pieces?.length) {
    const end = step.pieces.at(-1)[1];
    for (const [from, to, ready] of step.pieces) {
      paint.fillStyle = ready ? color.done : color.todo;
      const x = (from / end) * width;
      paint.fillRect(x, 0, Math.max(1, (to / end) * width - x - 1), height);
    }
  } else if (step.total) {
    paint.fillStyle = color.done;
    paint.fillRect(0, 0, (step.done / step.total) * width, height);
  }
}

async function listPage() {
  const mine = visit;
  document.title = "Transkrip Video";
  let state = await insist(() => api("state"));
  let items = [];
  let version = 0;
  if (mine !== visit) return;

  const change = (path, body = {}) => attempt(async () => show(await api(path, body)));

  // Where the videos come from

  const pick = (kind) =>
    attempt(async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      say("Pilih di jendela yang baru terbuka.", true);
      try {
        told(await api(`pick/${kind}`, {}));
      } finally {
        button.disabled = false;
      }
    });
  async function told({ added, known }) {
    if (!added && !known) return say("");
    const already = known ? `${number(known)} sudah ada di daftar.` : "";
    say(added ? `${number(added)} video ditambahkan. ${already}` : already);
    show(await api("state"));
  }
  const source = (name, text, onclick) => el("button", { className: "source", onclick }, el("strong", { textContent: name }), text);
  const sources = el(
    "div",
    { className: "sources" },
    source("Pilih folder", "Semua video, termasuk di subfolder", pick("folder")),
    source("Pilih file", "Satu atau beberapa video", pick("files")),
    source("Google Drive", "Folder atau video dari Drive", () => driveDialog(told)),
  );

  // Settings

  const set = (values) => {
    change("settings", values)();
    if (state.running) say("Berlaku mulai video berikutnya.");
  };
  const select = (options, key) => {
    const node = el("select", { onchange: () => set({ [key]: node.value }) });
    for (const [value, textContent] of Object.entries(options)) node.append(el("option", { value, textContent }));
    return node;
  };
  const language = select(LANGUAGES, "language");
  const model = select(MODELS, "model");
  const hint = el("input", { maxLength: 300, placeholder: "Misalnya nama pembicara, tempat, atau merek" });
  hint.onchange = () => set({ hint: hint.value });
  const field = (name, input) => el("label", {}, el("span", { textContent: name }), input);
  const settings = el(
    "div",
    { className: "settings" },
    field("Bahasa di video", language),
    field("Model", model),
    field("Nama dan istilah yang sering disebut", hint),
  );

  // What is going on

  const device = el("p", { className: "quiet device" });
  const title = el("p", { className: "current" });
  const doing = el("p", { className: "quiet" });
  const strip = el("canvas", { className: "strip" });
  strip.setAttribute("role", "progressbar");
  const go = el("button", { className: "main", textContent: "Start Transcribing", onclick: change("start") });
  const stop = el("button", { textContent: "Pause", onclick: change("pause") });
  const now = el("section", { className: "now" }, el("div", {}, title, doing), go, stop, strip);
  const colors = getComputedStyle(document.documentElement);
  const color = { done: colors.getPropertyValue("--accent"), todo: colors.getPropertyValue("--speech") };

  function drawNow() {
    const waiting = items.filter((item) => item.state === "waiting");
    const current = items.find((item) => item.id === state.current);
    now.hidden = !waiting.length && !state.reason;
    go.hidden = state.running || !waiting.length;
    go.textContent = state.paused ? "Resume" : "Start Transcribing";
    stop.hidden = !state.running;
    const many = `${number(waiting.length)} video`;
    const left = state.timeLeft ? `, selesai sekitar ${length(state.timeLeft)} lagi` : "";
    title.textContent = current ? current.name : `${many} siap ditranskrip`;
    title.hidden = !!state.reason && !waiting.length;
    doing.classList.toggle("wrong", !!state.reason);
    doing.textContent =
      state.reason ?? (current ? `${state.running ? stepName(state.step) : "Di-pause"}. Sisa ${many}${left}.` : "");
    doing.hidden = !doing.textContent;
    strip.hidden = !current;
    if (current) {
      strip.ariaLabel = stepName(state.step);
      strip.ariaValueNow = state.step.total ? Math.round((state.step.done / state.step.total) * 100) : 0;
      drawStrip(strip, state.step, color);
    }
  }

  function drawSettings() {
    const { kind, name, memory, note } = state.device ?? {};
    const size = memory ? ` (${number(memory / 1024)} GB)` : "";
    const again = el("button", { className: "plain", textContent: "Coba GPU lagi", onclick: change("gpu") });
    const text = !kind
      ? "Memeriksa GPU…"
      : kind === "cuda"
        ? `Memakai GPU ${name}${size}`
        : `${note || "Tidak ada GPU NVIDIA."} Transkrip dikerjakan prosesor, jadi lebih lama.`;
    if (device.dataset.text !== text + state.running) {
      device.dataset.text = text + state.running;
      device.replaceChildren(text, ...(note && !state.running ? [" ", again] : []));
    }
    for (const [input, value] of [[language, state.settings.language], [model, state.settings.model], [hint, state.settings.hint]])
      if (document.activeElement !== input) input.value = value;
  }

  // The videos

  const search = el("input", { type: "search", placeholder: "Cari nama atau folder", ariaLabel: "Cari nama atau folder", value: view.search });
  search.oninput = () => {
    view.search = search.value;
    filter();
  };
  const tabs = el("div", { className: "tabs" });
  const tab = {};
  for (const [value, name] of Object.entries(FILTERS)) {
    const count = el("span");
    const button = el("button", { onclick: () => ((view.filter = value), filter()) }, name, " ", count);
    tab[value] = { button, count };
    tabs.append(button);
  }
  const bulk = el("button", { className: "plain" });
  const results = el("button", { textContent: "Buka folder hasil", onclick: attempt(() => api("results", {})) });
  const list = el("ul", { className: "videos" });
  const nothing = el("p", { className: "quiet nothing", textContent: "Tidak ada video yang cocok." });
  const below = el("section", { className: "list" }, el("div", { className: "head" }, tabs, search, results), bulk, list, nothing);
  const rows = new Map();

  function row(item) {
    const says = el("div", { className: "says" });
    const folder = item.folder ? el("span", { className: "quiet", textContent: item.folder.replaceAll("/", " / ") }) : null;
    const node = el("li", {}, el("div", {}, el("span", { className: "name", textContent: item.name }), folder), says);
    return { node, says, key: null, text: `${item.name} ${item.folder}`.toLowerCase() };
  }

  function drawRow(item) {
    const known = rows.get(item.id) ?? row(item);
    rows.set(item.id, known);
    const current = item.id === state.current;
    const key = `${item.state} ${current} ${item.error}`;
    if (key === known.key) return known.node;
    known.key = key;
    const out = el("button", { className: "plain", textContent: "Keluarkan", onclick: change("remove", { ids: [item.id] }) });
    if (item.state === "done")
      known.says.replaceChildren(
        el("span", { className: "quiet", textContent: length(item.seconds) }),
        el("a", { className: "button", href: `#${item.id}`, textContent: "Baca" }),
      );
    else if (item.state === "failed")
      known.says.replaceChildren(
        el("span", { className: "wrong", textContent: item.error }),
        el("button", { textContent: "Coba lagi", onclick: change("retry", { ids: [item.id] }) }),
        out,
      );
    else known.says.replaceChildren(el("span", { className: "quiet", textContent: current ? "Sedang dikerjakan" : "Menunggu" }), out);
    return known.node;
  }

  function filter() {
    const words = view.search.toLowerCase().split(/\s+/).filter(Boolean);
    const count = Object.fromEntries(Object.keys(FILTERS).map((key) => [key, items.filter((i) => !key || i.state === key).length]));
    if (view.filter && !count[view.filter]) view.filter = "";
    for (const [value, { button, count: node }] of Object.entries(tab)) {
      node.textContent = number(count[value]);
      button.ariaPressed = value === view.filter;
      button.hidden = !!value && !count[value];
    }
    let shown = 0;
    for (const item of items) {
      const { node, text } = rows.get(item.id);
      node.hidden = !((!view.filter || item.state === view.filter) && words.every((word) => text.includes(word)));
      shown += !node.hidden;
    }
    nothing.hidden = shown > 0;
    below.hidden = !items.length;
    results.hidden = !count.done;

    const ids = items.filter((item) => item.state === view.filter).map((item) => item.id);
    const many = `${number(ids.length)} video`;
    const [text, action] = {
      "": [""],
      waiting: ["Keluarkan semua yang menunggu", () => confirmRemoval(`Keluarkan ${many} yang belum ditranskrip dari daftar?`)],
      done: ["Bersihkan dari daftar", () => confirmRemoval(`Bersihkan ${many} dari daftar? File transkripnya tetap ada di folder hasil.`)],
      failed: ["Coba lagi semua", () => "retry"],
    }[view.filter];
    bulk.hidden = !text;
    bulk.textContent = text;
    bulk.onclick = () => {
      const path = action();
      if (path) change(path, { ids })();
    };
  }

  async function show(next) {
    state = next;
    if (state.version !== version) {
      const found = await api("items");
      if (mine !== visit) return;
      ({ items, version } = found);
      const here = new Set(items.map((item) => item.id));
      for (const [id, { node }] of rows)
        if (!here.has(id)) {
          node.remove();
          rows.delete(id);
        }
      const nodes = items.map(drawRow);
      // Only what is new or moved is put in its place, so the rest keeps the focus.
      nodes.forEach((node, i) => list.children[i] !== node && list.insertBefore(node, list.children[i] ?? null));
      filter();
    }
    drawSettings();
    drawNow();
  }

  page.className = "";
  page.replaceChildren(el("header", {}, el("h1", { textContent: "Transkrip Video" }), device), sources, settings, now, below);
  await insist(() => show(state));
  const resize = new ResizeObserver(() => drawNow());
  resize.observe(now);

  while (mine === visit) {
    await sleep(state.running || !state.device ? 1000 : 3000);
    if (mine === visit && !document.hidden) await insist(async () => show(await api("state")));
  }
  resize.disconnect();
}

// One transcript

async function readPage(id) {
  const mine = visit;
  const back = el("a", { className: "back", href: "#", textContent: "Semua video" });
  const found = await insist(() => api(`items/${id}`)).catch(() => null);
  if (mine !== visit) return;
  if (!found) {
    page.className = "";
    page.replaceChildren(back, el("p", { textContent: "Transkrip ini tidak ada di daftar." }));
    return;
  }
  document.title = `${found.name} - Transkrip Video`;

  const video = el("video", { controls: true, preload: "metadata" });
  const play = (at) => {
    video.currentTime = at;
    video.play().catch(() => {});
  };
  const lines = found.rows.map((row) => {
    const time = clock(row.start);
    const mark = found.media
      ? el("button", { className: "plain time", textContent: time, title: "Putar dari sini", onclick: () => play(row.start) })
      : el("span", { className: "quiet time", textContent: time });
    return { ...row, node: el("div", { className: "row" }, mark, el("p", { textContent: row.text })) };
  });

  // Follows the video as long as the reader does: whoever scrolls away from the line that plays is left alone.
  let playing = null;
  const inView = (line) => {
    const { top, bottom } = line.node.getBoundingClientRect();
    return bottom > 0 && top < innerHeight;
  };
  video.ontimeupdate = () => {
    const next = lines.findLast((line) => video.currentTime >= line.start - 0.1) ?? null;
    if (next === playing) return;
    const follow = !video.paused && next && (!playing || inView(playing));
    playing?.node.classList.remove("playing");
    next?.node.classList.add("playing");
    if (follow) next.node.scrollIntoView({ block: "center", behavior: "smooth" });
    playing = next;
  };
  video.onerror = () => {
    side.replaceChildren(el("p", { className: "quiet", textContent: "Browser ini tidak bisa memutar format videonya. Transkripnya tetap lengkap." }));
    for (const line of lines) line.node.querySelector("button")?.replaceWith(el("span", { className: "quiet time", textContent: clock(line.start) }));
  };
  const side = el("aside", {});
  if (found.media) {
    video.src = `api/items/${id}/media`;
    side.append(video);
  }

  const files = ["txt", "srt", "vtt"].map((kind) =>
    el("a", { href: `api/items/${id}/${kind}`, download: "", textContent: kind.toUpperCase() }),
  );
  page.className = found.media ? "with-video" : "";
  page.replaceChildren(
    back,
    el("h1", { textContent: found.name }),
    el("p", { className: "files" }, `${length(found.seconds)}. Unduh `, files[0], ", ", files[1], ", atau ", files[2], "."),
    el("div", { className: "reading" }, el("div", { className: "script" }, ...lines.map((line) => line.node)), side),
  );
  scrollTo(0, 0);
}

function open() {
  visit++;
  const id = location.hash.slice(1);
  (/^[0-9a-f]{16}$/.test(id) ? readPage(id) : listPage()).catch(explain);
}
addEventListener("hashchange", open);
open();
