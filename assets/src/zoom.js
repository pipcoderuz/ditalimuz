// Rasm yangi oynada emas, sahifaning ustida kattalashadi. Yopish: Esc yoki bosish.
// Baholash bo'limida rasmni peek.js ochadi.
export function initZoom() {
  let box = null;
  // Matndagi shu saytning o'z havolasi yangi oyna ochmaydi: «Orqaga» bilan qaytiladi
  document.querySelectorAll('.rich a[target="_blank"]').forEach((a) => { if (a.origin === location.origin && !a.pathname.startsWith("/media/")) a.removeAttribute("target"); });
  document.addEventListener("click", (e) => {
    const a = e.target.closest(".bubble-image, a[data-image]");
    if (!a || e.defaultPrevented || a.closest("[data-desk]") || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    if (!box) {
      box = document.createElement("dialog");
      box.className = "zoom";
      box.addEventListener("click", () => box.close());
      document.body.append(box);
    }
    const img = document.createElement("img");
    img.src = a.href;
    img.alt = a.querySelector("img")?.alt || a.textContent.trim();
    box.replaceChildren(img);
    box.showModal();
  });
}
