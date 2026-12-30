// Dars yonidagi shaxsiy eslatma: yozib to'xtaganda, maydondan chiqqanda va sahifa yopilganda o'zi saqlanadi.
import { siteText } from "./text.js";

export function initNote(form) {
  if (document.body.dataset.preview) return;               // «Talaba sifatida ko'rish»: saqlanmaydi
  const area = form.querySelector("textarea"), state = form.querySelector("[data-note-state]"), button = form.querySelector("[data-note-save]");
  const csrf = form.querySelector("[name=csrfmiddlewaretoken]").value;
  let saved = area.defaultValue, timer = 0, running = null;
  button.hidden = true;

  async function send() {
    const text = area.value, body = new FormData();
    body.append("text", text);
    state.textContent = siteText("saving");
    try {
      const r = await fetch(form.action, { method: "POST", body, headers: { "X-CSRFToken": csrf, "X-Requested-With": "fetch" }, credentials: "same-origin", keepalive: true });
      const data = r.headers.get("Content-Type")?.includes("json") ? await r.json() : {};
      if (!r.ok || !data.text) throw new Error(data.error || "");
      saved = text;
      state.textContent = data.text;
      button.hidden = true;
    } catch (e) {
      state.textContent = e.message && e.name === "Error" ? e.message : siteText("note_failed");
      button.hidden = false;                              // qo'lda qayta urinish uchun
    }
  }
  // So'rovlar navbat bilan ketadi: sekin internetda eski matn yangisining ustiga yozilmasin
  async function save() {
    clearTimeout(timer);
    if (running) { await running; }
    if (running || area.value === saved) return;
    running = send();
    await running;
    running = null;
  }
  area.addEventListener("input", () => { state.textContent = ""; clearTimeout(timer); timer = setTimeout(save, 1000); });
  area.addEventListener("change", save);
  window.addEventListener("pagehide", () => { if (area.value !== saved) send(); });
  form.addEventListener("submit", (e) => { e.preventDefault(); save(); });
}
