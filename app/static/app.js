/* Kleine Helfer: Upload (Mehrfachauswahl, Drag & Drop), Sheet, Toasts, Zuordnen. */
(() => {
  const $ = (s, el = document) => el.querySelector(s);
  const $$ = (s, el = document) => [...el.querySelectorAll(s)];
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const euro = (v) => v == null ? "" : v.toLocaleString("de-DE", { style: "currency", currency: "EUR" });
  const datum = (iso) => iso ? iso.split("-").reverse().join(".") : "ohne Datum";

  // ---------------------------------------------------------------- Sheet
  let lockedY = null;
  const lock = () => { if (lockedY !== null) return; lockedY = scrollY; Object.assign(document.body.style, { position: "fixed", top: -lockedY + "px", left: 0, right: 0 }); };
  const unlock = () => { if (lockedY === null) return; Object.assign(document.body.style, { position: "", top: "", left: "", right: "" }); scrollTo(0, lockedY); lockedY = null; };
  const openSheet = (el) => { el.classList.add("open"); el.setAttribute("aria-hidden", "false"); lock(); };
  const closeSheet = (el) => { el.classList.remove("open"); el.setAttribute("aria-hidden", "true"); unlock(); };
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-sheet-close]")) {
      const sheet = e.target.closest(".sheet");
      closeSheet(sheet);
      if (sheet.id === "upload-sheet" && uploaded > 0) location.reload();
    }
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") $$(".sheet.open").forEach(closeSheet); });

  // ---------------------------------------------------------------- Upload
  const input = $("#upload-input");
  const sheet = $("#upload-sheet");
  const list = $("#upload-list");
  const next = $("#upload-next");
  let queue = Promise.resolve();
  let uploaded = 0;

  const row = (name) => {
    const li = document.createElement("li");
    li.innerHTML = `<span class="up-ico"><i class="spinner"></i></span>
      <span class="up-main"><span class="up-title">${esc(name)}</span><span class="up-sub">wird gelesen …</span></span>
      <span class="up-amount"></span>`;
    list.prepend(li);
    return li;
  };
  const show = (li, kind, title, sub, amount) => {
    const icon = { ok: "i-check", warn: "i-warn", err: "i-x" }[kind];
    $(".up-ico", li).className = "up-ico " + kind;
    $(".up-ico", li).innerHTML = `<svg><use href="#${icon}"/></svg>`;
    if (title) $(".up-title", li).textContent = title;
    $(".up-sub", li).textContent = sub;
    $(".up-amount", li).textContent = amount || "";
  };
  const send = async (file, li) => {
    const body = new FormData();
    body.append("file", file, file.name);
    try {
      const res = await fetch("/upload", { method: "POST", body, credentials: "same-origin" });
      if (res.status === 401) { location.href = "/login"; return; }
      const d = await res.json().catch(() => ({}));
      if (!res.ok || !d.ok) return show(li, "err", null, d.error || `Fehler ${res.status}`);
      const title = d.merchant || file.name;
      const when = datum(d.date);
      if (d.duplicate) return show(li, "warn", title, `${when} · schon vorhanden`, euro(d.total));
      uploaded++;
      if (d.status === "fertig") show(li, "ok", title, when, euro(d.total));
      else if (d.status === "pruefen") show(li, "warn", title, `${when} · ${d.message || "bitte prüfen"}`, euro(d.total));
      else show(li, "err", title, d.message || "konnte nicht gelesen werden");
    } catch (_) {
      show(li, "err", null, "Netzwerkfehler");
    }
  };
  const handle = (files) => {
    files = [...files].filter((f) => f.type === "application/pdf" || /\.pdf$/i.test(f.name));
    if (!files.length) return;
    openSheet(sheet);
    for (const f of files) { const li = row(f.name); queue = queue.then(() => send(f, li)); }
    queue.then(() => { next.textContent = uploaded ? "Fertig" : "Schließen"; });
  };
  document.addEventListener("click", (e) => {
    if (e.target.closest("[data-upload], [data-upload-more]")) { e.preventDefault(); input?.click(); }
  });
  input?.addEventListener("change", () => { handle(input.files); input.value = ""; });
  next?.addEventListener("click", (e) => {
    e.preventDefault();
    closeSheet(sheet);
    if (uploaded) location.reload();
  });

  // Drag & Drop am Rechner: Dateien irgendwo auf die Seite ziehen
  let depth = 0;
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  addEventListener("dragenter", (e) => { if (hasFiles(e)) { depth++; document.body.classList.add("dragging"); } });
  addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; document.body.classList.remove("dragging"); } });
  addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  addEventListener("drop", (e) => {
    if (!hasFiles(e)) return;
    e.preventDefault(); depth = 0; document.body.classList.remove("dragging");
    handle(e.dataTransfer.files);
  });

  // ---------------------------------------------------------------- Zuordnen
  // "Andere …": Auswahl sendet die Karte ab (eigener Name, damit die Chip-Knöpfe nicht doppelt "code" schicken)
  document.addEventListener("change", (e) => {
    const sel = e.target.closest("select[data-other]");
    if (!sel || !sel.value) return;
    sel.name = "code";
    htmx.trigger(sel.form, "submit");
  });
  // Enter im Namensfeld: Namen mit der aktuellen Kategorie speichern statt den ersten Chip zu wählen
  document.addEventListener("keydown", (e) => {
    const inp = e.target.closest(".acard-name");
    if (!inp || e.key !== "Enter") return;
    e.preventDefault();
    const current = $(".choice.is-current", inp.form);
    if (current) current.click(); else inp.blur();
  });
  // Zurück-Knopf: echte Browser-Historie, wenn wir aus der App kommen (Filter und Scrollposition bleiben)
  document.addEventListener("click", (e) => {
    const b = e.target.closest("[data-back]");
    if (!b) return;
    try {
      const ref = new URL(document.referrer);
      if (ref.origin === location.origin && ref.pathname !== location.pathname && history.length > 1) { e.preventDefault(); history.back(); }
    } catch (_) {}
  });

  // ---------------------------------------------------------------- Kopieren (auch ohne HTTPS, wo navigator.clipboard fehlt)
  document.addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-copy]");
    if (!btn) return;
    const input = $(btn.dataset.copy);
    let ok = false;
    try { await navigator.clipboard.writeText(input.value); ok = true; } catch (_) {}
    if (!ok) {
      input.focus(); input.setSelectionRange(0, input.value.length);
      try { ok = document.execCommand("copy"); } catch (_) {}
    }
    const old = btn.innerHTML;
    btn.classList.add("copied");
    btn.innerHTML = ok ? '<svg><use href="#i-check"/></svg>Kopiert' : "Markiert – jetzt kopieren";
    setTimeout(() => { btn.classList.remove("copied"); btn.innerHTML = old; }, 2200);
  });

  // ---------------------------------------------------------------- Toasts
  const arm = (t) => { if (t.dataset.armed) return; t.dataset.armed = 1; setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 320); }, 3800); };
  $$(".toast").forEach(arm);
  new MutationObserver(() => $$(".toast").forEach(arm)).observe($("#toasts") || document.body, { childList: true });
  document.addEventListener("htmx:responseError", () => {
    $("#toasts")?.insertAdjacentHTML("beforeend", '<div class="toast toast-error">Speichern fehlgeschlagen</div>');
  });
})();
