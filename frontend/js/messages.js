// Messages (v6-C7): Matches, Live (pauses waiting for a decision) and League news, each with its unread count.
// Opening a message marks it read and goes to the place it refers to.
const ms = { group: "matches", data: null };
const GROUPS = ["matches", "live", "news"];
const EMPTY = {
  matches: "No match results yet. Play a league match or a friendly and its result shows up here.",
  live: "No live match is waiting for you. When a live match pauses for your decision, it shows up here.",
  news: "No league news yet.",
};

// v6-C7d: messages open `href`, the page their link goes to now (the server maps old links; a removed page has none)
function where(m) {
  const href = m.href || "";
  if (href.startsWith("match.html?friendly=")) return "Friendly report";
  if (href.startsWith("match.html")) return "Match report";
  if (href.startsWith("live.html")) return "Live match";
  if (href.startsWith("league.html")) return "League";
  if (href.startsWith("squad.html")) return "My Team";
  return "Open";
}

function when(ts) {
  const d = new Date(String(ts).replace(" ", "T") + "Z");          // stored in UTC by SQLite
  return isNaN(d) ? ts : d.toLocaleString(undefined, { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

function renderCounts(groups) {
  groups.forEach((g) => {
    const badge = document.querySelector(`[data-count="${g.id}"]`);
    badge.textContent = g.unread ? String(g.unread) : "";
    badge.hidden = !g.unread;
    $(`ms-tab-${g.id}`).setAttribute("aria-label", `${g.label}: ${g.unread} unread of ${g.total}`);
  });
  if (typeof setMessagesBadge === "function") setMessagesBadge(groups.reduce((n, g) => n + g.unread, 0));
}

function render() {
  const { messages, groups } = ms.data;
  renderCounts(groups);
  GROUPS.forEach((g) => {
    const tab = $(`ms-tab-${g}`);
    const on = g === ms.group;
    tab.setAttribute("aria-selected", String(on));
    tab.tabIndex = on ? 0 : -1;
  });
  $("ms-panel").setAttribute("aria-labelledby", `ms-tab-${ms.group}`);
  const g = groups.find((x) => x.id === ms.group);
  $("ms-summary").textContent = g.total
    ? `${g.total} message${g.total === 1 ? "" : "s"}, ${g.unread} unread` + (g.total > messages.length ? ` (newest ${messages.length} shown)` : "")
    : "";
  $("ms-read-all").hidden = !g.unread;
  const list = $("ms-list");
  list.replaceChildren();
  if (!messages.length) {
    list.appendChild(el("li", "ms-empty", EMPTY[ms.group]));
    return;
  }
  messages.forEach((m) => {
    const item = el("li", "ms-item" + (m.is_read ? "" : " is-unread"));
    const open = m.href ? el("a", "ms-link") : el("button", "ms-link");
    if (m.href) open.href = m.href; else open.type = "button";
    if (!m.is_read) open.append(el("span", "rc-sr", "Unread: "));
    if (m.kind === "friendly") open.append(el("span", "ms-tag", "Friendly"));
    open.append(el("span", "ms-text", m.text),
                el("span", "ms-meta", when(m.created_at) + (m.href ? ` · ${where(m)}` : "")));
    open.addEventListener("click", (e) => openMessage(e, m));
    item.appendChild(open);
    list.appendChild(item);
  });
}

async function markRead(m, keepalive) {
  const res = await fetch(`/api/messages/${m.id}/read`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: "{}", keepalive: !!keepalive });
  if (!res.ok) return null;
  const data = await res.json();
  m.is_read = true;
  ms.data.groups = data.groups;
  return data;
}

async function openMessage(e, m) {
  if (m.is_read) return;                              // already read: just follow the link
  const newTab = e.ctrlKey || e.metaKey || e.shiftKey || e.button === 1;
  if (m.href && newTab) { markRead(m, true).then(() => render()); return; }
  e.preventDefault();
  try { await markRead(m, true); } catch (_) { /* still open it */ }
  if (m.href) location.href = m.href; else render();
}

async function load(group) {
  ms.group = group;
  ms.data = await api(`/api/messages?group=${group}`);
  render();
  const url = new URL(location.href);
  url.searchParams.set("group", group);
  history.replaceState(null, "", url);
}

window.addEventListener("DOMContentLoaded", async () => {
  try {
    await requireLogin();
    const asked = new URLSearchParams(location.search).get("group");
    await load(GROUPS.includes(asked) ? asked : "matches");
  } catch (err) {
    if (err.message !== "Not signed in") toast(err.message, "error");
    return;
  }
  document.querySelectorAll(".ms-tab").forEach((tab) => {
    tab.addEventListener("click", () => load(tab.dataset.group).catch((err) => toast(err.message, "error")));
    tab.addEventListener("keydown", (e) => {          // tabs pattern: arrows, Home and End move between groups
      const i = GROUPS.indexOf(tab.dataset.group);
      const next = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: GROUPS.length - 1 }[e.key];
      if (next === undefined) return;
      e.preventDefault();
      const g = GROUPS[(next + GROUPS.length) % GROUPS.length];
      $(`ms-tab-${g}`).focus();
      load(g).catch((err) => toast(err.message, "error"));
    });
  });
  $("ms-read-all").addEventListener("click", async () => {
    try {
      await api("/api/messages/read", "POST", { group: ms.group });
      await load(ms.group);
      toast("Marked as read", "ok");
    } catch (err) { toast(err.message, "error"); }
  });
});
