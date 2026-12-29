// Dars ostidagi topshiriqlar (talaba): 1-, 2-, 3-topshiriq menyusi va har birining chati.
// Bir vaqtda faqat bitta topshiriq chati ulangan bo'ladi.
import { enhance } from "./inputs.js";
import { siteText } from "./text.js";

const HASH = /^#topshiriq-([a-z]+-\d+)(\/chat)?$/;
const COURSE_CHAT = "#savol-chati";

export function initTasks(root, { initChat }) {
  const tabs = [...root.querySelectorAll("[data-task-tab]")];
  const panel = (key) => root.querySelector(`[data-task-panel="${key}"]`);
  const tab = (key) => root.querySelector(`[data-task-tab="${key}"]`);
  let stopChat = null, slot = null, ticket = 0;
  let toChat = location.hash === COURSE_CHAT;      // xabarlar ro'yxatidan kelingan: sahifa chatning o'ziga suriladi

  // ---------- o'qilmaganlar hisobi ----------
  const count = (el) => parseInt(el?.textContent, 10) || 0;
  function addUnread(el, n) {
    if (!el) return;
    const v = Math.max(0, count(el) + n);
    el.textContent = v;
    el.classList.toggle("hidden", !v);
  }
  function markRead(key) {
    const own = tab(key).querySelector("[data-unread]"), n = count(own);
    if (!n) return;
    addUnread(own, -n);
    document.querySelectorAll("[data-notif-badge]").forEach((b) => addUnread(b, -1));      // bitta suhbat — bitta bildirishnoma
  }

  // ---------- chat / ish oynasini yuklash ----------
  function unload() {
    ticket += 1;
    stopChat?.();
    stopChat = null;
    slot?.replaceChildren();
    slot = null;
  }

  async function load(target, url, onOpen) {
    unload();
    slot = target;
    const mine = ticket;
    try {
      const r = await fetch(url, { credentials: "same-origin" });
      if (!r.ok) throw new Error();
      const html = await r.text();
      if (mine !== ticket) return;       // shu orada boshqa topshiriq ochildi
      target.innerHTML = html;
      const box = target.querySelector("[data-chat]");
      if (box) { stopChat = initChat(box); onOpen(); }
    } catch (e) {
      if (mine !== ticket) return;
      const p = document.createElement("p");
      p.className = "text-sm text-red-600";
      p.textContent = siteText("task_failed");
      target.replaceChildren(p);
    }
  }

  // Chat faqat ekranga chiqqanda yuklanadi — aks holda ko'rilmagan xabarlar o'qilgan bo'lib qoladi
  const seen = new IntersectionObserver((entries) => {
    entries.filter((e) => e.isIntersecting).forEach(({ target }) => {
      seen.unobserve(target);
      const key = target.closest("[data-task-panel]").dataset.taskPanel;
      load(target, target.dataset.src, () => markRead(key)).then(() => {
        // yuklangan chat sahifani uzaytiradi: so'ralgan chat ekranda qolsin
        if (toChat) (location.hash === COURSE_CHAT ? document.querySelector(COURSE_CHAT) : target)?.scrollIntoView();
        toChat = false;
      });
    });
  }, { rootMargin: "0px 0px -80px 0px" });

  function open(key) {
    if (!panel(key)) return false;
    unload();
    seen.disconnect();
    tabs.forEach((t) => {
      const on = t.dataset.taskTab === key;
      t.setAttribute("aria-selected", on);
      t.tabIndex = on ? 0 : -1;
      panel(t.dataset.taskTab).hidden = !on;
    });
    const bar = tab(key).parentElement;      // tor ekranda tanlangan bo'lim menyuda ko'rinib tursin
    bar.scrollLeft = tab(key).offsetLeft - bar.offsetLeft - (bar.clientWidth - tab(key).offsetWidth) / 2;
    const chat = panel(key).querySelector("[data-chat-slot]");
    if (chat) seen.observe(chat);
    return true;
  }

  const remember = (key) => history.replaceState(null, "", `#topshiriq-${key}`);

  function openFromHash() {
    const m = HASH.exec(location.hash);
    if (!m || !open(m[1])) return false;
    toChat = !!m[2];
    ((toChat && panel(m[1]).querySelector("[data-chat-slot]")) || root).scrollIntoView();
    return true;
  }

  // ---------- hodisalar ----------
  root.addEventListener("click", (e) => {
    const t = e.target.closest("[data-task-tab]");
    if (t && t.getAttribute("aria-selected") !== "true") { open(t.dataset.taskTab); remember(t.dataset.taskTab); }
  });
  root.addEventListener("keydown", (e) => {
    const i = tabs.indexOf(e.target), step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (i < 0 || !step) return;
    e.preventDefault();
    const next = tabs[(i + step + tabs.length) % tabs.length];
    next.focus();
    next.click();
  });

  // Baholanadigan javob: sahifadan chiqmasdan yuboriladi (chatdagi yozilayotgan savol ham joyida qoladi)
  root.addEventListener("submit", async (e) => {
    const form = e.target.closest("[data-answer-form]");
    if (!form) return;
    e.preventDefault();
    const button = form.querySelector("button:not([type])"), error = form.querySelector("[data-answer-error]"), label = button.textContent;
    if (button.disabled) return;
    const data = new FormData(form);
    button.disabled = true;
    button.textContent = siteText("sending");
    error.hidden = true;
    let problem = siteText("answer_failed");
    try {
      const r = await fetch(form.action, { method: "POST", body: data, credentials: "same-origin", headers: { "X-Requested-With": "fetch" } });
      if (r.ok && !r.redirected) {
        const holder = document.createElement("div");
        holder.innerHTML = await r.text();
        const box = holder.querySelector("[data-answer]"), p = form.closest("[data-task-panel]");
        form.closest("[data-answer]").replaceWith(box);
        window.initRichEditors?.(box);
        enhance(box);
        p.querySelector("[data-failed-badge]")?.classList.add("hidden");
        p.querySelector("[data-pending-badge]")?.classList.remove("hidden");
        return;
      }
      problem = (await r.json()).error || problem;
    } catch (err) { /* aloqa yo'q yoki javob JSON emas */ }
    error.textContent = problem;
    error.hidden = false;
    button.disabled = false;
    button.textContent = label;
  });

  // Boshqa topshiriqqa yangi xabar kelsa, menyuda belgi chiqadi
  document.addEventListener("chat:new", ({ detail: d }) => {
    if (d.item && tab(d.item)) addUnread(tab(d.item).querySelector("[data-unread]"), 1);
  });

  window.addEventListener("hashchange", openFromHash);
  if (!openFromHash()) open(tabs[0].dataset.taskTab);
}
