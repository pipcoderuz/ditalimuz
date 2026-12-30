// Darsdagi chap menyu. Keng ekranda sahifa yonida turadi (holati eslab qolinadi), torida ustidan ochiladi.
export function initCourseNav() {
  const nav = document.getElementById("course-nav");
  if (!nav) return;
  const root = document.documentElement, toggle = document.querySelector("[data-nav-toggle]");
  const key = nav.dataset.navKey || "course-nav";        // baholash bo'limining menyusi alohida eslab qolinadi
  const wide = window.matchMedia("(min-width: 1280px)");

  function set(open, remember) {
    root.classList.toggle("nav-open", open);
    toggle.setAttribute("aria-expanded", open);
    if (remember && wide.matches) localStorage.setItem(key, open ? "open" : "closed");
  }
  // Yuqori panel ustida e'lon bo'lsa, menyu panel ostidan boshlanadi
  const header = document.querySelector("body > header");
  const place = () => root.style.setProperty("--header-bottom", `${Math.max(0, header.getBoundingClientRect().bottom)}px`);
  window.addEventListener("scroll", place, { passive: true });
  window.addEventListener("resize", place);
  window.addEventListener("load", place);
  place();

  function showCurrent() {
    const list = nav.querySelector("[data-nav-list]"), here = nav.querySelector('[aria-current="page"]');
    if (here) list.scrollTop = here.getBoundingClientRect().top - list.getBoundingClientRect().top + list.scrollTop - list.clientHeight / 3;
  }
  toggle.addEventListener("click", () => { set(true, true); showCurrent(); nav.querySelector("[data-nav-close]").focus(); });
  document.querySelectorAll("[data-nav-close]").forEach((b) => b.addEventListener("click", () => { set(false, true); toggle.focus(); }));
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !wide.matches && root.classList.contains("nav-open")) { set(false, false); toggle.focus(); }
  });
  wide.addEventListener("change", () => set(wide.matches && localStorage.getItem(key) !== "closed", false));
  set(root.classList.contains("nav-open"), false);
  showCurrent();
}
