// Dars ostidagi topshiriqlar: 1-, 2-, 3-topshiriq menyusi, har birining chati va yulduzli bahosi.
// Bir vaqtda faqat bitta topshiriq chati ulangan bo'ladi.
import { siteText } from "./text.js";

const HASH = /^#topshiriq-([a-z]+-\d+)(?:\/(\d+|chat))?$/;

const COURSE_CHAT = "#savol-chati";

export function initTasks(root, { initChat, toast }) {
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
  function markRead(key, row) {
    const own = (row || tab(key))?.querySelector("[data-unread]"), n = count(own);
    if (!n) return;
    if (row) addUnread(tab(key).querySelector("[data-unread]"), -n);
    addUnread(own, -n);
    document.querySelectorAll("[data-msg-badge]").forEach((b) => addUnread(b, -n));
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
      window.initRichEditors?.(target);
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

  function openStudent(key, id, show) {
    const p = panel(key), target = p.querySelector("[data-review-slot]");
    if (!target) return;
    let row = null;
    p.querySelectorAll("[data-student]").forEach((b) => {
      const on = b.dataset.student === String(id);
      b.setAttribute("aria-current", on);
      if (on) row = b;
    });
    load(target, target.dataset.src.replace(/0\/$/, `${id}/`), () => markRead(key, row)).then(() => {
      if (show && slot === target && window.innerWidth < 768) target.scrollIntoView({ block: "start" });   // telefonda ish ro'yxat ostida ochiladi
    });
  }

  function open(key, student) {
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
    panel(key).querySelectorAll("[data-student]").forEach((b) => b.removeAttribute("aria-current"));
    const chat = panel(key).querySelector("[data-chat-slot]");
    if (chat) seen.observe(chat);
    if (student) openStudent(key, student);
    return true;
  }

  const remember = (key, student) => history.replaceState(null, "", `#topshiriq-${key}${student ? `/${student}` : ""}`);

  function openFromHash() {
    const m = HASH.exec(location.hash);
    if (!m) return false;
    const chat = m[2] === "chat";
    if (!open(m[1], chat ? null : m[2])) return false;
    toChat = chat;
    ((chat && panel(m[1]).querySelector("[data-chat-slot]")) || root).scrollIntoView();
    return true;
  }

  // ---------- hodisalar ----------
  root.addEventListener("click", (e) => {
    const t = e.target.closest("[data-task-tab]");
    if (t && t.getAttribute("aria-selected") !== "true") { open(t.dataset.taskTab); remember(t.dataset.taskTab); }
    const s = e.target.closest("[data-student]");
    if (s) {
      const key = s.closest("[data-task-panel]").dataset.taskPanel;
      openStudent(key, s.dataset.student, true);
      remember(key, s.dataset.student);
    }
  });
  root.addEventListener("keydown", (e) => {
    const i = tabs.indexOf(e.target), step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (i < 0 || !step) return;
    e.preventDefault();
    const next = tabs[(i + step + tabs.length) % tabs.length];
    next.focus();
    next.click();
  });

  // Yulduzli baho sahifani yangilamasdan saqlanadi, chat uzilmaydi
  root.addEventListener("submit", async (e) => {
    const form = e.target.closest("[data-star-form]");
    if (!form) return;
    e.preventDefault();
    if (form.dataset.ask && !window.confirm(form.dataset.ask)) return;
    const button = form.querySelector("button"), key = form.closest("[data-task-panel]").dataset.taskPanel;
    const row = panel(key).querySelector('[data-student][aria-current="true"]');
    button.disabled = true;
    try {
      const r = await fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin" });
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        toast(d.error || siteText("grade_failed"));
        return;
      }
      const holder = document.createElement("div");
      holder.innerHTML = await r.text();
      const box = holder.querySelector("[data-grade-box]"), old = form.closest("[data-grade-box]");
      if (old.dataset.status === "pending") {
        const p = tab(key).querySelector("[data-pending]");
        if (p) addUnread(p, -1);
      }
      const label = row?.querySelector("[data-row-label]");
      if (label) { label.textContent = box.dataset.label; label.className = "text-xs font-normal muted"; }
      old.replaceWith(box);
      window.initRichEditors?.(box);
      toast(siteText("grade_saved"));
    } catch (err) {
      toast(siteText("grade_offline"));
    } finally { button.disabled = false; }
  });

  // Talaba ishni chatdan yubordi: holat belgisi sahifani yangilamasdan almashadi
  root.addEventListener("chat:work", (e) => {
    const p = e.target.closest("[data-task-panel]");
    p?.querySelector("[data-failed-badge]")?.classList.add("hidden");
    p?.querySelector("[data-pending-badge]")?.classList.remove("hidden");
  });

  // Boshqa topshiriqqa yangi xabar kelsa, menyuda belgi chiqadi
  document.addEventListener("chat:new", async ({ detail: d }) => {
    if (!d.item || !tab(d.item)) return;
    addUnread(tab(d.item).querySelector("[data-unread]"), 1);
    const list = panel(d.item).querySelector("[data-task-list]");
    if (!list) return;
    const row = list.querySelector(`[data-student="${d.student}"]`);
    if (row) { addUnread(row.querySelector("[data-unread]"), 1); return; }
    // Birinchi marta yozgan talaba: ro'yxat serverdan yangilanadi
    try {
      const r = await fetch(location.pathname, { credentials: "same-origin" });
      const page = new DOMParser().parseFromString(await r.text(), "text/html");
      const fresh = page.querySelector(`[data-task-panel="${d.item}"] [data-task-list]`);
      const current = list.querySelector('[aria-current="true"]')?.dataset.student;
      if (fresh) list.replaceChildren(...fresh.childNodes);
      if (current) list.querySelector(`[data-student="${current}"]`)?.setAttribute("aria-current", "true");
    } catch (e) { /* sahifa yangilanganda ko'rinadi */ }
  });

  window.addEventListener("hashchange", openFromHash);
  if (!openFromHash()) open(tabs[0].dataset.taskTab);
}
