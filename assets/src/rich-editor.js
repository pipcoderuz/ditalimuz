// Rich text editor (TipTap, MIT). textarea[data-rich] larni vizual editorga aylantiradi.
import { looksLikeCode } from "./chat-compose.js";
import { Editor, Mark, Node, mergeAttributes } from "@tiptap/core";
import { TextSelection } from "@tiptap/pm/state";
import StarterKit from "@tiptap/starter-kit";
import Image from "@tiptap/extension-image";
import { Table, TableRow, TableCell, TableHeader } from "@tiptap/extension-table";
import TextAlign from "@tiptap/extension-text-align";
import Placeholder from "@tiptap/extension-placeholder";
import Highlight from "@tiptap/extension-highlight";
import Subscript from "@tiptap/extension-subscript";
import Superscript from "@tiptap/extension-superscript";
import Youtube from "@tiptap/extension-youtube";
import CodeBlockLowlight from "@tiptap/extension-code-block-lowlight";
import { createLowlight } from "lowlight";
import {
  Bold, Code, Columns2, Ellipsis, Highlighter, ImagePlus, Italic, Link, List, ListOrdered, Minus, Redo2, RemoveFormatting, SquareCode, SquarePlay,
  Strikethrough, Subscript as SubIcon, Superscript as SupIcon, Table as TableIcon, TextAlignCenter, TextAlignEnd, TextAlignStart, TextQuote,
  Underline, Undo2, createElement,
} from "lucide";
import python from "highlight.js/lib/languages/python";
import javascript from "highlight.js/lib/languages/javascript";
import typescript from "highlight.js/lib/languages/typescript";
import java from "highlight.js/lib/languages/java";
import cpp from "highlight.js/lib/languages/cpp";
import c from "highlight.js/lib/languages/c";
import csharp from "highlight.js/lib/languages/csharp";
import go from "highlight.js/lib/languages/go";
import rust from "highlight.js/lib/languages/rust";
import php from "highlight.js/lib/languages/php";
import kotlin from "highlight.js/lib/languages/kotlin";
import swift from "highlight.js/lib/languages/swift";
import sql from "highlight.js/lib/languages/sql";
import xml from "highlight.js/lib/languages/xml";
import css from "highlight.js/lib/languages/css";
import json from "highlight.js/lib/languages/json";
import bash from "highlight.js/lib/languages/bash";
import { shrinkImage } from "./images.js";
import { tr } from "./text.js";

const lowlight = createLowlight({ python, javascript, typescript, java, cpp, c, csharp, go, rust, php, kotlin, swift, sql, xml, css, json, bash });
const LANGS = [
  ["", "Oddiy matn"], ["python", "Python"], ["javascript", "JavaScript"], ["typescript", "TypeScript"], ["java", "Java"],
  ["cpp", "C++"], ["c", "C"], ["csharp", "C#"], ["go", "Go"], ["rust", "Rust"], ["php", "PHP"], ["kotlin", "Kotlin"],
  ["swift", "Swift"], ["sql", "SQL"], ["xml", "HTML/XML"], ["css", "CSS"], ["json", "JSON"], ["bash", "Bash"],
];

const BLOCKS = [["p", "Oddiy matn"], ["2", "Katta sarlavha"], ["3", "O'rta sarlavha"], ["4", "Kichik sarlavha"]];
const BOXES = [["", "Ramsiz"], ["plain", "Oddiy ram"], ["info", "Ma'lumot (ko'k)"], ["success", "To'g'ri (yashil)"],
  ["warning", "Diqqat (sariq)"], ["danger", "Muhim (qizil)"]];
const COLORS = [["", "Odatiy rang"], ["red", "Qizil"], ["orange", "To'q sariq"], ["green", "Yashil"], ["blue", "Ko'k"],
  ["purple", "Binafsha"], ["gray", "Kulrang"]];

// ---------- Qo'shimcha elementlar. Ruxsat etilgan data-* qiymatlari accounts/richtext.py (DATA_VALUES) bilan bir xil bo'lsin ----------
const dataAttr = (name, fallback = null) => ({
  default: fallback,
  parseHTML: (e) => e.getAttribute(name) || fallback,
  renderHTML: (attrs) => { const v = attrs[name.slice(5)]; return v ? { [name]: v } : {}; },
});

const Picture = Image.extend({
  addAttributes() {
    return { ...this.parent?.(), align: dataAttr("data-align"), width: dataAttr("data-width"), frame: dataAttr("data-frame") };
  },
});
const Box = Node.create({
  name: "box", group: "block", content: "block+", defining: true,
  addAttributes() { return { box: dataAttr("data-box", "plain") }; },
  parseHTML() { return [{ tag: "div[data-box]" }]; },
  renderHTML({ HTMLAttributes }) { return ["div", HTMLAttributes, 0]; },
});
const Columns = Node.create({
  name: "columns", group: "block", content: "column{2}", isolating: true,
  parseHTML() { return [{ tag: "div[data-cols]" }]; },
  renderHTML({ HTMLAttributes }) { return ["div", mergeAttributes(HTMLAttributes, { "data-cols": "2" }), 0]; },
});
const Column = Node.create({
  name: "column", content: "block+", isolating: true,
  parseHTML() { return [{ tag: "div[data-col]" }]; },
  renderHTML({ HTMLAttributes }) { return ["div", mergeAttributes(HTMLAttributes, { "data-col": "1" }), 0]; },
});
const TextColor = Mark.create({
  name: "textColor",
  addAttributes() { return { color: dataAttr("data-color") }; },
  parseHTML() { return [{ tag: "span[data-color]" }]; },
  renderHTML({ HTMLAttributes }) { return ["span", HTMLAttributes, 0]; },
});

// ---------- Yordamchilar ----------
function cookie(name) {
  const m = document.cookie.match(new RegExp("(?:^|; )" + name + "=([^;]*)"));
  return m ? decodeURIComponent(m[1]) : "";
}

const UPLOAD_ERRORS = {
  403: "Rasm yuklanmadi: sahifani yangilab, qaytadan urinib ko'ring.",
  413: "Rasm server chegarasidan katta. Kichikroq rasm tanlang.",
};

async function uploadImage(file, url) {
  const small = await shrinkImage(file);
  const fd = new FormData();
  fd.append("image", small, small.name || "rasm");
  let res;
  try {
    res = await fetch(url, { method: "POST", body: fd, headers: { "X-CSRFToken": cookie("csrftoken") }, credentials: "same-origin" });
  } catch (e) {
    throw new Error(tr("Internet aloqasi uzildi, rasm yuklanmadi. Qaytadan urinib ko'ring."));
  }
  if (res.redirected) throw new Error(tr("Tizimdan chiqib ketgansiz. Boshqa oynada qayta kirib, rasmni yana yuklang."));
  const data = await res.json().catch(() => ({}));
  if (!res.ok || !data.url) throw new Error(data.error || tr(UPLOAD_ERRORS[res.status] || "Rasm yuklanmadi (server xatosi {kod}).", { kod: res.status }));
  return data.url;
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text) e.textContent = text;
  return e;
}

const isImage = (f) => f.type.startsWith("image/") || /\.(heic|heif)$/i.test(f.name);
const isEmptyParagraph = (node) => node.type.name === "paragraph" && !node.content.size;

function build(textarea) {
  if (textarea.dataset.rteReady || textarea.name.includes("__prefix__")) return;
  textarea.dataset.rteReady = "1";
  const compact = textarea.dataset.rich === "compact";
  const uploadUrl = textarea.dataset.uploadUrl || "/yuklash/rasm/";
  const form = textarea.closest("form");
  const wrap = el("div", compact ? "rte rte-compact" : "rte");
  const toolbar = el("div", "rte-toolbar"), ask = el("div", "rte-ask"), host = el("div", "rte-host");
  const context = el("div", "rte-context"), status = el("div", "rte-status");
  toolbar.setAttribute("role", "toolbar");
  status.setAttribute("role", "status");
  ask.hidden = context.hidden = status.hidden = true;
  wrap.append(toolbar, ask, host, context, status);
  textarea.parentNode.insertBefore(wrap, textarea);
  textarea.style.display = "none";
  if (textarea.getAttribute("aria-invalid") === "true") wrap.classList.add("rte-invalid");

  const say = (text, kind = "") => {
    status.textContent = tr(text);
    status.className = `rte-status ${kind}`;
    status.hidden = !text;
  };

  // ---------- Rasm yuklash ----------
  // Yuklanayotganda matn o'zgarsa, rasm tushadigan joy ham birga siljiydi
  const marks = new Set();
  let pending = 0, waitingSubmit = null;

  async function track(job) {
    pending += 1;
    say("Rasm yuklanmoqda…");
    let ok = true;
    try {
      await job();
    } catch (e) {
      ok = false;
      waitingSubmit = null;
      say(e.message, "error");
    }
    pending -= 1;
    if (!ok || pending) return;
    say("Rasm qo'shildi. O'lchami va joyini o'zgartirish uchun rasm ustiga bosing.");
    if (waitingSubmit) { const btn = waitingSubmit.button; waitingSubmit = null; form.requestSubmit(btn); }
  }

  function placeImage(src, alt, pos) {
    const { state, view } = editor;
    const image = state.schema.nodes.image.create({ src, alt });
    const $pos = state.doc.resolve(Math.min(pos, state.doc.content.size));
    const tr = state.tr;
    let at = $pos.pos;
    if ($pos.parent.isTextblock) {
      const replaceEmpty = isEmptyParagraph($pos.parent) && $pos.node($pos.depth - 1).type.name !== "listItem";
      at = replaceEmpty ? $pos.before() : $pos.after();   // matn yoki kod o'rtasidan bo'lib yubormaymiz — ostiga qo'yamiz
      tr.replaceWith(at, $pos.after(), image);
    } else tr.insert(at, image);
    const after = tr.doc.resolve(at + image.nodeSize);
    if (!after.nodeAfter?.isTextblock) tr.insert(after.pos, state.schema.nodes.paragraph.create());
    tr.setSelection(TextSelection.near(tr.doc.resolve(at + image.nodeSize + 1)));
    view.dispatch(tr.scrollIntoView());
  }

  async function insertFiles(files, pos = editor.state.selection.to) {
    const mark = { pos };
    marks.add(mark);
    await track(async () => {
      for (const file of files) {
        const src = await uploadImage(file, uploadUrl);
        placeImage(src, file.name.replace(/\.[^.]*$/, ""), mark.pos);
        mark.pos = editor.state.selection.from;
      }
    });
    marks.delete(mark);
  }

  // Boshqa sahifa yoki hujjatdan nusxalangan matn ichidagi (base64) rasmlar ham serverga yuklanadi
  const adopting = new Set();
  function adoptInlineImages() {
    const found = new Set();
    editor.state.doc.descendants((node) => {
      const src = node.type.name === "image" ? node.attrs.src || "" : "";
      if (/^(data|blob|file):/.test(src) && !adopting.has(src)) found.add(src);
    });
    found.forEach((src) => {
      adopting.add(src);
      const swap = (url) => {
        const tr = editor.state.tr, hits = [];
        tr.doc.descendants((node, pos) => { if (node.type.name === "image" && node.attrs.src === src) hits.unshift([node, pos]); });
        hits.forEach(([node, pos]) => (url ? tr.setNodeMarkup(pos, null, { ...node.attrs, src: url }) : tr.delete(pos, pos + node.nodeSize)));
        editor.view.dispatch(tr);
      };
      track(async () => {
        try {
          const blob = await fetch(src).then((r) => r.blob()).catch(() => { throw new Error(tr("Nusxalangan matndagi rasmni o'qib bo'lmadi. Uni alohida fayl qilib yuklang.")); });
          swap(await uploadImage(new File([blob], "rasm", { type: blob.type }), uploadUrl));
        } catch (e) { swap(null); throw e; }
        finally { adopting.delete(src); }
      });
    });
  }

  const sync = () => { textarea.value = editor.isEmpty ? "" : editor.getHTML(); };

  const editor = new Editor({
    element: host,
    content: textarea.value || "",
    extensions: [
      StarterKit.configure({ codeBlock: false, heading: { levels: [2, 3, 4] }, link: { openOnClick: false, autolink: true } }),
      CodeBlockLowlight.configure({ lowlight, enableTabIndentation: true, tabSize: 4 }),
      Picture.configure({ inline: false, allowBase64: true }),
      Box, Columns, Column, TextColor, Subscript, Superscript,
      Table.configure({ resizable: false }), TableRow, TableHeader, TableCell,
      TextAlign.configure({ types: ["heading", "paragraph"] }),
      Highlight,
      Youtube.configure({ width: 640, height: 360, nocookie: true }),
      Placeholder.configure({ placeholder: textarea.getAttribute("placeholder") || (compact ? tr("Matn, kod yoki rasm…") : tr("Matn yozing…")) }),
    ],
    editorProps: {
      attributes: { class: "rte-content", role: "textbox", "aria-multiline": "true", ...(textarea.getAttribute("aria-label") && { "aria-label": textarea.getAttribute("aria-label") }) },
      handlePaste(view, event) {
        const data = event.clipboardData, plain = data?.getData("text/plain") || "";
        // Talaba javobi: nusxalangan kod chekinishlari bilan kod bloki bo'lib tushadi
        if (textarea.dataset.paste === "code" && !editor.isActive("codeBlock") && looksLikeCode(plain)) {
          editor.chain().focus().insertContent([{ type: "codeBlock", content: [{ type: "text", text: plain.replace(/\r\n?/g, "\n").replace(/\n+$/, "") }] }, { type: "paragraph" }]).run();
          return true;
        }
        const files = [...(data?.files || [])].filter(isImage);
        if (!files.length) return false;
        // Word/Excel matn bilan birga uning suratini ham beradi: matn bo'lsa, matnni qo'yamiz
        if (data.getData("text/plain").trim()) return false;
        insertFiles(files);
        return true;
      },
      handleDrop(view, event, slice, moved) {
        const files = moved ? [] : [...(event.dataTransfer?.files || [])].filter(isImage);
        if (!files.length) return false;
        event.preventDefault();
        insertFiles(files, view.posAtCoords({ left: event.clientX, top: event.clientY })?.pos);
        return true;
      },
    },
    onTransaction: ({ transaction }) => { if (transaction.docChanged) marks.forEach((m) => { m.pos = transaction.mapping.map(m.pos); }); },
    onUpdate: () => { sync(); wrap.classList.remove("rte-invalid"); adoptInlineImages(); },
  });

  // ---------- Buyruqlar ----------
  const c = () => editor.chain().focus();

  function ancestor(name) {
    const { $from } = editor.state.selection;
    for (let d = $from.depth; d > 0; d -= 1) if ($from.node(d).type.name === name) return { node: $from.node(d), pos: $from.before(d) };
    return null;
  }

  // Ram yoki ustunlarni olib tashlaydi, ichidagi matn joyida qoladi
  function unwrap(name) {
    const hit = ancestor(name);
    if (!hit) return;
    const blocks = [];
    hit.node.forEach((child) => (name === "columns" ? child.forEach((b) => { if (!isEmptyParagraph(b)) blocks.push(b); }) : blocks.push(child)));
    if (!blocks.length) blocks.push(editor.schema.nodes.paragraph.create());
    const tr = editor.state.tr.replaceWith(hit.pos, hit.pos + hit.node.nodeSize, blocks);
    editor.view.dispatch(tr.setSelection(TextSelection.near(tr.doc.resolve(hit.pos + 1))));
    editor.view.focus();
  }

  function setBox(kind) {
    if (!kind) unwrap("box");
    else if (editor.isActive("box")) c().updateAttributes("box", { box: kind }).run();
    else c().wrapIn("box", { box: kind }).run();
  }

  function replaceWithColumns(from, to, left, right, cursorInRight) {
    const { columns, column, paragraph } = editor.schema.nodes;
    const fill = (blocks) => column.create(null, blocks.length ? blocks : [paragraph.create()]);
    const first = fill(left);
    const tr = editor.state.tr.replaceWith(from, to, columns.create(null, [first, fill(right)]));
    const end = tr.mapping.map(to);
    if (!tr.doc.resolve(end).nodeAfter) tr.insert(end, paragraph.create());
    if (cursorInRight) tr.setSelection(TextSelection.near(tr.doc.resolve(from + 1 + first.nodeSize + 1)));
    editor.view.dispatch(tr.scrollIntoView());
    editor.view.focus();
  }

  const canHoldColumns = (node) => ["doc", "box"].includes(node.type.name);

  function toggleColumns() {
    if (ancestor("columns")) { unwrap("columns"); return; }
    if (editor.isActive("image")) { putBeside(); return; }
    const { $from, $to } = editor.state.selection;
    const range = $from.blockRange($to, canHoldColumns);
    if (!range) return;
    const blocks = [];
    for (let i = range.startIndex; i < range.endIndex; i += 1) blocks.push(range.parent.child(i));
    replaceWithColumns(range.start, range.end, blocks, [], true);
  }

  // Tanlangan rasmni o'zidan oldingi matn yoki kodning yoniga qo'yadi
  function putBeside() {
    const { selection } = editor.state;
    const { $from, node } = selection;
    if (!node || !canHoldColumns($from.parent)) return;
    let start = $from.pos, index = $from.index();
    while (index > 0 && isEmptyParagraph($from.parent.child(index - 1))) { index -= 1; start -= $from.parent.child(index).nodeSize; }
    const image = node.type.create({ ...node.attrs, align: null, width: null });
    const prev = index > 0 ? $from.parent.child(index - 1) : null;
    if (prev) replaceWithColumns(start - prev.nodeSize, selection.to, [prev], [image], false);
    else replaceWithColumns(start, selection.to, [image], [], true);
  }

  const lastLang = () => localStorage.getItem("rte-lang") ?? "python";

  function toggleCode() {
    const { from, to, $from, $to } = editor.state.selection;
    if (editor.isActive("codeBlock") || $from.sameParent($to)) { c().toggleCodeBlock({ language: lastLang() || null }).run(); return; }
    // Bir nechta qator belgilangan: har qator alohida emas, hammasi bitta kod blokiga
    const text = editor.state.doc.textBetween(from, to, "\n", "\n");
    c().deleteRange({ from: $from.start(), to: $to.end() })
      .setNode("codeBlock", { language: lastLang() || null }).insertContent({ type: "text", text }).run();
  }

  // prompt() o'rniga muharrir ichidagi kichik qator
  function askUrl(label, value, done) {
    ask.replaceChildren();
    const input = el("input", "rte-input"), ok = el("button", "rte-btn active", tr("Qo'shish")), no = el("button", "rte-btn", tr("Bekor qilish"));
    input.type = "url"; input.value = value; input.placeholder = "https://"; input.setAttribute("aria-label", tr(label));
    ok.type = no.type = "button";
    const close = () => { ask.hidden = true; editor.commands.focus(); };
    const accept = () => { ask.hidden = true; done(input.value.trim()); };
    ok.onclick = accept; no.onclick = close;
    input.onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); accept(); } if (e.key === "Escape") close(); };
    ask.append(el("span", "rte-ask-label", tr(label)), input, ok, no);
    ask.hidden = false;
    input.focus(); input.select();
  }

  function pickImages() {
    const input = el("input");
    input.type = "file"; input.multiple = true;
    input.accept = "image/jpeg,image/png,image/gif,image/webp";   // aniq ro'yxat: iPhone HEIC suratni o'zi JPEG qilib beradi
    input.onchange = () => input.files.length && insertFiles([...input.files]);
    input.click();
  }

  function editLink() {
    askUrl("Havola", editor.getAttributes("link").href || "", (url) => {
      if (!url) { c().extendMarkRange("link").unsetLink().run(); return; }
      const href = /^(https?:|mailto:|\/|#)/i.test(url) ? url : `https://${url}`;
      if (editor.state.selection.empty && !editor.isActive("link")) {
        c().insertContent({ type: "text", text: url, marks: [{ type: "link", attrs: { href } }] }).run();
      } else c().extendMarkRange("link").setLink({ href }).run();
    });
  }

  function addVideo() {
    askUrl("YouTube havolasi", "", (url) => {
      if (url && !c().setYoutubeVideo({ src: url }).run()) say("Bu YouTube havolasiga o'xshamaydi.", "error");
    });
  }

  // ---------- Asboblar paneli ----------
  const refreshers = [];

  function button(parent, icon, title, run, active, disabled) {
    const b = el("button", "rte-btn");
    b.type = "button"; b.title = tr(title); b.setAttribute("aria-label", b.title);
    if (typeof icon === "string") b.textContent = tr(icon); else b.append(createElement(icon, { width: 17, height: 17, "aria-hidden": "true" }));
    b.onmousedown = (e) => e.preventDefault();
    b.onclick = run;
    parent.append(b);
    refreshers.push(() => {
      if (active) { const on = !!active(); b.classList.toggle("active", on); b.setAttribute("aria-pressed", on); }
      if (disabled) b.disabled = !!disabled();
    });
    return b;
  }
  function select(parent, title, options, current, run) {
    const s = el("select", "rte-select");
    s.title = tr(title); s.setAttribute("aria-label", s.title);
    options.forEach(([v, t]) => { const o = el("option", "", tr(t)); o.value = v; s.append(o); });
    s.onchange = () => run(s.value);
    parent.append(s);
    refreshers.push(() => { s.value = current(); });
    return s;
  }
  const sep = (parent) => parent.append(el("span", "rte-sep"));

  const setBlock = (v) => (v === "p" ? c().setParagraph() : c().setHeading({ level: Number(v) })).run();
  const setColor = (v) => (v ? c().setMark("textColor", { color: v }) : c().unsetMark("textColor")).run();

  if (!compact) {
    select(toolbar, "Matn turi", BLOCKS, () => String(editor.isActive("heading") ? editor.getAttributes("heading").level : "p"), setBlock);
    sep(toolbar);
  }
  button(toolbar, Bold, "Qalin (Ctrl+B)", () => c().toggleBold().run(), () => editor.isActive("bold"));
  button(toolbar, Italic, "Qiya (Ctrl+I)", () => c().toggleItalic().run(), () => editor.isActive("italic"));
  if (!compact) {
    button(toolbar, Underline, "Tagiga chizilgan (Ctrl+U)", () => c().toggleUnderline().run(), () => editor.isActive("underline"));
    button(toolbar, Strikethrough, "Ustidan chizilgan", () => c().toggleStrike().run(), () => editor.isActive("strike"));
    button(toolbar, Highlighter, "Belgilab ko'rsatish", () => c().toggleHighlight().run(), () => editor.isActive("highlight"));
    button(toolbar, SubIcon, "Pastki indeks", () => c().toggleSubscript().run(), () => editor.isActive("subscript"));
    button(toolbar, SupIcon, "Yuqori indeks (daraja)", () => c().toggleSuperscript().run(), () => editor.isActive("superscript"));
    select(toolbar, "Matn rangi", COLORS, () => editor.getAttributes("textColor").color || "", setColor);
  }
  sep(toolbar);
  button(toolbar, Code, "Satr ichida kod", () => c().toggleCode().run(), () => editor.isActive("code"));
  button(toolbar, SquareCode, "Kod bloki", toggleCode, () => editor.isActive("codeBlock"));
  button(toolbar, ImagePlus, "Rasm yuklash", pickImages);
  button(toolbar, Columns2, "Yonma-yon: ikki ustun", toggleColumns, () => ancestor("columns"));
  if (!compact) select(toolbar, "Ram", BOXES, () => (editor.isActive("box") ? editor.getAttributes("box").box : ""), setBox);
  sep(toolbar);
  button(toolbar, List, "Belgilangan ro'yxat", () => c().toggleBulletList().run(), () => editor.isActive("bulletList"));
  if (!compact) {
    button(toolbar, ListOrdered, "Raqamlangan ro'yxat", () => c().toggleOrderedList().run(), () => editor.isActive("orderedList"));
    button(toolbar, TextQuote, "Iqtibos", () => c().toggleBlockquote().run(), () => editor.isActive("blockquote"));
    sep(toolbar);
    [["left", TextAlignStart, "Chapga"], ["center", TextAlignCenter, "Markazga"], ["right", TextAlignEnd, "O'ngga"]].forEach(([v, icon, title]) =>
      button(toolbar, icon, title, () => c().toggleTextAlign(v).run(), () => editor.isActive({ textAlign: v })));
    sep(toolbar);
  }
  button(toolbar, Link, "Havola", editLink, () => editor.isActive("link"));
  if (!compact) {
    button(toolbar, SquarePlay, "YouTube video", addVideo);
    button(toolbar, TableIcon, "Jadval", () => c().insertTable({ rows: 3, cols: 3, withHeaderRow: true }).run(), () => editor.isActive("table"));
    button(toolbar, Minus, "Gorizontal chiziq", () => c().setHorizontalRule().run());
    sep(toolbar);
    button(toolbar, Undo2, "Bekor qilish (Ctrl+Z)", () => c().undo().run(), null, () => !editor.can().undo());
    button(toolbar, Redo2, "Qaytarish (Ctrl+Y)", () => c().redo().run(), null, () => !editor.can().redo());
    button(toolbar, RemoveFormatting, "Formatni tozalash", () => c().clearNodes().unsetAllMarks().run());
  }
  // Telefonda tugmalar bir qatorda turadi, «⋯» hammasini ochadi (keng ekranda ko'rinmaydi)
  const more = button(toolbar, Ellipsis, "Barcha tugmalar", () => more.setAttribute("aria-expanded", toolbar.classList.toggle("is-open")));
  more.classList.add("rte-more");
  more.setAttribute("aria-expanded", "false");

  // ---------- Pastki panel: faqat tanlangan element (kod, rasm, jadval, ustun) sozlamalari ----------
  function contextGroup(label, visible, fill) {
    const g = el("div", "rte-group");
    g.append(el("span", "rte-group-label", tr(label)));
    fill(g);
    context.append(g);
    refreshers.push(() => { g.hidden = !visible(); });
  }
  contextGroup("Kod tili", () => editor.isActive("codeBlock"), (g) => {
    select(g, "Kod tili", LANGS, () => { const v = editor.getAttributes("codeBlock").language || ""; return v === "html" ? "xml" : v; }, (v) => {
      localStorage.setItem("rte-lang", v);
      c().updateAttributes("codeBlock", { language: v || null }).run();
    });
    button(g, "Ostiga yozish", "Kod blokidan chiqib, ostidan davom etish", () => c().insertContentAt(editor.state.selection.$to.after(), { type: "paragraph" }).run());
  });
  contextGroup("Rasm", () => editor.isActive("image"), (g) => {
    const img = () => editor.getAttributes("image");
    const set = (attrs) => () => c().updateAttributes("image", attrs).run();
    button(g, "Yoniga qo'yish", "Rasmni oldingi matn yoki kod yoniga qo'yish", putBeside, null, () => !canHoldColumns(editor.state.selection.$from.parent));
    [["25", "25%"], ["50", "50%"], ["75", "75%"]].forEach(([v, t]) => button(g, t, tr("Kengligi {foiz}", { foiz: t }), set({ width: v }), () => img().width === v));
    button(g, "Asl", "Asl o'lchami", set({ width: null }), () => !img().width);
    [["left", TextAlignStart, "Chapda"], ["center", TextAlignCenter, "Markazda"], ["right", TextAlignEnd, "O'ngda"]].forEach(([v, icon, title]) =>
      button(g, icon, title, set({ align: v }), () => (img().align || "left") === v));
    button(g, "Ram", "Rasm atrofiga ram", () => set({ frame: img().frame ? null : "1" })(), () => img().frame);
    button(g, "O'chirish", "Rasmni o'chirish", () => c().deleteSelection().run());
  });
  contextGroup("Jadval", () => editor.isActive("table"), (g) => {
    button(g, "+ Qator", "Qator qo'shish", () => c().addRowAfter().run());
    button(g, "− Qator", "Qatorni o'chirish", () => c().deleteRow().run());
    button(g, "+ Ustun", "Ustun qo'shish", () => c().addColumnAfter().run());
    button(g, "− Ustun", "Ustunni o'chirish", () => c().deleteColumn().run());
    button(g, "O'chirish", "Jadvalni o'chirish", () => c().deleteTable().run());
  });
  contextGroup("Yonma-yon", () => ancestor("columns"), (g) => {
    button(g, "Bitta ustunga qaytarish", "Ustunlarni birlashtirish", () => unwrap("columns"));
  });

  const refresh = () => {
    refreshers.forEach((f) => f());
    context.hidden = ![...context.children].some((g) => !g.hidden);
  };
  editor.on("transaction", refresh);
  refresh();

  // ---------- Forma bilan bog'lash ----------
  // Tayyor izoh (assets/src/desk.js): yozilgan matn ostiga qo'shiladi, bo'sh maydonni to'ldiradi
  textarea.addEventListener("rte:insert", (e) => {
    const end = editor.state.doc.content.size;
    editor.commands.insertContentAt(editor.isEmpty ? { from: 0, to: end } : end, e.detail);
    sync();
  });
  textarea.addEventListener("rte:focus", () => {
    editor.commands.focus("end");
    editor.view.focus();               // focus() keyingi kadrda ishlaydi: darrov yozilgan harf klaviatura buyrug'iga aylanmasin
  });
  if (textarea.id) {
    const label = document.querySelector(`label[for="${CSS.escape(textarea.id)}"]`);
    if (label) {
      label.addEventListener("click", () => editor.commands.focus());
      editor.view.dom.setAttribute("aria-label", label.textContent.trim());
    }
  }
  form?.addEventListener("submit", (e) => {
    sync();
    if (!pending) return;
    // Rasm yuklanib bo'lmaguncha saqlansa, rasm yo'qoladi: kutamiz va o'zimiz yuboramiz
    e.preventDefault();
    e.stopImmediatePropagation();
    waitingSubmit = { button: e.submitter };
    say("Rasm yuklanmoqda, tugashi bilan saqlanadi…");
  }, true);
}

export function initRichEditors(root = document) {
  root.querySelectorAll("textarea[data-rich]").forEach(build);
}
window.initRichEditors = initRichEditors;
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", () => initRichEditors());
else initRichEditors();
