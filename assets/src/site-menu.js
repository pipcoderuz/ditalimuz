// Tepadagi ☰ menyu: telefon va planshetda (qachon ko'rinishini base.html dagi html.nav-wide belgilaydi).
export function initSiteMenu() {
  const toggle = document.querySelector("[data-menu-toggle]"), header = document.querySelector("body > header");
  if (!toggle || !header) return;
  const set = (open) => { header.classList.toggle("menu-open", open); toggle.setAttribute("aria-expanded", open); };
  toggle.addEventListener("click", () => set(!header.classList.contains("menu-open")));
  document.addEventListener("click", (e) => { if (!e.target.closest("#main-menu, [data-menu-toggle]")) set(false); });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && header.classList.contains("menu-open")) { set(false); toggle.focus(); }
  });
}
