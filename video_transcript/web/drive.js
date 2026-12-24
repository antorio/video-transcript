import { closing, choose, dialog, openDialog } from "./choose.js";
import { api, attempt, el, explain, sleep } from "./common.js";

const TOP = [
  { id: "root", name: "Drive Saya" },
  { id: "shared", name: "Dibagikan kepada saya" },
  { id: "drives", name: "Drive bersama" },
];
const source = {
  top: "Google Drive",
  place: [],
  // The entries at the top hold everything there is, so they are only for opening.
  whole: (place) => place.length > 0 && place.at(-1).id !== "drives",
  look: (place) => (place.length ? api(`drive/look?folder=${encodeURIComponent(place.at(-1).id)}`) : { folders: TOP, videos: [] }),
  add: (folders, videos, place) => api("drive/add", { folders, videos, folder: place.at(-1)?.name ?? "" }),
};

/** Signing in when needed, then choosing. `told` gets what was added to the list. */
export async function driveDialog(told) {
  const heading = openDialog("Google Drive");

  /** `desktop`: whether there can be a disk of Google Drive on that computer. */
  function setup(desktop) {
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
      el("p", {
        className: "quiet",
        hidden: !desktop,
        textContent: 'Tanpa kunci juga bisa: pasang aplikasi Google Drive untuk Desktop, lalu pakai "Pilih folder" dan buka disk Google Drive-nya.',
      }),
      el("footer", {}, closing()),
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
      const waiting = () => dialog.open && text.isConnected;
      while (waiting()) {
        await sleep(1500);
        if (waiting() && (await api("state")).drive.connected) return look();
      }
    });
    dialog.replaceChildren(heading, text, el("footer", {}, closing(), go));
  }

  async function look() {
    const leave = el("button", { className: "plain", textContent: "Putuskan" });
    leave.onclick = attempt(async () => {
      await api("drive/disconnect", {});
      signIn();
    });
    source.head = el("div", { className: "account" }, heading, el("p", { className: "quiet" }, (await api("state")).drive.email, " ", leave));
    source.failed = async () => {
      if (!(await api("state")).drive.connected) signIn();
    };
    await choose(source, told);
  }

  try {
    const { drive, picker } = await api("state");
    if (drive.connected) await look();
    else if (drive.client) signIn();
    else setup(picker);
  } catch (error) {
    dialog.close();
    explain(error);
  }
}
