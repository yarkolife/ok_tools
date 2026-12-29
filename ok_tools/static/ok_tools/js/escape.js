/* Shared by all pages that build HTML or CSV text in JavaScript. */
(function () {
    const ENTITIES = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };

    // For text and quoted attributes. Not enough inside onclick="f('...')":
    // put the value into a data- attribute there and read this.dataset.
    window.escapeHtml = function (value) {
        return String(value ?? '').replace(/[&<>"']/g, (char) => ENTITIES[char]);
    };

    // One quoted CSV cell. A leading apostrophe keeps Excel and LibreOffice
    // from running a title like "=HYPERLINK(...)" as a formula.
    window.csvCell = function (value) {
        let text = String(value ?? '');
        const isNumber = /^[+-]?\d+(?:[.,]\d+)*\s?%?$/.test(text);
        if (/^\s*[=+\-@]|^[\t\r\n]/.test(text) && !isNumber && text !== '-') {
            text = `'${text}`;
        }
        return `"${text.replace(/"/g, '""')}"`;
    };
})();
