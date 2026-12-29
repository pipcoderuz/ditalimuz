// «Biz bilan aloqa» (templates/community/support_desk.html, support.html): suhbatlar sahifani yangilamasdan almashadi va yangilanib turadi.
// Har bosishda shu manzilning o'zi yuklanadi va data-part bo'laklari almashtiriladi — skriptsiz ham oddiy havola bo'lib ishlaydi.
const part = (name, from) => from.querySelector(`[data-part="${name}"]`);

async function load(url, marker) {
  const r = await fetch(url, { credentials: "same-origin" });
  const page = new DOMParser().parseFromString(await r.text(), "text/html");
  if (!r.ok || !page.querySelector(marker)) throw new Error();
  return page;
}

// ---------- administrator: hamma suhbat bitta oynada ----------
export function initSupportDesk(root, { initChat }) {
  let stopChat = null, ticket = 0, timer = null;

  function swap(page, names) {
    for (const name of names) {
      const old = part(name, root), fresh = part(name, page);
      if (!old || !fresh) continue;
      const scrolled = old.scrollTop, focused = old.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
      old.replaceChildren(...fresh.childNodes);
      old.className = fresh.className;
      old.toggleAttribute("data-opened", fresh.hasAttribute("data-opened"));
      old.scrollTop = scrolled;
      if (focused) [...old.querySelectorAll("a")].find((a) => a.getAttribute("href") === focused)?.focus({ preventScroll: true });
    }
    const unread = page.querySelector("[data-msg-badge]");
    if (unread) document.querySelectorAll("[data-msg-badge]").forEach((b) => { b.textContent = unread.textContent; b.className = unread.className; });
  }

  function start() {
    const box = part("work", root).querySelector("[data-chat]");
    stopChat = box ? initChat(box) : null;
  }

  // Yozib ulgurilmagan javob boshqa suhbatga o'tib qaytganda ham turadi
  const drafts = new Map();
  const field = () => part("work", root).querySelector("[data-chat] textarea");
  const roomId = () => part("work", root).querySelector("[data-chat]")?.dataset.room;

  async function go(url, { push = true } = {}) {
    const mine = ++ticket, scrolled = part("rows", root).scrollTop;
    root.setAttribute("aria-busy", "true");
    try {
      const page = await load(url, "[data-support]");
      if (mine !== ticket) return;               // shu orada boshqa suhbat bosildi
      if (roomId()) drafts.set(roomId(), field().value);
      stopChat?.();
      if (push) history.pushState(null, "", url);
      swap(page, ["top", "list", "work", "info"]);
      part("rows", root).scrollTop = scrolled;
      if (drafts.get(roomId())) field().value = drafts.get(roomId());
      start();
      if (window.innerWidth < 1024) window.scrollTo({ top: 0 });
    } catch (e) {
      if (mine === ticket) location.href = url;  // kirish muddati tugagan: oddiy sahifa sababini ko'rsatadi
    } finally {
      if (mine === ticket) root.removeAttribute("aria-busy");
    }
  }

  // Yozilayotgan javobga tegmasdan ro'yxat, hisoblar va faollikni yangilaydi
  async function refresh() {
    const mine = ticket, url = location.href;
    try {
      const page = await load(url, "[data-support]");
      if (mine === ticket && url === location.href) swap(page, ["chips", "rows", "who"]);
    } catch (e) { /* aloqa tiklanganda yoki keyingi xabarda yangilanadi */ }
  }
  const refreshSoon = () => { clearTimeout(timer); timer = setTimeout(refresh, 400); };

  root.addEventListener("click", (e) => {
    const a = e.target.closest("[data-desk-link]");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    go(a.href);
  });
  document.addEventListener("click", (e) => {
    const box = root.querySelector("[data-support-settings][open]");
    if (box && !box.contains(e.target)) box.open = false;
  });
  window.addEventListener("popstate", () => go(location.href, { push: false }));

  async function search(form) {
    const params = new URLSearchParams([...new FormData(form)].filter(([, v]) => v)), chat = new URL(location.href).searchParams.get("suhbat");
    if (chat) params.set("suhbat", chat);
    history.replaceState(null, "", `?${params}`);
    await refresh();
  }
  root.addEventListener("submit", (e) => { const f = e.target.closest("[data-desk-search]"); if (f) { e.preventDefault(); search(f); } });
  root.addEventListener("input", (e) => {
    const f = e.target.closest("[data-desk-search]");
    if (f) { clearTimeout(timer); timer = setTimeout(() => search(f), 300); }
  });

  document.addEventListener("support:change", refreshSoon);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshSoon(); });
  setInterval(() => { if (!document.hidden) refresh(); }, 30000);      // kim faolligi va o'zi yopiladigan suhbatlar
  start();
}

// ---------- foydalanuvchi: o'z suhbati ----------
export function initSupportOwn(root) {
  const chat = root.querySelector("[data-support-chat]");
  async function refresh() {
    try {
      const page = await load(location.href, "[data-support-own]");
      part("state", root).replaceChildren(...part("state", page).childNodes);
      chat.className = page.querySelector("[data-support-chat]").className;
    } catch (e) { /* keyingi safar */ }
  }
  document.addEventListener("support:change", refresh);
  setInterval(() => { if (!document.hidden) refresh(); }, 60000);
}
