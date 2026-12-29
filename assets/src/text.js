// Admin «Yozuvlar» bo'limida o'zgartira oladigan qisqa xabarlar: base.html dagi #js-texts dan olinadi.
const texts = JSON.parse(document.getElementById("js-texts")?.textContent || "{}");

export const siteText = (key) => texts[`js.${key}`] || "";

// Kodda o'zbekcha turgan matn (muharrir tugmalari) sayt tilida: ro'yxati design/phrases_ru.py dagi EDITOR_PHRASES.
export const tr = (text, values = {}) => (texts[text] || text).replace(/\{(\w+)\}/g, (m, name) => values[name] ?? m);
