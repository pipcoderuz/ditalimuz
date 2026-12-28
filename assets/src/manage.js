// Kursni boshqarish sahifalari: sudrab (yoki ↑ ↓ tugmalari bilan) tartiblash va kurs formasi sozlamalari.
import Sortable from "sortablejs";
import { siteText } from "./text.js";

const status = document.querySelector("[data-save-status]");
let saves = Promise.resolve(), hideTimer = null;

function say(text, bad = false) {
  if (!status) return;
  clearTimeout(hideTimer);
  status.textContent = text;
  status.hidden = false;
  status.classList.toggle("is-error", bad);
  if (!bad) hideTimer = setTimeout(() => { status.hidden = true; }, 2500);
}

// Navbat bilan yuboriladi: ketma-ket tez o'zgarishlarda oxirgi tartib serverda qoladi
function save(url, body) {
  saves = saves.then(async () => {
    say(siteText("saving"));
    try {
      const r = await fetch(url, {
        method: "POST", credentials: "same-origin", body: JSON.stringify(body()),
        headers: { "Content-Type": "application/json", "X-CSRFToken": document.querySelector("[name=csrfmiddlewaretoken]").value },
      });
      if (r.ok) return say(siteText("order_saved"));
      const d = await r.json().catch(() => ({}));
      say(d.error || siteText("order_failed"), true);
    } catch (e) { say(siteText("order_offline"), true); }
  });
}

const items = (list) => [...list.querySelectorAll(":scope > [data-id]")];

// ↑ ↓: sudrash qiyin bo'lgan telefon va klaviatura uchun
function stepButtons(root, changed) {
  root.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-step]");
    if (!btn) return;
    e.preventDefault();
    const item = btn.closest("[data-id]"), up = btn.dataset.step === "up";
    const other = up ? item.previousElementSibling : item.nextElementSibling;
    if (other?.dataset.id) {
      if (up) other.before(item); else other.after(item);
    } else {
      // mavzu modulning chetida: qo'shni modulga o'tadi
      const lists = [...root.querySelectorAll("[data-topics]")], at = lists.indexOf(item.parentElement);
      const next = lists[at + (up ? -1 : 1)];
      if (at < 0 || !next) return;
      if (up) next.append(item); else next.prepend(item);
    }
    btn.focus();
    changed();
  });
}

const options = { handle: "[data-handle]", draggable: "[data-id]", animation: 150, ghostClass: "is-ghost", fallbackOnBody: true };

const structure = document.querySelector("[data-structure]");
if (structure) {
  const lists = () => [...structure.querySelectorAll("[data-topics]")];
  const redraw = () => {
    items(structure).forEach((m, i) => { m.querySelector("[data-number]").textContent = i + 1; });
    lists().forEach((l) => { l.querySelector("[data-empty]").hidden = items(l).length > 0; });
  };
  const changed = () => {
    redraw();
    save(structure.dataset.structure, () => ({
      modules: items(structure).map((m) => ({ id: m.dataset.id, topics: items(m.querySelector("[data-topics]")).map((t) => t.dataset.id) })),
    }));
  };
  new Sortable(structure, { ...options, handle: "[data-module-handle]", onUpdate: changed });
  lists().forEach((l) => new Sortable(l, { ...options, group: "topics", emptyInsertThreshold: 24, onSort: (e) => { if (e.to === e.target) changed(); } }));
  stepButtons(structure, changed);
}

const fields = document.querySelector("[data-fields]");
if (fields) {
  const changed = () => save(fields.dataset.fields, () => ({ ids: items(fields).map((f) => f.dataset.id) }));
  new Sortable(fields, { ...options, onUpdate: changed });
  stepButtons(fields, changed);
}

// Tanlangan turga kerak bo'lmagan sozlamalar yashiriladi (masalan variantlar faqat ro'yxat uchun)
document.querySelectorAll("[data-field-form], [data-switch-form]").forEach((form) => {
  const type = form.querySelector('select[name$="field_type"], [data-switch] select');
  if (!type) return;
  const show = () => form.querySelectorAll("[data-for]").forEach((row) => { row.hidden = !row.dataset.for.split(" ").includes(type.value); });
  type.addEventListener("change", show);
  show();
});
