/* CyberLab Notice Board front end – talks to the JSON API in app.py. */
(() => {
  "use strict";

  const PAPERS = ["--paper-yellow", "--paper-pink", "--paper-blue",
                  "--paper-green", "--paper-white", "--paper-orange"];
  const PINS = ["pin-red", "pin-blue", "pin-green", "pin-yellow", "pin-purple"];
  const REFRESH_MS = 15000;

  const board = document.getElementById("board");
  const empty = document.getElementById("empty");
  const newDialog = document.getElementById("new-note-dialog");
  const newForm = document.getElementById("new-note-form");
  const threadDialog = document.getElementById("thread-dialog");
  const threadPost = document.getElementById("thread-post");
  const threadReplies = document.getElementById("thread-replies");
  const repliesHeading = document.getElementById("replies-heading");
  const replyForm = document.getElementById("reply-form");

  let currentThreadId = null;
  let knownIds = new Set();

  // ── helpers ───────────────────────────────────────────────────
  // Deterministic "random" per post so notes keep their look between refreshes.
  const hash = (n) => { let x = (n * 2654435761) >>> 0; x ^= x >>> 13; return x; };
  const paperFor = (id) => `var(${PAPERS[hash(id) % PAPERS.length]})`;
  const tiltFor = (id) => `${((hash(id + 7) % 70) / 10 - 3.5).toFixed(1)}deg`;
  const pinFor = (id) => PINS[hash(id + 3) % PINS.length];

  const el = (tag, props = {}, ...children) => {
    const node = document.createElement(tag);
    Object.assign(node, props);
    for (const c of children) node.append(c);
    return node;
  };

  const fmtDate = (iso) => {
    const d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleString(undefined, {
      day: "numeric", month: "short", hour: "2-digit", minute: "2-digit",
    });
  };

  const rememberName = (name) => { try { localStorage.setItem("forum-username", name); } catch {} };
  const recallName = () => { try { return localStorage.getItem("forum-username") || ""; } catch { return ""; } };

  async function api(path, options = {}) {
    const res = await fetch(path, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || `Request failed (${res.status})`);
    return body;
  }

  const formData = (form) => ({
    username: form.username.value.trim(),
    content: form.content.value.trim(),
  });

  // ── board ─────────────────────────────────────────────────────
  function renderNote(post, fresh) {
    const note = el("button", {
      type: "button",
      className: "note" + (hash(post.id + 11) % 4 === 0 ? " lined" : "") + (fresh ? " fresh" : ""),
      title: "Open thread",
    });
    note.style.setProperty("--paper", paperFor(post.id));
    note.style.setProperty("--tilt", tiltFor(post.id));
    note.dataset.id = post.id;

    const replies = post.reply_count === 1 ? "1 reply" : `${post.reply_count} replies`;
    note.append(
      el("span", { className: `pin ${pinFor(post.id)}`, ariaHidden: "true" }),
      el("p", { className: "note-content", textContent: post.content }),
      el("div", { className: "note-meta" },
        el("span", { className: "who", textContent: post.username }),
        el("span", { className: "reply-badge", textContent: replies })),
    );
    note.addEventListener("click", () => openThread(post.id));
    return note;
  }

  async function loadBoard() {
    try {
      const { posts } = await api("/api/posts");
      const firstLoad = knownIds.size === 0;
      board.querySelectorAll(".note").forEach((n) => n.remove());
      for (const p of posts) board.append(renderNote(p, !firstLoad && !knownIds.has(p.id)));
      knownIds = new Set(posts.map((p) => p.id));
      empty.hidden = posts.length > 0;
    } catch (err) {
      console.error("Failed to load board:", err);
    }
  }

  // ── thread view ───────────────────────────────────────────────
  function byline(post) {
    return el("div", { className: "byline" },
      el("strong", { textContent: post.username }), ` · ${fmtDate(post.created_at)}`);
  }

  async function openThread(id) {
    let thread;
    try {
      thread = await api(`/api/posts/${id}`);
    } catch (err) {
      console.error(err);
      loadBoard();  // thread may be gone; refresh the board
      return;
    }
    currentThreadId = thread.id;
    threadPost.style.setProperty("--paper", paperFor(thread.id));
    threadPost.replaceChildren(
      el("p", { className: "body", textContent: thread.content }), byline(thread));

    repliesHeading.textContent = `Replies (${thread.replies.length})`;
    threadReplies.replaceChildren(...(thread.replies.length
      ? thread.replies.map((r) => el("li", {},
          el("p", { className: "body", textContent: r.content }), byline(r)))
      : [el("li", { className: "none", textContent: "No replies yet." })]));

    replyForm.reset();
    replyForm.username.value = recallName();
    replyForm.querySelector(".form-error").textContent = "";
    if (!threadDialog.open) threadDialog.showModal();
    (replyForm.username.value ? replyForm.content : replyForm.username).focus();
  }

  // ── forms ─────────────────────────────────────────────────────
  async function submit(form, path, onDone) {
    const errorEl = form.querySelector(".form-error");
    const button = form.querySelector('[type="submit"]');
    const data = formData(form);
    if (!data.username || !data.content) {
      errorEl.textContent = "Please enter your name and a message.";
      return;
    }
    button.disabled = true;
    errorEl.textContent = "";
    try {
      const result = await api(path, { method: "POST", body: JSON.stringify(data) });
      rememberName(data.username);
      await onDone(result);
    } catch (err) {
      errorEl.textContent = err.message;
    } finally {
      button.disabled = false;
    }
  }

  document.getElementById("new-note-btn").addEventListener("click", () => {
    newForm.reset();
    newForm.username.value = recallName();
    newForm.querySelector(".form-error").textContent = "";
    newDialog.showModal();
    (newForm.username.value ? newForm.content : newForm.username).focus();
  });

  newForm.addEventListener("submit", (e) => {
    e.preventDefault();
    submit(newForm, "/api/posts", async () => {
      newDialog.close();
      await loadBoard();
    });
  });

  replyForm.addEventListener("submit", (e) => {
    e.preventDefault();
    submit(replyForm, `/api/posts/${currentThreadId}/replies`, async () => {
      await openThread(currentThreadId);
      loadBoard();
    });
  });

  // Close buttons and click-outside-to-close for both dialogs.
  for (const dialog of [newDialog, threadDialog]) {
    dialog.querySelectorAll("[data-close]").forEach((b) =>
      b.addEventListener("click", () => dialog.close()));
    dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });
  }

  loadBoard();
  setInterval(() => { if (!document.hidden) loadBoard(); }, REFRESH_MS);
})();
