// The palette, as VS Code's: Ctrl+P (or the title bar's search) finds a deck, a
// scene, a lab's notebook (the sidebar's own lists) or a content file, those
// opened last first; typing ">" first, Ctrl+Maj+P or F1 finds a command
// instead. A file opens in the page's editor, or else in the workspace page's.
// The commands are the page's hidden buttons (`_commands.html`): running one
// clicks it, so the page's own handlers do the work.
import { showAgent } from "/static/layout.js";

const palette = document.getElementById("palette");
const input = document.getElementById("palette-input");
const list = document.getElementById("palette-list");
const COMMANDS = ">";
const SHOWN = 60;

// Lower case, without accents: "é" is found by typing "e".
const plain = (text) => text.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();

// How well `text` matches a word: a substring of its last part best (the
// earlier the better), then of the rest, then the word's letters in order;
// null for no match.
const PATH = 200;
const SCATTERED = 1000;
function wordScore(text, word) {
  const name = text.lastIndexOf("/") + 1;
  const named = text.indexOf(word, name);
  if (named >= 0) return Math.min(named - name, PATH - 1);
  const at = text.indexOf(word);
  if (at >= 0) return PATH + Math.min(at, PATH - 1);
  let from = 0;
  let gaps = 0;
  for (const letter of word) {
    const found = text.indexOf(letter, from);
    if (found < 0) return null;
    gaps += found - from;
    from = found + 1;
  }
  return SCATTERED + gaps;
}

// The query's words, each matched, in any order.
function score(text, words) {
  let total = 0;
  for (const word of words) {
    const found = wordScore(text, word);
    if (found === null) return null;
    total += found;
  }
  return total;
}

const workspace = document.getElementById("palette").dataset.workspace;
const base = `/espaces/${encodeURIComponent(workspace)}`;

// What the person opened in this workspace, the last first, by its item's
// `key`; kept per browser.
const RECENT = `studioz-recent-${workspace}`;
const KEPT = 50;
function recent() {
  try { return JSON.parse(localStorage.getItem(RECENT)) ?? []; } catch { return []; }
}
function remember(key) {
  try {
    const keys = [key, ...recent().filter((other) => other !== key)];
    localStorage.setItem(RECENT, JSON.stringify(keys.slice(0, KEPT)));
  } catch {}
}
// What the page shows: its path in the workspace, and the file in its editor.
// Picking them again would do nothing: the recent ones go before them.
const shown = { page: pageKey(location.href), file: null };
function pageKey(href) {
  return decodeURIComponent(new URL(href).pathname).split("/").slice(3).join("/");
}
if (shown.page) remember(shown.page);
document.addEventListener("file-opened", (event) => {
  shown.file = `fichiers/${event.detail}`;
  remember(shown.file);
});

function page(link, label, detail) {
  return { key: pageKey(link.href), label, detail, run: () => { location.href = link.href; } };
}

function pages() {
  const root = document.querySelector(".tree-root")?.textContent ?? "";
  const links = (selector) => [...document.querySelectorAll(selector)];
  return [
    ...links(".decks li.deck-item a").map((link) => {
      const path = link.closest("li").dataset.path;
      return page(link, path.startsWith(root) ? path.slice(root.length) : path, "formation");
    }),
    ...links("#videos li.video-item a").map((link) => page(link, link.dataset.video, "vidéo")),
    ...links("#labs li.lab-item a").map((link) => page(link, link.dataset.lab, "TP")),
  ];
}

// The content and deck files, asked for as the page loads (about a second on a
// loaded machine), and again each time the palette opens.
let files = [];
async function loadFiles() {
  let found;
  try {
    const response = await fetch(`${base}/fichiers`);
    if (!response.ok) return;
    found = await response.json();
  } catch { return; }
  const content = `${found.content}/`;
  const root = document.querySelector(".tree-root")?.textContent || content;
  files = found.files.map((file) => ({
    key: `fichiers/${file}`,
    label: [content, root].reduce((path, start) => (path.startsWith(start) ? path.slice(start.length) : path), file),
    detail: file.startsWith(content) ? "contenu" : "fichier de formation",
    run: () => openFile(file),
  }));
  if (palette.open && !input.value.startsWith(COMMANDS)) update(true);
}

// The page's editor, if it has one, takes it (`editor.js`).
function openFile(file) {
  if (document.dispatchEvent(new CustomEvent("open-file", { detail: file, cancelable: true }))) {
    location.href = `${base}?fichier=${encodeURIComponent(file)}`;
  }
}

function commands() {
  return [...document.querySelectorAll("#commands > button")].map((button) => ({
    label: button.textContent.trim(),
    detail: button.dataset.keys ?? "",
    run: () => {
      if (button.dataset.click) {
        document.querySelector(button.dataset.click)?.click();
      } else if (button.dataset.focus) {
        showAgent(true);
        document.querySelector(button.dataset.focus)?.focus();
      } else {
        button.click();
      }
    },
  }));
}

let items = [];
let selected = 0;

// What matches, best first; the items opened last go first, when the query is
// in them as it is, but what the page shows already.
function matching(query) {
  const words = query.split(/\s+/).filter(Boolean);
  const ranks = new Map(
    recent()
      .filter((key) => key !== shown.page && key !== shown.file)
      .map((key, index) => [key, index]),
  );
  return [...pages(), ...files]
    .map((item) => ({ ...item, score: score(plain(item.label), words) }))
    .filter((item) => item.score !== null)
    .map((item) => ({
      ...item,
      rank: (item.score < SCATTERED ? ranks.get(item.key) : undefined) ?? Infinity,
    }))
    // As good: the shortest, so that a file comes before its translation; with
    // no query, the lists as they are.
    .sort((a, b) => (a.rank === b.rank
      ? a.score - b.score || (words.length ? a.label.length - b.label.length : 0)
      : a.rank - b.rank));
}

function matchingCommands(query) {
  return commands()
    .map((item) => ({ ...item, score: score(plain(item.label), query.split(/\s+/).filter(Boolean)) }))
    .filter((item) => item.score !== null)
    .sort((a, b) => a.score - b.score);
}

// `keep`: the person may have moved to another item already.
function update(keep = false) {
  const text = input.value;
  const commanding = text.startsWith(COMMANDS);
  const query = plain((commanding ? text.slice(1) : text).trim());
  const chosen = keep && selected > 0 ? items[selected]?.key : null;
  items = (commanding ? matchingCommands(query) : matching(query)).slice(0, SHOWN);
  list.replaceChildren(
    ...items.map((item, index) => {
      const row = document.createElement("li");
      row.role = "option";
      row.dataset.index = String(index);
      const label = document.createElement("span");
      label.className = "palette-label";
      label.textContent = item.label;
      const detail = document.createElement("span");
      detail.className = "palette-detail";
      detail.textContent = item.rank < Infinity ? `${item.detail} · récent` : item.detail;
      row.append(label, detail);
      return row;
    }),
  );
  if (!items.length) {
    const empty = document.createElement("li");
    empty.className = "empty";
    empty.textContent = commanding ? "Aucune commande." : "Rien de ce nom. (« > » pour les commandes)";
    list.append(empty);
  }
  select(chosen ? Math.max(0, items.findIndex((item) => item.key === chosen)) : 0);
}

function select(index) {
  if (!items.length) return;
  selected = (index + items.length) % items.length;
  for (const row of list.querySelectorAll("[role=option]")) {
    const current = Number(row.dataset.index) === selected;
    row.setAttribute("aria-selected", String(current));
    if (current) row.scrollIntoView({ block: "nearest" });
  }
}

function run(index) {
  const item = items[index];
  if (!item) return;
  palette.close();
  item.run();
}

export function openPalette(prefix = "") {
  input.value = prefix;
  if (!palette.open) palette.showModal();
  update();
  input.focus();
  loadFiles();
}

input.addEventListener("input", () => update());
input.addEventListener("keydown", (event) => {
  if (event.key === "ArrowDown") select(selected + 1);
  else if (event.key === "ArrowUp") select(selected - 1);
  else if (event.key === "Enter") run(selected);
  else return;
  event.preventDefault();
});
list.addEventListener("click", (event) => {
  const row = event.target.closest("[role=option]");
  if (row) run(Number(row.dataset.index));
});
// A click outside the box (on the backdrop) closes it.
palette.addEventListener("click", (event) => {
  if (event.target === palette) palette.close();
});

document.addEventListener("keydown", (event) => {
  const ctrl = event.ctrlKey || event.metaKey;
  if (event.key === "F1" || (ctrl && event.shiftKey && event.key.toLowerCase() === "p")) {
    event.preventDefault();
    openPalette(COMMANDS);
  } else if (ctrl && !event.shiftKey && !event.altKey && event.key.toLowerCase() === "p") {
    event.preventDefault();
    openPalette();
  }
});
document.addEventListener("click", (event) => {
  if (event.target.closest("[data-palette]")) openPalette();
});
loadFiles();
