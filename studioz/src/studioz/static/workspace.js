// A workspace's page: its editor, on the file the URL names (`?fichier=`), which
// Ctrl+P opens here from a page without an editor (a notebook's).
import { SourceEditor } from "/static/editor.js";

const page = document.getElementById("workspace-page");
const notice = document.getElementById("notice");
let noticeTimer = null;

const editor = new SourceEditor(document.getElementById("editor-pane"), page.dataset.files, (text) => {
  notice.textContent = text;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => (notice.textContent = ""), 6000);
});
if (page.dataset.file) editor.open(page.dataset.file, 1);
