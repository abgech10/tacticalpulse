// App shell, on every page (v6-C7): the menu button below 1340px, the account link, and the unread count on Messages.
const hamburger = document.querySelector('.hamburger');
const links = document.querySelector('.nav-links');

function setMenu(open) {
  if (!hamburger || !links) return;
  hamburger.setAttribute('aria-expanded', String(open));
  links.classList.toggle('show', open);
}

if (hamburger && links) {
  hamburger.addEventListener('click', (e) => {
    e.stopPropagation();
    setMenu(hamburger.getAttribute('aria-expanded') !== 'true');
  });
  document.addEventListener('keydown', (e) => {          // Escape closes the menu and gives focus back to its button
    if (e.key === 'Escape' && links.classList.contains('show')) {
      setMenu(false);
      hamburger.focus();
    }
  });
  document.addEventListener('click', (e) => {            // a click outside closes it
    if (links.classList.contains('show') && !links.contains(e.target)) setMenu(false);
  });
}

// Unread messages, shown on the Messages link ("Messages 3"); the Messages page updates it after reading.
function setMessagesBadge(count) {
  const link = document.querySelector('.nav-links a[href="message.html"]');
  if (!link) return;
  let badge = link.querySelector('.nav-badge');
  if (!count) {
    if (badge) badge.remove();
    link.removeAttribute('aria-label');
    return;
  }
  if (!badge) {
    badge = document.createElement('span');
    badge.className = 'nav-badge';
    badge.setAttribute('aria-hidden', 'true');
    link.appendChild(badge);
  }
  badge.textContent = count > 99 ? '99+' : String(count);
  link.setAttribute('aria-label', `Messages, ${count} unread`);
}

// Account link: "Sign in" for visitors, "Account" (with sign out on that page) when signed in.
(async () => {
  const link = document.getElementById('nav-account');
  if (!link) return;
  try {
    const me = await (await fetch('/api/auth/me')).json();
    if (!me.user) return;
    link.textContent = 'Account';
    link.title = `Signed in as ${me.user.username}`;
    link.href = 'account.html';
    setMessagesBadge(me.unread);
  } catch (_) { /* page opened without the server */ }
})();
