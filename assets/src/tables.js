// .tbl-stack jadvali telefonda kartalar bo'lib ko'rinadi: har katakka ustun nomi yoziladi.
// display o'zgarganda ekran o'quvchi dastur jadvalni tanimay qolmasligi uchun rollar ham beriladi.
export function initTables(scope = document) {
  scope.querySelectorAll(".tbl-stack").forEach((table) => {
    const names = [...table.querySelectorAll("thead th")].map((th) => th.textContent.trim());
    table.setAttribute("role", "table");
    table.querySelectorAll("thead, tbody").forEach((g) => g.setAttribute("role", "rowgroup"));
    table.querySelectorAll("tr").forEach((tr) => tr.setAttribute("role", "row"));
    table.querySelectorAll("th").forEach((th) => th.setAttribute("role", "columnheader"));
    table.querySelectorAll("tbody tr").forEach((tr) => [...tr.cells].forEach((td, i) => {
      td.setAttribute("role", "cell");
      td.dataset.label = names[i] || "";
    }));
  });
  // tor ekranda tanlangan bo'lim ko'rinib tursin
  scope.querySelectorAll('.tabs [aria-current="page"]').forEach((t) => { t.parentElement.scrollLeft = t.offsetLeft - t.parentElement.offsetLeft - 16; });
}
