import { api, attempt, el, explain, keepNotice, number, say, sleep } from "./common.js";

const dialog = document.getElementById("drive");
const TOP = [
  { id: "root", name: "Drive Saya" },
  { id: "shared", name: "Dibagikan kepada saya" },
  { id: "drives", name: "Drive bersama" },
];
let place = []; // the folders that are open, from the top; kept for the next time

/** Signing in when needed, then choosing. `told` gets what was added to the list. */
export async function driveDialog(told) {
  let visit = 0;
  const close = el("button", { textContent: "Tutup", onclick: () => dialog.close() });
  const heading = el("h2", { textContent: "Google Drive" });
  dialog.onclose = () => {
    visit++;
    keepNotice();
  };

  function setup() {
    const file = el("input", { type: "file", accept: ".json,application/json" });
    file.onchange = attempt(async () => {
      let content;
      try {
        content = JSON.parse(await file.files[0].text());
      } catch {
        throw Object.assign(new Error("File itu bukan JSON."), { status: 400 });
      }
      await api("drive/client", content);
      signIn();
    });
    const link = el("a", { href: "https://console.cloud.google.com/auth/clients", target: "_blank", rel: "noreferrer", textContent: "Google Cloud" });
    const enable = el("a", {
      href: "https://console.cloud.google.com/apis/library/drive.googleapis.com",
      target: "_blank",
      rel: "noreferrer",
      textContent: "Aktifkan Google Drive API",
    });
    dialog.replaceChildren(
      heading,
      el("p", {}, "Google meminta kunci milik sendiri untuk membaca Drive. Cukup dibuat sekali."),
      el(
        "ol",
        {},
        el("li", {}, enable, " di project Google Cloud."),
        el("li", {}, "Di ", link, ', buat OAuth client dengan tipe "Desktop app", lalu unduh JSON-nya.'),
        el("li", {}, el("label", {}, "Pilih file JSON itu: ", file)),
      ),
      el(
        "p",
        { className: "quiet" },
        'Tanpa kunci juga bisa: pasang aplikasi Google Drive untuk Desktop, lalu pakai "Pilih folder" dan buka disk Google Drive-nya.',
      ),
      el("footer", {}, close),
    );
  }

  function signIn() {
    const go = el("button", { className: "main", textContent: "Hubungkan Google Drive" });
    const text = el("p", { textContent: "App ini hanya bisa melihat dan mengunduh, tidak bisa mengubah isi Drive." });
    go.onclick = attempt(async () => {
      // Opened in the click itself, or the browser blocks it.
      const tab = window.open("", "_blank");
      try {
        tab.location = (await api("drive/connect", {})).address;
      } catch (error) {
        tab?.close();
        throw error;
      }
      text.textContent = "Selesaikan di tab Google yang baru terbuka.";
      const mine = ++visit;
      while (mine === visit) {
        await sleep(1500);
        if (mine === visit && (await api("state")).drive.connected) return look();
      }
    });
    dialog.replaceChildren(heading, text, el("footer", {}, close, go));
  }

  async function look() {
    const mine = ++visit;
    const folders = new Map();
    const videos = new Map();
    const { drive } = await api("state");
    const path = el("nav", { ariaLabel: "Folder" });
    const list = el("ul", { className: "files-list" });
    const chosen = el("span", { className: "quiet" });
    const add = el("button", { className: "main", textContent: "Tambahkan" });
    const leave = el("button", { className: "plain", textContent: "Putuskan" });
    leave.onclick = attempt(async () => {
      await api("drive/disconnect", {});
      signIn();
    });
    dialog.replaceChildren(
      el("div", { className: "account" }, heading, el("p", { className: "quiet" }, drive.email, " ", leave)),
      path,
      list,
      el("footer", {}, chosen, close, add),
    );

    const step = (at) => {
      place = at;
      look().catch(explain);
    };
    path.append(place.length ? el("button", { className: "plain", textContent: "Google Drive", onclick: () => step([]) }) : "Google Drive");
    place.forEach((folder, i) => {
      const last = i === place.length - 1;
      path.append(" / ", last ? folder.name : el("button", { className: "plain", textContent: folder.name, onclick: () => step(place.slice(0, i + 1)) }));
    });

    function count() {
      const parts = [];
      if (folders.size) parts.push(`${number(folders.size)} folder`);
      if (videos.size) parts.push(`${number(videos.size)} video`);
      chosen.textContent = parts.length ? `${parts.join(" dan ")} dipilih` : "";
      add.disabled = !parts.length;
    }
    const tick = (into, entry) => {
      const box = el("input", { type: "checkbox", ariaLabel: `Pilih ${entry.name}` });
      box.onchange = () => {
        if (box.checked) into.set(entry.id, entry.name);
        else into.delete(entry.id);
        count();
      };
      return box;
    };
    count();
    add.onclick = attempt(async () => {
      add.disabled = true;
      add.textContent = "Menambahkan…";
      try {
        const added = await api("drive/add", {
          folders: [...folders].map(([id, name]) => ({ id, name })),
          videos: [...videos.keys()],
          folder: place.at(-1)?.name ?? "",
        });
        dialog.close();
        told(added);
      } finally {
        add.disabled = false;
        add.textContent = "Tambahkan";
      }
    });

    list.append(el("li", { className: "quiet", textContent: "Memuat…" }));
    let inside;
    try {
      inside = place.length ? await api(`drive/look?folder=${encodeURIComponent(place.at(-1).id)}`) : { folders: TOP, videos: [] };
    } catch (error) {
      if (mine !== visit) return;
      list.replaceChildren(el("li", { className: "wrong", textContent: error.message }));
      if (!(await api("state")).drive.connected) signIn();
      return;
    }
    if (mine !== visit) return;
    // The entries at the top hold everything there is, so they are only for opening.
    const whole = place.length && place.at(-1).id !== "drives";
    list.replaceChildren(
      ...inside.folders.map((folder) =>
        el(
          "li",
          {},
          whole ? tick(folders, folder) : null,
          el("button", { className: "plain folder", textContent: folder.name, onclick: () => step([...place, folder]) }),
        ),
      ),
      ...inside.videos.map((video) =>
        el("li", {}, el("label", {}, tick(videos, video), el("span", { textContent: video.name })), el("span", { className: "quiet", textContent: size(video.size) })),
      ),
    );
    if (!list.children.length) list.append(el("li", { className: "quiet", textContent: "Tidak ada folder atau video di sini." }));
  }

  dialog.replaceChildren(heading);
  dialog.showModal();
  try {
    const { drive } = await api("state");
    if (drive.connected) await look();
    else if (drive.client) signIn();
    else setup();
  } catch (error) {
    dialog.close();
    explain(error);
  }
  say("");
}

const size = (bytes) => (bytes >= 1e9 ? `${number(bytes / 1e9, 1)} GB` : `${number(Math.max(1, bytes / 1e6))} MB`);
