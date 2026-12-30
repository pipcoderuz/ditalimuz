// Baholash bo'limidagi oyna: solishtirish, test natijasi, rubrika va rasm sahifadan chiqmasdan ochiladi.
// Yopish tugmasi, Esc va brauzerning "orqaga" tugmasi ochilgan ishga, o'sha joyning o'ziga qaytaradi.
import { initPlagiarism } from "./plagiarism.js";
import { initTables } from "./tables.js";
import { siteText } from "./text.js";

export const flashTexts = (page) => [...page.querySelectorAll("main [data-flash] > div")].map((d) => d.textContent.trim());

export function initPeek(root, { toast, deskUrl, go, changed }) {
  const box = root.querySelector("[data-peek-window]"), body = box.querySelector("[data-peek-body]");
  let ticket = 0, here = location.href;            // here — oynadagi sahifa manzili: undagi nisbiy havola va formalar shunga bog'liq
  const full = (el, name) => new URL(el.getAttribute(name) || "", here).href;

  function open(...nodes) {
    body.replaceChildren(...nodes);
    body.scrollTop = 0;
    if (box.open) return;
    box.showModal();
    history.pushState({ peek: true }, "", location.href);
  }
  function hide() {
    ticket += 1;
    if (!box.open) return false;
    box.close();
    body.replaceChildren();
    return true;
  }
  const close = () => { if (box.open) history.back(); };          // popstate oynani yopadi (desk.js)

  async function visit(url, options = {}) {
    const mine = ++ticket;
    try {
      const r = await fetch(url, { credentials: "same-origin", ...options });
      if (!r.ok) throw new Error();
      const page = new DOMParser().parseFromString(await r.text(), "text/html"), main = page.querySelector("main");
      if (mine !== ticket) return;
      if (options.method === "POST" && r.redirected) {            // saqlandi: ishga qaytadi
        flashTexts(page).forEach((t) => toast(t));
        close();
        changed();
        return;
      }
      if (!main) throw new Error();
      here = r.url;
      open(...main.childNodes);
      initPlagiarism(body);
      initTables(body);
      window.initRichEditors?.(body);
    } catch (e) { if (mine === ticket) toast(siteText("load_failed")); }
  }

  root.addEventListener("click", (e) => {
    if (e.target === box || e.target.closest("[data-peek-close]")) { close(); return; }
    const a = e.target.closest("a[href]");
    if (!a || e.defaultPrevented || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    if (a.matches(".bubble-image, [data-image]")) {
      e.preventDefault();
      const img = document.createElement("img");
      img.src = a.href;
      img.alt = a.querySelector("img")?.alt || a.textContent.trim();
      img.className = "peek-image";
      open(img);
      return;
    }
    const inside = box.contains(a);
    if (!inside && !a.hasAttribute("data-peek")) return;
    const url = inside ? new URL(full(a, "href")) : a;
    if (a.hasAttribute("data-code-link") || a.target || a.hasAttribute("download") || url.origin !== location.origin || a.getAttribute("href").startsWith("#")) return;
    e.preventDefault();
    if (url.pathname.startsWith(deskUrl)) { hide(); go(url.href, { replace: true }); } else visit(url.href);
  });

  // document'da: avval sahifaning umumiy tasdiqlash oynasi (data-confirm) ishlasin
  document.addEventListener("submit", (e) => {
    const form = e.target;
    if (!box.contains(form) || e.defaultPrevented || form.hasAttribute("data-code-form")) return;
    e.preventDefault();
    const data = new FormData(form, e.submitter);
    if (form.method === "post") visit(full(form, "action"), { method: "POST", body: data });
    else visit(`${full(form, "action").split("?")[0]}?${new URLSearchParams(data)}`);
  });
  box.addEventListener("cancel", (e) => { e.preventDefault(); close(); });
  return { hide };
}
