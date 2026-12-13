'use strict';
// Update a table body in place, so a refresh keeps the reader's text selection.
function syncRows(body, rows) {
  rows.forEach((row, index) => {
    const shown = body.rows[index];
    if (!shown) return body.append(row);
    if (shown.cells.length !== row.cells.length) return shown.replaceWith(row);
    if (shown.className !== row.className) shown.className = row.className;
    [...row.cells].forEach((cell, column) => {
      const current = shown.cells[column];
      if (current.innerHTML !== cell.innerHTML) current.replaceChildren(...cell.childNodes);
    });
  });
  while (body.rows.length > rows.length) body.rows[body.rows.length - 1].remove();
}
if (typeof module !== 'undefined') module.exports = {syncRows};
