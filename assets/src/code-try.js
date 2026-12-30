// «Sinab ko'rish» (templates/assessments/_code_try.html): formadagi kod yuborilmaydi, faqat ochiq misollarda ishga tushadi.
// Natija tayyor bo'lguncha holati so'rab turiladi; server uzoq javobsiz qolgan sinovni o'zi tugagan deb ko'rsatadi.
import { siteText } from "./text.js";

const wait = (ms) => new Promise((done) => { setTimeout(done, ms); });

export function initCodeTry() {
  document.addEventListener("click", async (e) => {
    const button = e.target.closest("[data-try-button]");
    if (!button || button.disabled) return;
    const box = button.closest("[data-code-try]"), form = button.closest("form"), url = box.dataset.codeTry;
    const result = box.querySelector("[data-try-result]"), error = box.querySelector("[data-try-error]");
    if (document.body.dataset.preview) {                    // «Talaba sifatida ko'rish»: ishga tushmaydi
      error.textContent = siteText("preview_only");
      error.hidden = false;
      return;
    }
    const body = new FormData(form);
    button.disabled = true;
    error.hidden = true;
    result.replaceChildren();
    let options = { method: "POST", body }, failed = 0;
    try {
      while (box.isConnected) {
        let r = null;
        try { r = await fetch(url, { ...options, credentials: "same-origin" }); } catch (err) { /* aloqa uzildi */ }
        if (r?.status === 400) throw new Error((await r.json()).error);
        if (r?.ok && !r.redirected) {
          options = {};
          failed = 0;
          result.innerHTML = await r.text();       // o'z serverimizning shabloni
          if (!result.querySelector("[data-try-waiting]")) break;
          await wait(1200);
        } else if (options.method || (failed += 1) > 5) throw new Error();
        else await wait(3000);
      }
    } catch (err) {
      result.replaceChildren();
      error.textContent = err.message || siteText("try_failed");
      error.hidden = false;
    }
    button.disabled = false;
  });
}
