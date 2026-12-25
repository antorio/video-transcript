import { api, attempt, el, explain, keepNotice, number, say } from "./common.js";

export const dialog = document.getElementById("choose");
dialog.onclose = keepNotice;
export const closing = () => el("button", { textContent: "Tutup", onclick: () => dialog.close() });

/** Opens the dialog with only a title, which is given back to be shown above whatever comes next. */
export function openDialog(name) {
  const heading = el("h2", { textContent: name });
  dialog.ariaLabel = name;
  dialog.replaceChildren(heading);
  say("");
  dialog.showModal();
  return heading;
}

/**
 * Folders to open or tick, and videos to tick. `told` gets what was added to the list. `from` says where they are:
 *
 * top: the name of the place above all folders
 * place: the folders that are open, from the top; kept here for the next time
 * head: what to show above the path
 * whole(place): whether the folders in this place can be ticked, or only opened
 * look(place): what is inside
 * add(folders, videos, place): puts what is ticked on the list
 * failed(): after `look` did not work
 */
export async function choose(from, told) {
  const { place } = from;
  const folders = new Map();
  const videos = new Map();
  const path = el("nav", { ariaLabel: "Folder" });
  const list = el("ul", { className: "files-list" });
  const chosen = el("span", { className: "quiet" });
  const add = el("button", { className: "main", textContent: "Tambahkan" });
  dialog.replaceChildren(from.head, path, list, el("footer", {}, chosen, closing(), add));
  const left = () => !dialog.open || !list.isConnected;

  const step = (to) => {
    from.place = to;
    choose(from, told).catch(explain);
  };
  path.append(place.length ? el("button", { className: "plain", textContent: from.top, onclick: () => step([]) }) : from.top);
  place.forEach((folder, i) => {
    const last = i === place.length - 1;
    path.append(" / ", last ? folder.name : el("button", { className: "plain", textContent: folder.name, onclick: () => step(place.slice(0, i + 1)) }));
  });

  function count() {
    const parts = [];
    if (folders.size) parts.push(`${number(folders.size)} folder`);
    if (videos.size) parts.push(`${number(videos.size)} file`);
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
      const added = await from.add([...folders].map(([id, name]) => ({ id, name })), [...videos.keys()], place);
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
    inside = await from.look(place);
  } catch (error) {
    if (left()) return;
    list.replaceChildren(el("li", { className: "wrong", textContent: error.message }));
    await from.failed?.();
    return;
  }
  if (left()) return;
  const whole = from.whole(place);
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
  if (!list.children.length) list.append(el("li", { className: "quiet", textContent: "Tidak ada folder, video atau audio di sini." }));
}

const size = (bytes) => (bytes >= 1e9 ? `${number(bytes / 1e9, 1)} GB` : `${number(Math.max(1, bytes / 1e6))} MB`);

const computer = {
  top: "Komputer",
  place: null,
  whole: () => true,
  look: (place) => api(`look?folder=${encodeURIComponent(place.at(-1)?.id ?? "/")}`),
  add: (folders, videos) => api("add", { folders: folders.map(({ id }) => id), videos }),
};

/** The folders of the computer the app runs on, for one that has no window of its own to choose them in. */
export async function computerDialog(name, told) {
  computer.head = openDialog(name);
  try {
    computer.place ??= (await api("look")).place;
    await choose(computer, told);
  } catch (error) {
    dialog.close();
    explain(error);
  }
}
