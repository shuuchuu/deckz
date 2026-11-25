// A frame's title as its source has it (Pandoc's Markdown: `*Skills*\ : …`), as
// text: emphasis and code without their marks, math as written. A frame with no
// title (a full-page picture) goes by its file's name.
export function plainTitle({ title, file }) {
  const text = title
    .split(/(\$[^$]+\$)/)
    .map((part, index) => (index % 2 ? part : part
      .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
      .replace(/---/g, "—")
      .replace(/--/g, "–")
      .replace(/\\ /g, " ")
      .replace(/(?<!\\)[*`]/g, "")
      .replace(/\\([^\w\s])/g, "$1")))
    .join("")
    .trim();
  return text || file?.split("/").pop() || "(sans titre)";
}
