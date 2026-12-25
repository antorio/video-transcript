export function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  // The DOM would write "null" for a child that is not there.
  node.append(...children.filter((child) => child !== null && child !== undefined));
  return node;
}

export async function api(path, body) {
  const response = await fetch(`/api/${path}`, {
    method: body ? "POST" : "GET",
    headers: { "X-Video-Transcript": "1", ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body && JSON.stringify(body),
  });
  if (!response.ok) {
    const answer = await response.json().catch(() => ({}));
    const reason = typeof answer.detail === "string" ? answer.detail : `App menjawab ${response.status}.`;
    throw Object.assign(new Error(reason), { status: response.status });
  }
  return response.json();
}

export const sleep = (ms) => new Promise((next) => setTimeout(next, ms));

const notice = document.getElementById("notice");
let noticeTimer;
export function say(text, stay = false) {
  // Inside an open dialog, because that covers everything else.
  (document.querySelector("dialog[open]") ?? document.body).append(notice);
  notice.textContent = text;
  notice.hidden = !text;
  clearTimeout(noticeTimer);
  if (!stay) noticeTimer = setTimeout(() => (notice.hidden = true), 6000);
}
/** After a dialog was closed: what it said last stays readable. */
export const keepNotice = () => document.body.append(notice);
export const explain = (error, stay) =>
  say(error instanceof TypeError ? "App-nya tidak menjawab. Cek apakah jendela Transkrip Video/Audio masih terbuka." : error.message, stay);

/** Runs a click's request and says what went wrong, if anything. */
export const attempt = (action) => async (event) => {
  try {
    await action(event);
  } catch (error) {
    explain(error);
  }
};

export const confirmRemoval = (question) => (confirm(question) ? "remove" : null);

export const number = (value, digits = 0) => value.toLocaleString("id-ID", { maximumFractionDigits: digits });
const two = (n) => String(n).padStart(2, "0");
export const clock = (seconds) => {
  const s = Math.floor(seconds);
  return `${Math.floor(s / 3600)}:${two(Math.floor(s / 60) % 60)}:${two(s % 60)}`;
};
export const length = (seconds) => {
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))} detik`;
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `${minutes} menit`;
  return minutes % 60 ? `${Math.floor(minutes / 60)} jam ${minutes % 60} menit` : `${minutes / 60} jam`;
};
