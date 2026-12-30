// Plagiat sahifalari: o'xshash joy bosilganda ikkinchi ishdagi juftiga o'tadi; guruhda shu joy kimlarda borligini ko'rsatadi.
// scope — butun sahifa yoki baholash bo'limida ochilgan oyna (peek.js)
export function initPlagiarism(scope = document) {
  scope.querySelector("[data-submit-on-change]")?.addEventListener("change", (e) => e.target.form.submit());

  const form = scope.querySelector("[data-check-all]");
  form?.querySelector("[data-check-all-button]").addEventListener("click", () => {
    const boxes = [...form.querySelectorAll('input[name="ish"]')];
    const on = boxes.some((b) => !b.checked);
    boxes.forEach((b) => { b.checked = on; });
  });

  const root = scope.querySelector("[data-same]");
  if (!root) return;
  const marks = [...root.querySelectorAll("mark.same")];

  // faqat panel suriladi, sahifaning o'zi joyida qoladi
  const reveal = (mark) => {
    const panel = mark.closest(".same-panel");
    const top = mark.getBoundingClientRect().top - panel.getBoundingClientRect().top + panel.scrollTop;
    panel.scrollTo({ top: Math.max(0, top - panel.clientHeight / 3), behavior: "smooth" });
  };
  const choose = (mark) => {
    root.querySelectorAll(".is-active").forEach((m) => m.classList.remove("is-active"));
    mark.classList.add("is-active");
    if (mark.dataset.who) {
      const who = mark.dataset.who.split(" ");
      root.querySelectorAll("[data-student]").forEach((row) => row.classList.toggle("is-off", !who.includes(row.dataset.student)));
    }
    const twin = document.getElementById(mark.dataset.to);
    if (twin) {
      twin.classList.add("is-active");
      reveal(twin);
    }
  };
  root.addEventListener("click", (e) => {
    const mark = e.target.closest("mark.same");
    if (mark) choose(mark);
  });
  root.addEventListener("keydown", (e) => {
    if ((e.key === "Enter" || e.key === " ") && e.target.matches("mark.same")) {
      e.preventDefault();
      choose(e.target);
    }
  });

  // yonma-yon sahifada chap ish bo'yicha yuradi
  const steps = marks.filter((m) => !m.id || m.id.startsWith("a-"));
  let at = -1;
  scope.querySelector("[data-same-next]")?.addEventListener("click", () => {
    if (!steps.length) return;
    at = (at + 1) % steps.length;
    choose(steps[at]);
    reveal(steps[at]);
  });
}
