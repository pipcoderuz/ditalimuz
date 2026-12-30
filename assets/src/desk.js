// Baholash bo'limi (templates/assessments/desk.html): bo'lim, ro'yxat va ochilgan ish sahifani yangilamasdan almashadi.
// Har bosishda shu manzilning o'zi yuklanadi va data-part bo'laklari almashtiriladi — skriptsiz ham oddiy havola bo'lib ishlaydi.
import { flashTexts, initPeek } from "./peek.js";
import { siteText } from "./text.js";

export function initDesk(root, { initChat, toast }) {
  const part = (name, from = root) => from.querySelector(`[data-part="${name}"]`);
  let stopChat = null, ticket = 0, timer = null;

  // ---------- bo'laklarni almashtirish ----------
  function swap(page, names) {
    const closed = [...root.querySelectorAll("[data-nav-list] details:not([open])")].map((d) => d.id);
    for (const name of names) {
      const old = part(name), fresh = part(name, page);
      if (!old || !fresh) continue;
      const scrolled = old.scrollTop, focused = old.contains(document.activeElement) ? document.activeElement.getAttribute("href") : null;
      // Menyu va ro'yxat o'rnida qoladi (suriladigan joyi saqlansin), faqat ichi almashadi
      old.replaceChildren(...fresh.childNodes);
      old.className = fresh.className;
      old.toggleAttribute("data-opened", fresh.hasAttribute("data-opened"));
      old.scrollTop = scrolled;
      if (focused) [...old.querySelectorAll("a")].find((a) => a.getAttribute("href") === focused)?.focus({ preventScroll: true });
    }
    closed.forEach((id) => { const d = document.getElementById(id); if (d) d.open = false; });
    // Ochilgan chat o'qilgan bo'ladi: qo'ng'iroqcha va «Biz bilan aloqa» sonlari ham yangilanadi
    for (const badge of ["[data-msg-badge]", "[data-notif-badge]"]) {
      const fresh = page.querySelector(badge);
      if (fresh) document.querySelectorAll(badge).forEach((b) => { b.textContent = fresh.textContent; b.classList.toggle("hidden", fresh.classList.contains("hidden")); });
    }
  }

  function startWork() {
    const work = part("work"), box = work.querySelector("[data-chat]");
    stopChat = box ? initChat(box) : null;
  }

  async function load(url) {
    const r = await fetch(url, { credentials: "same-origin" });
    const page = new DOMParser().parseFromString(await r.text(), "text/html");
    if (!r.ok || !page.querySelector("[data-desk]")) throw new Error();
    return page;
  }

  // ---------- o'tish ----------
  const place = () => location.pathname + new URL(location.href).searchParams.get("b");
  async function go(url, { push = true, replace = false } = {}) {
    const mine = ++ticket, rows = part("rows").scrollTop, before = place();
    root.setAttribute("aria-busy", "true");
    try {
      const page = await load(url);
      if (mine !== ticket) return;               // shu orada boshqa havola bosildi
      stopChat?.();
      if (replace) history.replaceState(null, "", url); else if (push) history.pushState(null, "", url);
      document.title = page.title;
      swap(page, ["nav-title", "nav", "list", "work"]);
      const steps = page.querySelector("[data-trail-steps]");
      if (steps) document.querySelector("[data-trail-steps]")?.replaceChildren(...steps.childNodes);
      if (place() === before) part("rows").scrollTop = rows;
      window.initRichEditors?.(part("work"));
      startWork();
      if (window.innerWidth < 1024) window.scrollTo({ top: 0 });
      if (part("list").hasAttribute("data-opened")) root.querySelector("[data-desk-focus]")?.focus({ preventScroll: true });
    } catch (e) {
      if (mine === ticket) location.href = url;  // kirish muddati tugagan yoki ish o'chirilgan: oddiy sahifa sababini ko'rsatadi
    } finally {
      if (mine === ticket) root.removeAttribute("aria-busy");
    }
  }

  // Ochilgan ish va yozilayotgan matnga tegmasdan ro'yxat va hisoblarni yangilaydi
  async function refresh() {
    const mine = ticket, url = location.href;
    try {
      const page = await load(url);
      if (mine !== ticket || url !== location.href) return;
      swap(page, ["nav", "chips", "rows", "next", "next-end"]);
      if (version(page) !== version(root)) { if (isDirty()) showFresh(); else reloadWork(); }     // boshlangan baho va izoh yo'qolmasin
    } catch (e) { /* aloqa tiklanganda yoki keyingi xabarda yangilanadi */ }
  }
  const refreshSoon = () => { clearTimeout(timer); timer = setTimeout(refresh, 400); };

  root.addEventListener("click", (e) => {
    const a = e.target.closest("[data-desk-link]");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    if (a.closest(".course-nav") && window.innerWidth < 1280) root.querySelector(".course-nav [data-nav-close]").click();
    go(a.href);
  });
  const peek = initPeek(root, { toast, deskUrl: root.dataset.desk, go, changed: () => { reloadWork(); refresh(); } });
  window.addEventListener("popstate", () => { if (!peek.hide()) go(location.href, { push: false }); });

  // ---------- ism bo'yicha qidirish ----------
  async function search(form) {
    const params = new URLSearchParams([...new FormData(form)].filter(([, v]) => v)), here = new URL(location.href).searchParams;
    ["ish", "talaba"].forEach((k) => { if (here.get(k)) params.set(k, here.get(k)); });
    history.replaceState(null, "", `?${params}`);
    await refresh();
  }
  root.addEventListener("submit", (e) => { const f = e.target.closest("[data-desk-search]"); if (f) { e.preventDefault(); search(f); } });
  root.addEventListener("input", (e) => {
    const f = e.target.closest("[data-desk-search]");
    if (f) { clearTimeout(timer); timer = setTimeout(() => search(f), 300); }
  });

  // ---------- baho ----------
  // Yulduz va aniq ball bir-birini to'ldiradi: saqlanadigani — ball
  root.addEventListener("input", (e) => {
    const form = e.target.closest("[data-star-form]");
    if (!form) return;
    if (e.target.name === "stars") form.elements.score.value = e.target.dataset.ball;
    if (e.target.name === "score") {
      const lit = Math.round((Number(e.target.value) / Number(e.target.max)) * 5);
      form.querySelectorAll('[name="stars"]').forEach((r) => { r.checked = Number(r.value) === lit; });
    }
  });

  // Baho sahifani yangilamasdan saqlanadi, chat uzilmaydi
  root.addEventListener("submit", async (e) => {
    const form = e.target.closest("[data-star-form]");
    if (!form) return;
    e.preventDefault();
    if (form.dataset.ask && !window.confirm(form.dataset.ask)) return;
    const button = form.querySelector("button:not([type=button])");
    button.disabled = true;
    try {
      const r = await fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin" });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        toast(d.error || siteText("grade_failed"));
        if (r.status === 409) showFresh();
        return;
      }
      const holder = document.createElement("div");
      holder.innerHTML = await r.text();
      const box = holder.querySelector("[data-grade-box]");
      form.closest("[data-grade-box]").replaceWith(box);
      window.initRichEditors?.(box);
      toast(siteText("grade_saved"));
      reloadWork("[data-result]");
      refresh();
    } catch (err) {
      toast(siteText("grade_offline"));
    } finally { button.disabled = false; }
  });

  // ---------- ochiq turgan talaba yangi ish yubordi ----------
  const version = (from) => from.querySelector("[data-star-form] [name=work]")?.value;
  const showFresh = () => { const b = root.querySelector("[data-work-fresh]"); if (b) b.hidden = false; };
  const isDirty = () => [...(root.querySelector("[data-star-form]")?.elements || [])].some(
    (el) => el.name && (["radio", "checkbox"].includes(el.type) ? el.checked !== el.defaultChecked : el.value !== el.defaultValue));

  // Topshiriq, natija va javob chatdan yuqorida, baho pastda: chatga tegmasdan ikkalasi yangilanadi
  async function reloadWork(only = "[data-work]") {
    const holder = root.querySelector("[data-review]"), mine = ticket;
    if (!holder) return;
    try {
      const r = await fetch(holder.dataset.review, { credentials: "same-origin" });
      if (!r.ok) throw new Error();
      const page = new DOMParser().parseFromString(await r.text(), "text/html"), fresh = [...page.querySelectorAll(only)];
      if (mine !== ticket) return;
      holder.querySelectorAll(only).forEach((old, n) => {
        if (!fresh[n]) return;
        old.replaceWith(fresh[n]);
        window.initRichEditors?.(fresh[n]);
      });
      if (only === "[data-work]") root.querySelector("[data-work-fresh]").hidden = true;
    } catch (e) { showFresh(); }
  }
  root.addEventListener("click", (e) => { if (e.target.closest("[data-work-fresh]")) reloadWork(); });

  // Avtomatik tekshirish tugmalari (qayta tekshirish, bahoni tasdiqlash) ham sahifani almashtirmaydi
  document.addEventListener("submit", async (e) => {
    const form = e.target;
    if (e.defaultPrevented || !form.closest("[data-result], [data-extra]")) return;
    e.preventDefault();
    const button = e.submitter;
    if (button) button.disabled = true;
    try {
      const r = await fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin" });
      if (!r.ok) throw new Error();
      flashTexts(new DOMParser().parseFromString(await r.text(), "text/html")).forEach((t) => toast(t));
      await reloadWork();
      refresh();
    } catch (err) {
      toast(siteText("load_failed"));
      if (button) button.disabled = false;
    }
  });
  // Kod testlardan o'tayotgan bo'lsa, natijasi ikki daqiqagacha kutiladi; boshlangan baho va izoh yo'qolmaydi
  let waited = 0, waitedFor = "";
  setInterval(() => {
    if (location.href !== waitedFor) { waitedFor = location.href; waited = 0; }
    if (!root.querySelector("[data-auto-waiting]") || document.hidden || waited >= 12) return;
    if (isDirty() || root.querySelector("[data-star-form]")?.contains(document.activeElement)) return;
    waited += 1;
    reloadWork().then(() => { if (!root.querySelector("[data-auto-waiting]")) refresh(); });
  }, 10000);
  // ---------- real-time ----------
  document.addEventListener("chat:new", ({ detail: d }) => { const scope = root.querySelector("[data-scope]").dataset.scope; if (!scope || String(d.course) === scope) refreshSoon(); });
  document.addEventListener("notice:new", refreshSoon);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) refreshSoon(); });

  startWork();
}
