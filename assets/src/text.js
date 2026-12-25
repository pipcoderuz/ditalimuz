// Admin «Yozuvlar» bo'limida o'zgartira oladigan qisqa xabarlar: base.html dagi #js-texts dan olinadi.
const texts = JSON.parse(document.getElementById("js-texts")?.textContent || "{}");

export const siteText = (key) => texts[`js.${key}`] || "";
