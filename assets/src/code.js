// Yuborilgan kod (templates/assessments/_code_view.html): fayl tanlash, qatorga izoh yozish va o'chirish faqat shu bo'lakni yangilaydi.
import { siteText } from "./text.js";

export function initCode({ toast }) {
  async function show(box, request, { keep = false } = {}) {
    try {
      const r = await request;
      if (!r.ok) {
        const d = await r.json().catch(() => ({}));
        toast(d.error || siteText("load_failed"));
        return;
      }
      const fresh = new DOMParser().parseFromString(await r.text(), "text/html").querySelector("[data-code]");
      if (!fresh) throw new Error();
      const spot = (el, name) => el.querySelector(name)?.scrollTop || 0;
      const files = spot(box, "[data-code-files]"), code = keep ? spot(box, "[data-code-scroll]") : 0;
      box.replaceWith(fresh);
      if (files) fresh.querySelector("[data-code-files]").scrollTop = files;
      if (code) fresh.querySelector("[data-code-scroll]").scrollTop = code;
      fresh.querySelector('textarea[name="text"]')?.focus({ preventScroll: true });
    } catch (e) { toast(siteText("load_failed")); }
  }

  document.addEventListener("click", (e) => {
    const a = e.target.closest("[data-code-link]");
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    const box = a.closest("[data-code]");
    show(box, fetch(box.dataset.code + new URL(a.href).search, { credentials: "same-origin" }), { keep: !a.closest("[data-code-files]") });
  });

  document.addEventListener("submit", (e) => {
    const form = e.target.closest("[data-code-form]");
    if (!form || e.defaultPrevented) return;
    e.preventDefault();
    const data = new FormData(form);
    data.set("bolak", "1");
    show(form.closest("[data-code]"), fetch(form.action, { method: "POST", body: data, credentials: "same-origin" }), { keep: true });
  });
}
