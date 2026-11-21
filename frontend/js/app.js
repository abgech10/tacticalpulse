// Shared helpers for the manager pages (sign-in, squad, league).
const $ = (id) => document.getElementById(id);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

async function api(path, method = "GET", data) {
  const options = { method, headers: {} };
  if (data !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(data);
  }
  const response = await fetch(path, options);
  let body = null;
  try { body = await response.json(); } catch (_) { /* empty */ }
  if (response.status === 401 && !path.startsWith("/api/auth/")) {
    location.href = "login.html?next=" + encodeURIComponent(location.pathname.replace(/^\//, "") + location.search);
    throw new Error("Please sign in");
  }
  if (!response.ok) {
    const error = new Error((body && body.error) || `Request failed (${response.status})`);
    error.status = response.status;                     // v6-C7d: the live page tells "not started" (404) apart
    throw error;
  }
  return body;
}

// Returns the /api/auth/me payload, or sends the visitor to the sign-in page.
async function requireLogin() {
  const me = await api("/api/auth/me");
  if (!me.user) {
    location.href = "login.html?next=" + encodeURIComponent(location.pathname.replace(/^\//, "") + location.search);
    throw new Error("Not signed in");
  }
  return me;
}

let toastTimer = null;
function toast(message, kind = "info") {
  let box = $("toast");
  if (!box) {
    box = el("div", "mg-toast");
    box.id = "toast";
    box.setAttribute("role", "status");
    document.body.appendChild(box);
  }
  box.textContent = message;
  box.className = `mg-toast is-${kind} is-visible`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => box.classList.remove("is-visible"), 3500);
}

const ROLE_SHORT = { Goalkeeper: "GK", Defender: "DEF", Midfielder: "MID", Attacker: "ATT" };
const ROLE_ORDER = ["Goalkeeper", "Defender", "Midfielder", "Attacker"];
const money = (m) => `${Number(m).toFixed(1)}M`;

// A simple crest: club initials on a colour derived from the name (same club, same colour).
function crest(name, big = false) {
  const words = String(name).replace(/[^\p{L}\p{N} ]/gu, "").split(/\s+/).filter((w) => w && !/^(FC|CF|AC|SC|SK|FK|CD|SD|AFC|United)$/i.test(w));
  const initials = ((words[0] || name)[0] + (words[1] ? words[1][0] : (words[0] || "").slice(1, 2))).toUpperCase();
  let hash = 0;
  for (const ch of String(name)) hash = (hash * 31 + ch.charCodeAt(0)) % 360;
  const node = el("span", "mg-crest" + (big ? " is-big" : ""), initials);
  node.style.background = `linear-gradient(135deg, hsl(${hash} 55% 42%), hsl(${(hash + 40) % 360} 60% 30%))`;
  node.setAttribute("aria-hidden", "true");
  return node;
}

// v6-C7d: the division letter and the move since last season (up, down or same), on the league and team pages
const MOVE_WORDS = { up: ["↑", "promoted"], down: ["↓", "relegated"], same: ["=", "same division as last season"] };
function divisionBadge(node, league) {
  node.replaceChildren(document.createTextNode(league.division_name));
  node.className = `mg-tier tier-${league.tier}`;
  node.removeAttribute("title");
  const move = MOVE_WORDS[league.move];
  if (move) {
    const mark = el("span", `mg-move is-${league.move}`, move[0]);
    mark.setAttribute("aria-hidden", "true");
    node.append(mark, el("span", "sr-only", ` (${move[1]})`));
    node.title = league.move === "same" ? `Same division as last season`
      : `${move[1][0].toUpperCase()}${move[1].slice(1)} from Division ${league.previous_division}`;
  }
  node.hidden = false;
}

function ordinal(n) {
  const s = n % 100 >= 11 && n % 100 <= 13 ? "th" : { 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th";
  return `${n}${s}`;
}
