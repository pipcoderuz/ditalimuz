// Ikki tildagi forma (templates/partials/language_switch.html): form[data-til] qaysi tilning maydonlari ko'rinishini belgilaydi,
// yashirishning o'zi input.css da. ?til=ru bilan ochilsa, forma ruscha maydonlardan boshlanadi.
// Tarjima qilayotgan odam nimani tarjima qilayotganini ko'rib tursin: ruscha maydon ustida o'zbekchasi chiqadi
function showSources(form) {
  form.querySelectorAll('[data-lang="ru"]').forEach((box) => {
    const field = box.previousElementSibling?.matches('[data-lang="uz"]') && box.previousElementSibling.querySelector('textarea, input[type="text"]');
    if (!field) return;
    let line = box.querySelector(":scope > .lang-source");
    if (!line) {
      line = document.createElement("p");
      line.className = "lang-source";
      const mark = box.querySelector(":scope > .lang-mark, :scope > .label");
      if (mark) mark.after(line); else box.prepend(line);
    }
    const html = field.tagName === "TEXTAREA" && field.hasAttribute("data-rich");
    const text = html ? new DOMParser().parseFromString(field.value.replace(/<\/(p|li|pre|h\d|td)>|<br>/g, "$& "), "text/html").body.textContent : field.value;
    line.textContent = text.replace(/\s+/g, " ").trim();
    line.hidden = !line.textContent;
  });
}

export function initLanguages() {
  document.querySelectorAll("[data-lang-switch]").forEach((bar) => {
    const form = bar.closest("form");
    if (!form) return;
    const tabs = [...bar.querySelectorAll("[data-lang-tab]")];
    const show = (lang) => {
      if (lang === "ru") showSources(form);
      form.dataset.til = lang;
      tabs.forEach((t) => t.setAttribute("aria-pressed", String(t.dataset.langTab === lang)));
      form.querySelectorAll("textarea").forEach((t) => t.offsetParent && t.dispatchEvent(new CustomEvent("shown")));
    };
    const wrong = (lang) => form.querySelector(`[data-lang="${lang}"] .field-error`);
    const asked = new URLSearchParams(location.search).get("til") === "ru";
    bar.hidden = false;
    show((wrong("ru") && !wrong("uz")) || (asked && !wrong("uz")) ? "ru" : "uz");
    tabs.forEach((t) => t.addEventListener("click", () => show(t.dataset.langTab)));
    // Brauzer yashirin turgan maydonni «to'ldiring» deb ko'rsata olmaydi va forma jimgina yuborilmay qoladi
    let moved = false;
    form.addEventListener("invalid", (e) => {
      const lang = e.target.closest("[data-lang]")?.dataset.lang;
      if (moved || !lang) return;
      moved = true;
      setTimeout(() => { moved = false; });
      if (lang !== form.dataset.til) show(lang);
    }, true);
  });
}
