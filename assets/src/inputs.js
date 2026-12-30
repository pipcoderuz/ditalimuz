// Oddiy maydonlarni yaxshilash: textarea bo'yi matnga qarab o'sadi, belgi sanagich, parolni ko'rsatish,
// faylni sudrab tashlash va oldindan ko'rish, formaga qator qo'shish.
import { Eye, EyeOff, createElement } from "lucide";
import { sizeText } from "./chat-compose.js";
import { shrinkImage } from "./images.js";
import { siteText } from "./text.js";

function make(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text) e.textContent = text;
  return e;
}

// Bitta element bir nechta yaxshilash olishi mumkin, lekin har birini faqat bir marta
const done = new WeakMap();
const each = (root, selector, fn) => root.querySelectorAll(selector).forEach((e) => {
  const applied = done.get(e) || new Set();
  if (applied.has(fn)) return;
  done.set(e, applied.add(fn));
  fn(e);
});

function autoGrow(area) {
  const fit = () => {
    if (!area.offsetParent) return;
    const border = area.offsetHeight - area.clientHeight;
    area.style.height = "auto";
    area.style.height = `${Math.min(area.scrollHeight + border, 480)}px`;
  };
  area.addEventListener("input", fit);
  area.addEventListener("shown", fit);        // yashirin turgan maydon ochildi (languages.js)
  fit();
}

function charCount(input) {
  const max = input.maxLength;
  if (max < 60) return;
  const count = make("div", "char-count");
  count.hidden = true;
  input.after(count);
  // Faqat chegaraga yaqinlashganda ko'rinadi — har maydon ostida raqam turmasin
  input.addEventListener("input", () => {
    const used = input.value.length;
    count.hidden = used < max * 0.7;
    count.textContent = `${used} / ${max}`;
    count.classList.toggle("is-near", used >= max * 0.95);
  });
}

function passwordEye(input) {
  const wrap = make("div", "input-wrap"), btn = make("button", "input-eye");
  btn.type = "button";
  input.replaceWith(wrap);
  wrap.append(input, btn);
  const draw = () => {
    const shown = input.type === "text";
    btn.replaceChildren(createElement(shown ? EyeOff : Eye, { width: 18, height: 18 }));
    btn.setAttribute("aria-label", shown ? siteText("hide_password") : siteText("show_password"));
  };
  btn.addEventListener("click", () => { input.type = input.type === "password" ? "text" : "password"; draw(); });
  draw();
}

function dropzone(input) {
  const zone = make("div", "dropzone"), preview = make("div", "dropzone-preview");
  const images = (input.accept || "").includes("image");
  input.replaceWith(zone);
  zone.append(input, make("p", "field-help", images ? siteText("drop_image") : siteText("drop_file")), preview);
  preview.hidden = true;
  let url = "", picked = [];

  // Bir nechta fayl maydoni: har tanlashda avvalgilariga qo'shiladi, keraksizi ✕ bilan olinadi
  function setPicked(files) {
    const dt = new DataTransfer();
    files.forEach((f) => dt.items.add(f));
    input.files = dt.files;
    picked = files;
    preview.hidden = !files.length;
    preview.classList.add("flex-wrap");
    preview.replaceChildren(...files.map((f) => {
      const chip = make("span", "chat-chip"), x = make("button", "", "✕");
      x.type = "button";
      x.setAttribute("aria-label", `${f.name}: ${siteText("remove_file")}`);
      x.addEventListener("click", () => setPicked(picked.filter((other) => other !== f)));
      chip.append(make("span", "truncate", `${f.name} · ${sizeText(f.size)}`), x);
      return chip;
    }));
  }

  async function show() {
    if (input.multiple) { setPicked([...picked, ...input.files]); return; }
    let file = input.files[0];
    if (file && images && file.type.startsWith("image/")) {
      const small = await shrinkImage(file, 1600);
      if (input.files[0] !== file) return;                  // bu orada boshqa fayl tanlandi
      if (small !== file) {
        const dt = new DataTransfer();
        dt.items.add(small);
        input.files = dt.files;
        file = small;
      }
    }
    if (url) URL.revokeObjectURL(url);
    url = "";
    preview.replaceChildren();
    preview.hidden = !file;
    if (!file) return;
    if (file.type.startsWith("image/")) {
      const img = make("img");
      img.src = url = URL.createObjectURL(file);
      img.alt = "";
      preview.append(img);
    }
    preview.append(make("span", "min-w-0 truncate", `${file.name} · ${sizeText(file.size)}`));
  }
  input.addEventListener("change", show);
  let depth = 0;
  zone.addEventListener("dragenter", (e) => { e.preventDefault(); depth += 1; zone.classList.add("is-over"); });
  zone.addEventListener("dragleave", () => { depth -= 1; if (!depth) zone.classList.remove("is-over"); });
  zone.addEventListener("dragover", (e) => e.preventDefault());
  zone.addEventListener("drop", (e) => {
    e.preventDefault();
    depth = 0;
    zone.classList.remove("is-over");
    const files = [...e.dataTransfer.files].slice(0, input.multiple ? undefined : 1);
    if (!files.length) return;
    const dt = new DataTransfer();
    files.forEach((f) => dt.items.add(f));
    input.files = dt.files;
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
}

// Django formset: [data-formset=prefix] ichida [data-rows], <template>, [data-add-row]; har qator [data-row]
function formset(box) {
  const total = box.querySelector(`[name="${box.dataset.formset}-TOTAL_FORMS"]`);
  const rows = box.querySelector("[data-rows]"), template = box.querySelector("template");

  box.querySelector("[data-add-row]").addEventListener("click", () => {
    const holder = make("div");
    holder.innerHTML = template.innerHTML.replaceAll("__prefix__", total.value);
    const row = holder.firstElementChild;
    total.value = Number(total.value) + 1;
    rows.append(row);
    enhance(row);
    window.initRichEditors?.(row);
    [...row.querySelectorAll(".rte-content, input:not([type=hidden]), textarea")].find((f) => f.offsetParent && f.type !== "checkbox")?.focus();
  });
  box.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-remove-row]");
    if (!btn) return;
    const row = btn.closest("[data-row]"), del = row.querySelector('input[name$="-DELETE"]');
    row.querySelectorAll("[data-correct] input").forEach((i) => { i.checked = false; });
    if (row.dataset.row === "saved" && del) { del.checked = true; row.hidden = true; } else row.remove();
  });
}

// Qatorlarni ↑ ↓ bilan tartiblash: [data-sortable] ichida [data-row], tugmalar [data-move="-1|1"], yashirin [name$="-order"].
// data-parent bir xil qatorlar o'zaro almashadi; ota qator ichki qatorlari (data-parent = uning data-id si) bilan birga suriladi.
function sortable(box) {
  const rows = () => [...box.querySelectorAll("[data-row]")];
  const number = () => rows().forEach((r, i) => { r.querySelector('input[name$="-order"]').value = i + 1; });
  const block = (r) => [r, ...(r.dataset.id ? rows().filter((c) => c.dataset.parent === r.dataset.id) : [])];
  box.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-move]");
    if (!btn) return;
    const row = btn.closest("[data-row]"), up = btn.dataset.move === "-1";
    const peers = rows().filter((r) => !r.hidden && (r.dataset.parent || "") === (row.dataset.parent || ""));
    const other = peers[peers.indexOf(row) + (up ? -1 : 1)];
    if (!other) return;
    if (up) other.before(...block(row)); else block(other).at(-1).after(...block(row));
    number();
    btn.focus();
    row.scrollIntoView({ block: "nearest" });
  });
  box.closest("form").addEventListener("submit", number);
}

// Menyu bandi: tayyor sahifa tanlansa, havola maydoni yashirinadi
function routeSelect(select) {
  const url = select.closest("[data-row]").querySelector("[data-url]");
  const fit = () => { url.hidden = Boolean(select.value); };
  select.addEventListener("change", fit);
  fit();
}

// Ro'yxatdan yozib qidirish: input[data-filter="#ro'yxat"], ichida [data-filter-row], bo'sh qolgan [data-filter-group] yashirinadi
function filterList(input) {
  const list = document.querySelector(input.dataset.filter);
  const text = (r) => [r.textContent, ...[...r.querySelectorAll("input")].flatMap((i) => [i.value, i.placeholder])].join(" ").toLowerCase();
  input.addEventListener("input", () => {
    const q = input.value.trim().toLowerCase();
    list.querySelectorAll("[data-filter-group]").forEach((g) => {
      const found = [...g.querySelectorAll("[data-filter-row]")].filter((r) => { r.hidden = Boolean(q) && !text(r).includes(q); return !r.hidden; });
      g.hidden = !found.length;
      if (q) g.open = true;
    });
  });
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") e.preventDefault(); });
}

// Uzun ro'yxatda faqat o'zgargan maydonlar yuboriladi: boshqa oynada saqlangan yozuv ustiga eskisi yozilib qolmaydi
function sendChanged(form) {
  const fields = [...form.querySelectorAll("[data-filter-row] input")];
  form.addEventListener("submit", () => fields.forEach((i) => { i.disabled = i.value === i.defaultValue; }));
  window.addEventListener("pageshow", () => fields.forEach((i) => { i.disabled = false; }));
}

// Test savoli: «bitta to'g'ri javob» turida variant belgilansa, qolganlaridan belgi olinadi
function correctChoices(box) {
  const kind = box.closest("form").querySelector('[name="kind"]');
  const boxes = () => [...box.querySelectorAll("[data-correct] input")];
  const single = () => kind?.value === "single";
  box.addEventListener("change", (e) => {
    if (single() && e.target.closest("[data-correct]") && e.target.checked) boxes().forEach((i) => { if (i !== e.target) i.checked = false; });
  });
  // Har savol turining o'z maydonlari bor: [data-kinds="match order"] faqat shu turlarda ko'rinadi (yangi qatorda ham)
  const form = box.closest("form"), sensitive = form.querySelector('[name="case_sensitive"]')?.closest(".mb-4");
  const show = () => {
    if (sensitive) sensitive.hidden = kind?.value !== "short";
    [form, box.querySelector("template").content].forEach((root) => root.querySelectorAll("[data-kinds]").forEach((e) => {
      e.hidden = !e.dataset.kinds.split(" ").includes(kind?.value);
    }));
  };
  show();
  kind?.addEventListener("change", () => {
    if (single()) boxes().filter((i) => i.checked).slice(1).forEach((i) => { i.checked = false; });
    show();
    box.querySelectorAll("textarea.input").forEach((a) => a.dispatchEvent(new Event("input")));       // yashirin turganda bo'yi o'lchanmagan
  });
}

// Ro'yxatdan tanlash: «hammasini belgilash» va tugmadagi son
function pickList(form) {
  const all = form.querySelector("[data-pick-all]"), count = form.querySelector("[data-pick-count]");
  const boxes = [...form.querySelectorAll('[name="pick"]')];
  const draw = () => {
    const n = boxes.filter((b) => b.checked).length;
    count.textContent = n;
    all.checked = n > 0 && n === boxes.length;
    all.indeterminate = n > 0 && n < boxes.length;
  };
  all.addEventListener("change", () => { boxes.forEach((b) => { b.checked = all.checked; }); draw(); });
  boxes.forEach((b) => b.addEventListener("change", draw));
  draw();
}

export function enhance(root) {
  each(root, "textarea.input:not([data-chat] textarea)", autoGrow);
  each(root, 'input.input[maxlength]:not([type="password"]), textarea.input[maxlength]:not([data-chat] textarea)', charCount);
  each(root, 'input[type="password"].input', passwordEye);
  each(root, 'input[type="file"].file-input', dropzone);
  each(root, "[data-formset]", formset);
  each(root, "[data-choices]", correctChoices);
  each(root, "[data-pick-form]", pickList);
  each(root, "[data-sortable]", sortable);
  each(root, "[data-route]", routeSelect);
  each(root, "[data-filter]", filterList);
  each(root, "[data-send-changed]", sendChanged);
}

function zoomImages() {
  document.addEventListener("click", (e) => {
    const img = e.target.closest(".rich img");
    if (!img || img.closest("a, label, .rte")) return;
    const dialog = make("dialog", "img-zoom"), big = make("img");
    big.src = img.src;
    big.alt = img.alt;
    dialog.append(big);
    dialog.addEventListener("click", () => dialog.close());
    dialog.addEventListener("close", () => dialog.remove());
    document.body.append(dialog);
    dialog.showModal();
  });
}

export function initInputs() {
  enhance(document);
  zoomImages();
}
