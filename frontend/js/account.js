// Account: the club's details, its division and titles (v6-C7d), and sign out. Email sending was removed in v6-C7d:
// messages arrive in Messages only.
function since(ts) {
  const d = new Date(String(ts).replace(" ", "T") + "Z");
  return isNaN(d) ? ts : d.toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
}

function render(acc) {
  $("ac-username").textContent = acc.user.username;
  $("ac-club").textContent = acc.user.club_name;
  $("ac-budget").textContent = money(acc.user.budget);
  $("ac-since").textContent = acc.user.created_at ? since(acc.user.created_at) : "-";
  const p = acc.profile;
  const state = p.league ? { finished: "season over", open: "not started yet", active: "in progress" }[p.league.status] : "";
  $("ac-division").textContent = p.league && p.league.division ? `${p.league.name} (${state})`
    : p.league ? `${p.league.name} (${state}; from before divisions)`
    : p.division_by_rating ? `Division ${p.division_by_rating} by rating (not in a league yet)` : "Complete your squad to get a division";
  $("ac-rating").textContent = p.team_rating === null ? "-" : Number(p.team_rating).toFixed(1);
  $("ac-seasons").textContent = p.seasons;
  $("ac-titles").textContent = p.titles_text +
    (p.earlier_titles.length ? `; before divisions: ${p.earlier_titles.map((e) => `${e.tier} ${e.titles}`).join(", ")}` : "");
}

window.addEventListener("DOMContentLoaded", async () => {
  try {
    await requireLogin();
    render(await api("/api/account"));
  } catch (err) {
    if (err.message !== "Not signed in") toast(err.message, "error");
    return;
  }
  $("ac-signout").addEventListener("click", async () => {
    try { await api("/api/auth/logout", "POST", {}); } catch (_) { /* signed out anyway */ }
    location.href = "index.html";
  });
});
