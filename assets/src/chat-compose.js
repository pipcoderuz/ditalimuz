// Chatda fayl va kod yuborish: 📎 tugmasi, sudrab tashlash, nusxalab qo'yish, </> (kod) rejimi va tanlangan fayllar ro'yxati.
import { shrinkImage } from "./images.js";
import { siteText } from "./text.js";

export const sizeText = (bytes) => (bytes > 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`);

// Kod ekanini qator boshidagi chekinish va oxiridagi belgilar bildiradi. Adashsa, </> tugmasi bilan o'zgartiriladi.
const CODE_LINE = /^(\t| {2,})\S|[{};]\s*$|^\s*(def |class |import |from \S+ import|#include|public |private |function |const |let |var |return\b|<\/?[a-z][^>]*>|(if|for|while|else|elif|try)\b.*[:{]\s*$)/;
export function looksLikeCode(text) {
  const lines = text.split("\n").filter((l) => l.trim());
  return lines.length > 1 && lines.filter((l) => CODE_LINE.test(l)).length >= lines.length / 3;
}

export function initCompose(box, { toast }) {
  const form = box.querySelector("form"), text = form.querySelector("textarea");
  const picker = form.querySelector("[data-chat-input]"), list = form.querySelector("[data-chat-files]");
  const codeButton = form.querySelector("[data-chat-code]");
  const maxFiles = Number(box.dataset.maxFiles), maxMb = Number(box.dataset.maxMb);
  let files = [];

  function draw() {
    list.hidden = !files.length;
    list.replaceChildren(...files.map((f) => {
      const chip = document.createElement("span"), name = document.createElement("span"), x = document.createElement("button");
      chip.className = "chat-chip";
      name.className = "truncate";
      name.textContent = `📎 ${f.name} · ${sizeText(f.size)}`;
      x.type = "button";
      x.textContent = "✕";
      x.setAttribute("aria-label", `${f.name}: ${siteText("remove_file")}`);
      x.addEventListener("click", () => { files = files.filter((other) => other !== f); draw(); });
      chip.append(name, x);
      return chip;
    }));
  }

  async function add(picked) {
    for (const original of picked) {
      const f = original.type.startsWith("image/") && original.size > 1024 * 1024 ? await shrinkImage(original) : original;
      if (f.size > maxMb * 1024 * 1024) { toast(`${f.name}: ${siteText("file_too_big").replace("{n}", maxMb)}`); continue; }
      if (files.length >= maxFiles) { toast(siteText("too_many_files").replace("{n}", maxFiles)); break; }
      files.push(f);
    }
    draw();
  }

  const isCode = () => codeButton.getAttribute("aria-pressed") === "true";
  function setCode(on) {
    codeButton.setAttribute("aria-pressed", on);
    text.classList.toggle("is-code", on);
    form.querySelector("[data-chat-hint]")?.classList.toggle("invisible", on);       // kodda Enter yangi qator ochadi
  }

  form.querySelector("[data-chat-attach]").addEventListener("click", () => picker.click());
  picker.addEventListener("change", () => { add([...picker.files]); picker.value = ""; });
  codeButton.addEventListener("click", () => { setCode(!isCode()); text.focus(); });
  text.addEventListener("paste", (e) => {
    const pasted = [...e.clipboardData.files];
    if (pasted.length && !e.clipboardData.getData("text/plain")) { e.preventDefault(); add(pasted); return; }
    if (!text.value.trim() && looksLikeCode(e.clipboardData.getData("text/plain"))) setCode(true);
  });
  text.addEventListener("keydown", (e) => {
    if (e.key !== "Tab" || !isCode() || e.shiftKey || !text.value) return;            // bo'sh maydonda Tab odatdagidek keyingisiga o'tadi
    e.preventDefault();
    text.setRangeText("    ", text.selectionStart, text.selectionEnd, "end");
  });

  let depth = 0;
  const withFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  box.addEventListener("dragenter", (e) => { if (withFiles(e)) { e.preventDefault(); depth += 1; box.classList.add("is-over"); } });
  box.addEventListener("dragleave", (e) => { if (withFiles(e) && (depth -= 1) <= 0) { depth = 0; box.classList.remove("is-over"); } });
  box.addEventListener("dragover", (e) => { if (withFiles(e)) e.preventDefault(); });
  box.addEventListener("drop", (e) => {
    if (!withFiles(e)) return;
    e.preventDefault();
    depth = 0;
    box.classList.remove("is-over");
    add([...e.dataTransfer.files]);
  });

  return { files: () => files, isCode, clear: () => { files = []; draw(); setCode(false); } };
}
