// «Orqaga» tugmasi: foydalanuvchi shu oynada yurgan sahifalarni eslab qoladi va kelgan joyiga (filtri va surilgan joyi bilan) qaytaradi.
// Yo'lning o'zi serverda tuziladi (design/trail.py). Ro'yxat sessionStorage'da: har oynaning o'z yo'li bor, yopilsa o'chadi.
// Kelgan joyi noma'lum bo'lsa (havola, xabar yoki yangi oyna orqali kirilgan), tugma yo'ldagi oldingi bo'g'inga olib boradi.
const KEY = "trail", RETURN = "trail-return", LIMIT = 30;

function read(name, empty) {
  try { return JSON.parse(sessionStorage.getItem(name)) ?? empty; } catch (e) { return empty; }
}
function write(name, value) {
  try { sessionStorage.setItem(name, JSON.stringify(value)); } catch (e) { /* xotira yopiq: tugma yo'l bo'yicha ishlayveradi */ }
}
// Topshiriq va chat havolasi sahifaning o'sha joyini ochadi; boshqa # belgilar o'rnini surilgan joy bosadi
const here = () => location.pathname + location.search + (/^#(topshiriq-|savol-chati)/.test(location.hash) ? location.hash : "");
const pathOf = (url) => url.split(/[?#]/)[0];

/** Yangi sahifaga kirilgandagi ro'yxat. Avval bo'lingan sahifaga qaytilsa, undan keyingilari tushib qoladi — aylanib qolmaydi. */
export function visit(list, page) {
  const left = list.filter((p, n) => !(p.form && n === list.length - 1 && pathOf(p.url) !== pathOf(page.url)));
  const at = left.findIndex((p) => pathOf(p.url) === pathOf(page.url));
  const before = (at < 0 ? left : left.slice(0, at)).slice(-LIMIT);
  return { list: [...before, page], known: at < 0 ? null : left[at] };
}

export function initTrail() {
  if (!document.body.dataset.auth) { sessionStorage.removeItem(KEY); return; }      // chiqib ketgan odamning yo'li keyingisiga qolmasin
  const bar = document.querySelector("[data-trail]");
  const name = () => bar?.querySelector("[aria-current]")?.textContent.trim() || document.title.split(" — ")[0];

  function draw(list) {
    const from = list[list.length - 2];
    document.querySelectorAll("[data-back]").forEach((a) => {
      if (!a.dataset.parent) a.dataset.parent = a.getAttribute("href");
      a.setAttribute("href", from ? from.url : a.dataset.parent);
      if (a.closest("[data-trail]")) a.title = from ? from.title : a.dataset.parentTitle || "";
    });
    const steps = bar?.querySelector("[data-trail-steps]");
    if (steps) steps.scrollLeft = steps.scrollWidth;          // telefonda yo'lning oxiri ko'rinsin
  }

  function enter() {
    const { list, known } = visit(read(KEY, []), { url: here(), title: name(), form: bar?.hasAttribute("data-form") || false });
    write(KEY, list);
    draw(list);
    return known;
  }

  function goTo(y) {
    if (!y) return;
    // Rasm va muharrirlar joylashguncha sahifa qisqa bo'lishi mumkin: yuklangach yana bir marta suriladi, foydalanuvchi o'zi surgan bo'lsa — yo'q
    let mine = true;
    ["wheel", "touchstart", "keydown", "mousedown"].forEach((t) => window.addEventListener(t, () => { mine = false; }, { once: true, passive: true }));
    const move = () => { if (mine) window.scrollTo({ top: y, behavior: "instant" }); };
    move();
    if (document.readyState !== "complete") window.addEventListener("load", move, { once: true });
  }

  const back = read(RETURN, null), known = enter();
  write(RETURN, null);
  const wrong = document.querySelector('main [aria-invalid="true"]');
  if (wrong) wrong.scrollIntoView({ block: "center" });
  else if (back && known && !location.hash && !bar?.hasAttribute("data-form") && Date.now() - back.at < 60000) goTo(back.path === location.pathname ? back.y : known.y);

  // Sahifa pastroqdan ochilsa ham «Saqlandi» yozuvi ko'rinib tursin
  if (back || location.hash) document.querySelector("[data-flash]")?.parentElement.classList.add("flash-follow");
  // Tor ekranda ochiq bo'lim qator ichida ko'rinsin
  const tab = document.querySelector('[data-tabs] [aria-current="page"]');
  if (tab) tab.parentElement.scrollLeft = tab.offsetLeft - tab.parentElement.offsetLeft - (tab.parentElement.clientWidth - tab.offsetWidth) / 2;

  // Ketayotganda joyi yoziladi. Ro'yxat sahifalari (baholash, aloqa) manzilini o'zi almashtiradi, shuning uchun manzil ham shu payt olinadi
  window.addEventListener("pagehide", () => {
    const list = read(KEY, []), last = list[list.length - 1];
    if (!last) return;
    Object.assign(last, { url: here(), title: name(), y: Math.round(window.scrollY) });
    write(KEY, list);
  });
  // Brauzerning o'z «orqaga» tugmasi sahifani xotiradan tiklaganda skript qayta ishlamaydi
  window.addEventListener("pageshow", (e) => { if (e.persisted) { write(RETURN, null); enter(); } });

  const remember = () => write(RETURN, { path: location.pathname, y: Math.round(window.scrollY), at: Date.now() });
  window.addEventListener("submit", (e) => { if (!e.defaultPrevented && e.target.method === "post") remember(); });
  document.addEventListener("click", (e) => { if (e.target.closest("[data-back]")) remember(); });
}
