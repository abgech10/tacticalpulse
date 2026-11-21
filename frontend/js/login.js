// Sign in / create club. After success, go where the visitor was heading, else home: the home page sends a manager
// where he plays (v6-C7d: My Team to build the team, or straight to his next league match).
function nextPage(me) {
  const next = new URLSearchParams(location.search).get("next");
  if (next && /^[a-z]+\.html(\?[\w=&-]*)?$/.test(next)) return next;     // only our own pages
  return "index.html";
}

async function submit(form, url, payload, errorBox) {
  const box = $(errorBox);
  box.hidden = true;
  const button = form.querySelector("button");
  button.disabled = true;
  try {
    const me = await api(url, "POST", payload);
    location.href = nextPage(me);
  } catch (err) {
    box.textContent = err.message;
    box.hidden = false;
  } finally {
    button.disabled = false;
  }
}

window.addEventListener("DOMContentLoaded", async () => {
  try {
    const me = await api("/api/auth/me");
    if (me.user) location.href = nextPage(me);                            // already signed in
  } catch (_) { /* ignore */ }

  $("login-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submit(e.target, "/api/auth/login", {
      username: $("login-username").value, password: $("login-password").value, remember: $("login-remember").checked,
    }, "login-error");
  });
  $("register-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submit(e.target, "/api/auth/register", {
      username: $("reg-username").value, club_name: $("reg-club").value, password: $("reg-password").value,
      remember: $("reg-remember").checked,
    }, "register-error");
  });
  // v6-C7: the start page's "Sign up" opens the club form, "Log in" the sign-in form
  const first = { "#register": "reg-username", "#login": "login-username" }[location.hash];
  if (first) $(first).focus();
});
