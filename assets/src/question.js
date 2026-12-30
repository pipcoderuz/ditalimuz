// Savolga javob maydonlari (templates/assessments/_question_inputs.html): test topshirish va mashq uchun umumiy.
// Javob — qiymatlar ro'yxati. Tartiblashda yashirin maydonlar talaba biror qatorni surgandan keyin yoqiladi.
const fields = (box) => [...box.querySelectorAll('[name^="q_"], [name="choice"]')];
const checkable = (f) => f.type === "radio" || f.type === "checkbox";

export function values(box) {
  return fields(box).filter((f) => !f.disabled && f.value.trim() && (!checkable(f) || f.checked)).map((f) => f.value);
}

// Juftlashda hamma juft tanlangandan keyingina javob berilgan hisoblanadi
export function answered(box) {
  const selects = fields(box).filter((f) => f.tagName === "SELECT");
  return selects.length ? selects.every((s) => s.value) : values(box).length > 0;
}

export function restore(box, saved) {
  const list = box.querySelector("[data-order]");
  if (list) {
    if (!saved.length) return;
    const rows = [...list.children], place = (r) => saved.indexOf(r.querySelector("input").value);
    if (rows.some((r) => place(r) < 0)) return;
    list.append(...rows.sort((a, b) => place(a) - place(b)));
    renumber(list);
    return;
  }
  fields(box).forEach((f) => {
    if (checkable(f)) f.checked = saved.includes(f.value);
    else if (f.tagName === "SELECT") f.value = [...f.options].map((o) => o.value).find((v) => v && saved.includes(v)) || "";
    else f.value = saved[0] || "";
  });
}

function renumber(list) {
  [...list.children].forEach((row, i) => {
    row.querySelector("[data-place]").textContent = i + 1;
    row.querySelector("input").disabled = false;
  });
}

export function initAnswers(root) {
  root.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-shift]");
    if (!btn) return;
    const row = btn.closest("li"), up = btn.dataset.shift === "-1", other = up ? row.previousElementSibling : row.nextElementSibling;
    if (!other) return;
    if (up) other.before(row); else other.after(row);
    renumber(row.parentElement);
    btn.focus();
    row.scrollIntoView({ block: "nearest" });
    row.querySelector("input").dispatchEvent(new Event("change", { bubbles: true }));
  });
  // Bir qatorli javobda Enter butun testni yuborib qo'ymasin
  root.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches("input[data-written]") && !e.target.closest("[data-practice]")) e.preventDefault(); });
}
