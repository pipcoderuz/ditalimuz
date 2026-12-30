// Test topshirish: belgilangan javob darhol serverga saqlanadi, internet uzilsa brauzerda turadi va ulanish tiklanganda yuboriladi.
// Vaqt hisobi serverniki: sahifa yangilansa ham qolgan vaqt davom etadi.
import { answered, initAnswers, restore, values as chosen } from "./question.js";

const KEY = "quiz-";

export function initQuiz(form) {
  const session = form.dataset.quiz, key = KEY + session;
  const cards = [...form.querySelectorAll("[data-question]")];
  const status = document.querySelector("[data-quiz-status]"), count = document.querySelector("[data-quiz-count]");
  const timer = document.querySelector("[data-quiz-timer]");
  const csrf = form.querySelector("[name=csrfmiddlewaretoken]").value;
  let waiting = {}, busy = false, typing = null, retry = null, sent = false, deadline = null;

  const show = (name) => {
    status.textContent = status.dataset[name];
    status.classList.toggle("!text-red-600", name === "failed");
  };
  const keep = () => {
    try {
      if (Object.keys(waiting).length) localStorage.setItem(key, JSON.stringify(waiting));
      else localStorage.removeItem(key);
    } catch (e) { /* xotira yopiq: javob sahifaning o'zida turadi */ }
  };
  const recount = () => {
    const left = cards.filter((c) => !answered(c)).length;
    count.textContent = cards.length - left;
    if (left) form.dataset.confirm = form.dataset.unanswered.replace("{soni}", left);
    else delete form.dataset.confirm;
  };
  const setLeft = (seconds) => { if (seconds !== null && seconds !== undefined) deadline = Date.now() + seconds * 1000; };

  // Navbatdagi javoblar bittalab ketadi: tez almashtirilganda ham oxirgi tanlov saqlanib qoladi
  async function flush() {
    if (busy || sent || document.body.dataset.preview) return;       // «Talaba sifatida ko'rish»: javob saqlanmaydi
    busy = true;
    clearTimeout(retry);
    let ok = true;
    while (ok && Object.keys(waiting).length) {
      const [question, values] = Object.entries(waiting)[0];
      const body = new FormData();
      body.append("session", session);
      body.append("question", question);
      values.forEach((v) => body.append("choice", v));
      show("saving");
      try {
        const r = await fetch(form.dataset.save, { method: "POST", body, headers: { "X-CSRFToken": csrf }, credentials: "same-origin", keepalive: true });
        if (r.status === 409) { waiting = {}; keep(); location.reload(); return; }      // vaqt tugagan yoki boshqa oynada yuborilgan
        if (!r.ok) throw new Error();
        const d = await r.json();
        setLeft(d.left);
        if (waiting[question] === values) delete waiting[question];
        keep();
      } catch (e) { ok = false; }
    }
    busy = false;
    show(ok ? "saved" : "failed");
    if (!ok) retry = setTimeout(flush, 4000);
  }

  function changed(e, delay = 0) {
    const card = e.target.closest("[data-question]");
    if (!card) return;
    waiting[card.dataset.question] = chosen(card);
    keep();
    recount();
    clearTimeout(typing);
    if (delay) typing = setTimeout(flush, delay); else flush();
  }
  initAnswers(form);
  form.addEventListener("change", (e) => changed(e));
  form.addEventListener("input", (e) => { if (e.target.matches("[data-written]")) changed(e, 700); });     // yozish to'xtagach saqlanadi
  window.addEventListener("online", flush);

  // Oldin yuborib ulgurilmagan javoblar
  try {
    Object.keys(localStorage).filter((k) => k.startsWith(KEY) && k !== key).forEach((k) => localStorage.removeItem(k));
    const stored = JSON.parse(localStorage.getItem(key) || "{}");
    cards.forEach((card) => {
      const values = stored[card.dataset.question];
      if (!values) return;
      restore(card, values);
      waiting[card.dataset.question] = values;
    });
  } catch (e) { /* buzilgan yozuv */ }
  recount();
  if (Object.keys(waiting).length) flush();

  // Vaqt tugaganda form.submit() tasdiq so'ramaydi. Internet bo'lmasa kutiladi, saqlangan javoblarni server baribir baholaydi
  const submit = () => { if (!sent) { sent = true; form.submit(); } };
  if (timer && form.dataset.left) {
    setLeft(Number(form.dataset.left));
    const tick = () => {
      const s = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
      timer.textContent = `⏱ ${String(Math.floor(s / 60)).padStart(2, "0")}:${String(s % 60).padStart(2, "0")}`;
      timer.classList.toggle("badge-gray", s > 60);
      timer.classList.toggle("badge-red", s <= 60);
      if (s) return;
      if (navigator.onLine) submit();
      else window.addEventListener("online", submit, { once: true });
    };
    setInterval(tick, 1000);
    document.addEventListener("visibilitychange", tick);
    tick();
  }
  window.addEventListener("pageshow", (e) => { if (e.persisted) location.reload(); });
}

// Xatolar ustida mashq: javob joyida tekshiriladi, izohi savol ostida ochiladi
export function initPractice(root) {
  const more = root.querySelector("[data-practice-more]");
  initAnswers(root);
  root.querySelectorAll("form[data-practice]").forEach((form) => {
    const button = form.querySelector("[data-check]"), error = form.querySelector("[data-practice-error]");
    const ready = () => { button.disabled = !answered(form); };
    form.addEventListener("change", ready);
    form.addEventListener("input", ready);
    ready();
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      button.disabled = true;
      error.classList.add("hidden");
      try {
        const r = await fetch(form.action, { method: "POST", body: new FormData(form), credentials: "same-origin" });
        if (!r.ok || r.redirected) throw new Error();
        const box = document.createElement("div");
        box.innerHTML = await r.text();       // o'z serverimizning shabloni
        form.replaceWith(box);
        box.querySelector("[data-result]")?.focus({ preventScroll: true });
        if (!root.querySelector("form[data-practice]")) more?.classList.remove("hidden");
      } catch (err) { error.classList.remove("hidden"); ready(); }
    });
  });
}
