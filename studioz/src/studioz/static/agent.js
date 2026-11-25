// The agent panel (`_agent.html`): the conversation, followed through
// server-sent events (`/agent/evenements`), and the message box.
import { showAgent } from "/static/layout.js";
import { plainTitle } from "/static/titles.js";

const panel = document.getElementById("agent");

if (panel) {
  const log = document.getElementById("agent-log");
  const form = document.getElementById("agent-form");
  const message = document.getElementById("agent-message");
  const send = document.getElementById("agent-send");
  const stop = document.getElementById("agent-stop");
  const status = document.getElementById("agent-status");
  const login = document.getElementById("agent-login");
  const fresh = document.getElementById("agent-new");
  const slot = document.getElementById("agent-question");
  const undo = document.getElementById("agent-undo");
  const usage = document.getElementById("agent-usage");
  const model = document.getElementById("agent-model");
  const context = document.getElementById("agent-context");
  const long = document.getElementById("agent-long");
  // A pause whose limit reset while studioz was closed: the person decides.
  const resume = document.getElementById("agent-resume");
  // The file the message is about (the editor's): another file than the
  // conversation's starts a new one (`Conversation.send`).
  const about = document.getElementById("agent-about");
  // The slide in view on a deck's page (`deck.js`), which the message names.
  const slide = document.getElementById("agent-slide");
  const slideName = slide.querySelector("[data-agent-slide-name]");
  const slideToggle = slide.querySelector("[data-agent-slide-toggle]");
  // Dropped by the person: until their message is sent, or they attach it again.
  let slideDropped = false;
  const attachedSlide = () => (slideDropped ? "" : document.body.dataset.slide ?? "");
  // Said before sending: the message would start a new conversation.
  const afreshLine = document.getElementById("agent-afresh");
  const afreshFile = afreshLine.querySelector("[data-agent-afresh-file]");
  const base = panel.dataset.base;
  let running = false;
  let asking = false;
  let undoable = 0;
  let pausedUntil = "";
  let resumeOffered = false;
  // Logged in, with a sandbox that works: the agent can take a turn.
  let ready = false;
  let aside = false;
  // The state's `afresh` (`app.agent_events`).
  let afresh = { from: false, about: null, stays: [], seen: null };

  const atBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 40;

  function update() {
    panel.dataset.running = String(running);
    status.textContent = !ready ? "" : asking ? "attend votre réponse" : running ? "travaille…"
      : resumeOffered ? "en pause" : pausedUntil ? `en pause jusqu'à ${pausedUntil.replace(/^(le|à) /, "")}` : "prêt";
    // A question asked at the end of a turn waits without it: "Écarter" drops it.
    stop.hidden = !running && !pausedUntil && !asking;
    stop.textContent = running ? "Arrêter" : asking ? "Écarter la question" : "Annuler la reprise";
    resume.hidden = running || !resumeOffered;
    undo.hidden = running || !undoable;
    send.disabled = running || !ready;
    message.disabled = !ready;
    // Only the last one: it takes back the conversation set aside last.
    const buttons = log.querySelectorAll("[data-agent-aside]");
    buttons.forEach((button, i) => {
      button.disabled = running || !aside || i < buttons.length - 1;
    });
  }

  const events = new EventSource(panel.dataset.events);
  events.addEventListener("reset", () => { log.replaceChildren(); });
  events.addEventListener("entry", (event) => {
    const follow = atBottom();
    log.insertAdjacentHTML("beforeend", JSON.parse(event.data).html);
    if (follow) log.scrollTop = log.scrollHeight;
    update();
  });
  events.addEventListener("state", (event) => {
    const state = JSON.parse(event.data);
    const finished = running && !state.running;
    running = state.running;
    asking = state.asking;
    undoable = state.undoable;
    pausedUntil = state.pausedUntil;
    resumeOffered = state.resumeOffered;
    aside = state.aside;
    model.textContent = state.model;
    context.textContent = state.context.text;
    context.title = state.context.title;
    context.classList.toggle("warn", state.context.long);
    long.hidden = !state.context.long;
    afresh = state.afresh;
    showAfresh();
    usage.textContent = state.usage.text;
    usage.title = state.usage.title;
    usage.classList.toggle("warn", state.usage.warn);
    ready = state.loggedIn && !state.sandbox;
    login.hidden = ready;
    status.title = state.loggedIn && state.account ? `Compte Claude : ${state.account}` : "";
    login.textContent = ready ? "" : !state.loggedIn ?
      `${state.account}. Dans un terminal, lancez « uv run studioz login » depuis le dépôt et connectez-vous avec votre compte Claude ; ce panneau le verra tout seul.`
      : state.sandbox;
    update();
    if (finished) {
      // What the agent changed shows in the panels and the before/after view.
      document.body.dispatchEvent(new Event("workspace-changed"));
      document.body.dispatchEvent(new Event("comparison-refresh"));
    }
  });
  // The question the agent waits on: a form above the message box.
  events.addEventListener("question", (event) => {
    slot.innerHTML = JSON.parse(event.data).html;
    const form = slot.querySelector("form");
    if (!form) return;
    form.querySelector("input:not([type=hidden])")?.focus();
    form.addEventListener("submit", async (submitted) => {
      submitted.preventDefault();
      const button = form.querySelector("button[type=submit]");
      button.disabled = true;
      if (!(await post("reponse", new FormData(form)))) button.disabled = false;
    });
    // Typing a free answer picks it.
    for (const text of form.querySelectorAll(".other input[type=text]")) {
      text.addEventListener("input", () => {
        const radio = text.parentElement.querySelector("input[type=radio]");
        if (radio && text.value.trim()) radio.checked = true;
      });
    }
  });
  events.addEventListener("error", () => { status.textContent = "reconnexion…"; });
  events.addEventListener("open", () => { status.textContent = ""; update(); });

  // Its own line: the state's next update rewrites the status.
  const failure = document.getElementById("agent-error");
  async function post(path, body) {
    const response = await fetch(`${base}/${path}`, { method: "POST", body });
    failure.hidden = response.ok;
    if (!response.ok) {
      let error = "La demande n'a pas abouti";
      try { error = (await response.json()).error; } catch {}
      failure.textContent = error;
    }
    return response.ok;
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const text = message.value.trim();
    if (!text || running) return;
    running = true;
    update();
    const body = new FormData();
    body.set("message", text);
    body.set("about", about.value);
    body.set("slide", attachedSlide());
    if (await post("message", body)) {
      message.value = "";
      about.value = "";
      slideDropped = false;
      showSlide();
      showAfresh();
      log.scrollTop = log.scrollHeight;
    } else {
      running = false;
      update();
    }
  });
  message.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  // Emptied, the message is about nothing in particular any more.
  message.addEventListener("input", () => {
    if (!message.value.trim()) about.value = "";
    showAfresh();
  });
  stop.addEventListener("click", () => post("arreter"));
  log.addEventListener("click", (event) => {
    const button = event.target.closest("[data-agent-aside]");
    if (!button) return;
    button.disabled = true;
    post("precedente");
  });

  // The file a new conversation would be about, if the message typed would
  // start one: `Conversation.target` and `afresh_for`'s rule, which decides.
  function upcoming() {
    if (!afresh.from || !message.value.trim()) return null;
    const attached = attachedSlide();
    const shown = attached ? JSON.parse(attached) : null;
    const target = about.value || (shown?.file && shown.file !== afresh.seen ? shown.file : null);
    if (!target || target === afresh.about || afresh.stays.includes(target)) return null;
    return target;
  }
  function showAfresh() {
    const target = upcoming();
    afreshLine.hidden = !target;
    afreshFile.textContent = target ?? "";
  }
  document.body.addEventListener("slide-in-view", showAfresh);
  afreshLine.querySelector("[data-agent-stay]").addEventListener("click", async () => {
    const target = upcoming();
    if (!target) return;
    const body = new FormData();
    body.set("file", target);
    if (await post("rester", body)) {
      // Until the state says so.
      afresh = { ...afresh, stays: [...afresh.stays, target] };
      showAfresh();
      message.focus();
    }
  });

  resume.querySelector("[data-agent-resume]").addEventListener("click", () => post("reprendre"));

  // The long conversation's hint: the same as the header's button.
  long.querySelector("[data-agent-new]").addEventListener("click", () => fresh.click());

  // A second click confirms: the conversation is forgotten.
  let confirming = null;
  fresh.addEventListener("click", async () => {
    if (!confirming) {
      fresh.textContent = "Oublier la conversation ?";
      confirming = setTimeout(() => { fresh.textContent = "Nouvelle conversation"; confirming = null; }, 4000);
      return;
    }
    clearTimeout(confirming);
    confirming = null;
    fresh.textContent = "Nouvelle conversation";
    await post("nouvelle");
  });

  // A second click confirms: the files go back as they were before the turn.
  let undoConfirming = null;
  const undoLabel = "Annuler ce tour";
  undo.addEventListener("click", async () => {
    if (!undoConfirming) {
      undo.textContent = `Remettre ${undoable} fichier${undoable > 1 ? "s" : ""} ?`;
      undoConfirming = setTimeout(() => { undo.textContent = undoLabel; undoConfirming = null; }, 4000);
      return;
    }
    clearTimeout(undoConfirming);
    undoConfirming = null;
    undo.textContent = undoLabel;
    if (await post("annuler")) {
      document.body.dispatchEvent(new Event("workspace-changed"));
      document.body.dispatchEvent(new Event("comparison-refresh"));
    }
  });

  // A dialog's "Demander à l'agent" (`asks.prompt` writes the message).
  document.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-agent-task]");
    if (!button) return;
    const body = new FormData();
    body.set("task", button.dataset.agentTask);
    for (const [key, value] of Object.entries(JSON.parse(button.dataset.agentValues || "{}"))) {
      for (const item of [].concat(value)) body.append(key, item);
    }
    button.disabled = true;
    const response = await fetch(`${base}/demander`, { method: "POST", body });
    if (response.ok) {
      button.closest("dialog")?.close();
      showAgent(true);
      return;
    }
    button.disabled = false;
    let error = "La demande n'est pas partie";
    try { error = (await response.json()).error; } catch {}
    let shown = button.nextElementSibling;
    if (!shown?.classList.contains("agent-ask-error")) {
      shown = document.createElement("span");
      shown.className = "error agent-ask-error";
      button.after(shown);
    }
    shown.textContent = ` ${error}`;
  });

  // A workflow started from its dialog (`_workflow.html`).
  document.body.addEventListener("agent-started", (event) => {
    event.target.closest?.("dialog")?.close();
    showAgent(true);
    log.scrollTop = log.scrollHeight;
  });

  // The editor's "Demander à l'agent": a message started about a passage.
  document.addEventListener("agent-prefill", (event) => {
    showAgent(true);
    message.value = event.detail.text + message.value;
    about.value = event.detail.file || "";
    message.focus();
    message.setSelectionRange(event.detail.text.length, event.detail.text.length);
    showAfresh();
  });

  function showSlide() {
    const shown = document.body.dataset.slide ? JSON.parse(document.body.dataset.slide) : null;
    slide.hidden = !shown;
    if (!shown) return;
    slide.classList.toggle("dropped", slideDropped);
    slideName.textContent = `p. ${shown.page} · ${plainTitle(shown)}`;
    slideName.title = slideDropped ? "Ce message ne dira pas à l'agent quel cadre vous regardez"
      : shown.file
      ? `L'agent saura que vous regardez ce cadre : ${shown.file}, ligne ${shown.line}`
      : "L'agent saura que vous regardez ce cadre (sa source est introuvable)";
    slideToggle.textContent = slideDropped ? "Joindre" : "Retirer";
    slideToggle.title = slideDropped ? "Dire à l'agent quel cadre vous regardez"
      : "Écrire ce message sans dire à l'agent quel cadre vous regardez";
  }
  slideToggle.addEventListener("click", () => {
    slideDropped = !slideDropped;
    showSlide();
    showAfresh();
    message.focus();
  });
  document.body.addEventListener("slide-in-view", showSlide);
  showSlide();

  // A workflow started from the home page opens its workspace with `?agent`.
  if (new URLSearchParams(location.search).has("agent")) showAgent(true);
}
