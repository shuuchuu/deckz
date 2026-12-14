// MathJax's configuration, read when its script loads after this one: the
// math markdown-it left as `\(…\)`, `\[…\]` or `\begin{…}` (`studioz.
// notebooks`), only in what has `mathjax_process` (Markdown cells), never
// in code or outputs (`notebook.html` sets the classes; the names are MathJax's
// defaults, spelled out so neither side drifts). No menu, nothing loaded
// besides its own file: the page may run studioz's scripts only.
window.MathJax = {
  tex: {
    inlineMath: [["\\(", "\\)"]],
    displayMath: [["\\[", "\\]"]],
    processEscapes: false,
    processEnvironments: true,
  },
  options: {
    processHtmlClass: "mathjax_process",
    ignoreHtmlClass: "mathjax_ignore",
    enableMenu: false,
  },
  svg: { fontCache: "global" },
};
