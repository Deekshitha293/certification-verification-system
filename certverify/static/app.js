"use strict";
(function () {
  // ---- mark the current section in the main navigation
  const navLinks = Array.from(document.querySelectorAll(".mainnav > a"));
  const here = navLinks.filter((a) => { const p = new URL(a.href).pathname; return p === "/" ? location.pathname === "/" : location.pathname.startsWith(p); })
    .sort((a, b) => new URL(b.href).pathname.length - new URL(a.href).pathname.length)[0];
  if (here) here.setAttribute("aria-current", "page");

  // ---- tabs on the start page
  const tabs = document.querySelectorAll(".tab");
  function showTab(name) {
    tabs.forEach((t) => t.setAttribute("aria-selected", String(t.dataset.tab === name)));
    document.querySelectorAll(".tabpanel").forEach((p) => { p.hidden = p.id !== "tab-" + name; });
  }
  tabs.forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));
  const wanted = new URLSearchParams(location.search).get("tab");
  if (tabs.length && wanted) showTab(wanted);

  // ---- drop zones: show chosen file names, highlight on drag
  document.querySelectorAll("[data-drop]").forEach((zone) => {
    const input = zone.querySelector("input[type=file]");
    const out = zone.querySelector(".drop-files");
    const update = () => {
      const names = Array.from(input.files).map((f) => f.name);
      out.textContent = names.length > 3 ? names.length + " files selected" : names.join(", ");
    };
    input.addEventListener("change", update);
    ["dragenter", "dragover"].forEach((e) => zone.addEventListener(e, () => zone.classList.add("over")));
    ["dragleave", "drop"].forEach((e) => zone.addEventListener(e, () => zone.classList.remove("over")));
  });

  // ---- confirmations and double-submit protection
  document.querySelectorAll("form").forEach((form) => {
    form.addEventListener("submit", (e) => {
      if (form.dataset.confirm && !window.confirm(form.dataset.confirm)) { e.preventDefault(); return; }
      if (!form.querySelector("input[type=file]")) return;
      const btn = form.querySelector("button[type=submit]");
      if (btn) { btn.disabled = true; btn.textContent = "Uploading…"; }
    });
  });

  // ---- review screen keyboard shortcuts (ignored while typing)
  const reviewNav = document.getElementById("review-nav");
  if (reviewNav) {
    document.addEventListener("keydown", (e) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const tag = (e.target.tagName || "").toLowerCase();
      if (tag === "textarea" || tag === "input" || tag === "select") return;
      const key = e.key.toLowerCase();
      if (key === "p" && reviewNav.dataset.prev) { location.href = reviewNav.dataset.prev; return; }
      if (key === "n" && reviewNav.dataset.next) { location.href = reviewNav.dataset.next; return; }
      const btn = document.querySelector('[data-key="' + key + '"]');
      if (btn) { e.preventDefault(); btn.click(); }
    });
  }

  // ---- results page
  const job = document.getElementById("job");
  if (!job) return;
    const LEVEL = { pass: "OK", fail: "Fake", review: "Check", info: "Note" };
  const tbody = document.querySelector("#results tbody");
  const search = document.getElementById("search");
  let results = [];
  let filter = "ALL";
  const open = new Set();

  function el(tag, attrs, children) {
    const node = document.createElement(tag);
    Object.entries(attrs || {}).forEach(([k, v]) => {
      if (k === "class") node.className = v; else if (k === "text") node.textContent = v; else node.setAttribute(k, v);
    });
    (children || []).forEach((c) => node.append(c));
    return node;
  }

  function matches(r) {
    if (filter === "DUP") { if (!(r.duplicates && r.duplicates.length)) return false; }
    else if (filter !== "ALL" && r.status !== filter) return false;
    const q = (search.value || "").trim().toLowerCase();
    if (!q) return true;
    const official = r.official || {};
    return [r.student_name, r.roll_number, r.student_email, r.source, r.certificate_id, official.name, r.summary]
      .some((v) => (v || "").toLowerCase().includes(q));
  }

  function render() {
    tbody.replaceChildren();
    const shown = results.filter(matches);
    document.getElementById("empty").hidden = shown.length > 0 || results.length === 0;
    shown.forEach((r) => {
      const official = r.official || {};
      const who = el("td", {}, [el("div", { text: r.student_name || official.name || "—" })]);
      if (r.roll_number) who.append(el("div", { class: "sub", text: r.roll_number }));
      const pid = el("td", {}, [el("div", { text: r.platform || "—" })]);
      if (r.certificate_id) pid.append(el("div", { class: "sub", text: r.certificate_id }));
      const link = el("a", { href: job.dataset.item + r.index, text: "Details" });
      link.addEventListener("click", (e) => e.stopPropagation());
      const badge = el("td", {}, [el("span", { class: "badge " + (r.status || "PENDING"), text: r.status_label })]);
      if (r.review_status) badge.append(el("span", { class: "teacher", text: "teacher decision" }));
      (r.duplicates || []).forEach((d) => badge.append(el("span", { class: "teacher", text: d.category })));
      if (r.technical && r.technical.not_certificate) badge.append(el("span", { class: "flag-notcert", text: "Not a certificate" }));
      const row = el("tr", { class: "row", tabindex: "0", "aria-expanded": String(open.has(r.index)) }, [
        el("td", { text: String(r.index + 1) }),
        badge,
        who,
        el("td", { text: r.checked ? r.summary : "Checking…" }),
        pid,
        el("td", { class: "sub", text: r.source }),
        el("td", {}, [link]),
      ]);
      const toggle = () => { open.has(r.index) ? open.delete(r.index) : open.add(r.index); render(); };
      row.addEventListener("click", toggle);
      row.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(); } });
      tbody.append(row);
      if (open.has(r.index) || results.length === 1) {
        const list = el("ul", { class: "findings" }, r.findings.map((f) =>
          el("li", { class: "f-" + f.level }, [el("span", { class: "flevel", text: LEVEL[f.level] || f.level }), document.createTextNode(" " + f.message)])));
        tbody.append(el("tr", { class: "detail" }, [el("td", { colspan: "7" }, [list])]));
      }
    });
  }

  document.querySelectorAll(".stat").forEach((b) => b.addEventListener("click", () => {
    filter = b.dataset.filter;
    document.querySelectorAll(".stat").forEach((x) => x.classList.toggle("active", x === b && filter !== "ALL"));
    render();
  }));
  search.addEventListener("input", render);

  const downloads = document.querySelectorAll("[data-download]");
  function poll() {
    fetch(job.dataset.api, { headers: { Accept: "application/json" }, credentials: "same-origin" })
      .then((r) => { if (!r.ok) throw new Error("HTTP " + r.status); return r.json(); })
      .then((data) => {
        const j = data.job;
        results = data.results;
        const counts = { ALL: j.total, GENUINE: 0, FAKE: 0, REVIEW: 0, DUP: 0 };
        results.forEach((r) => {
          if (r.status) counts[r.status] = (counts[r.status] || 0) + 1;
          if (r.duplicates && r.duplicates.length) counts.DUP += 1;
        });
        const ds = document.getElementById("display-status");
        if (ds && ds.textContent !== j.display_status) {
          ds.textContent = j.display_status;
          ds.className = "status-tag s-" + j.display_status.replace(/ /g, "");
          document.querySelectorAll(".flow li").forEach((li) => li.classList.toggle("current", li.textContent === j.display_status));
        }
        const fin = document.getElementById("finalize-box");
        if (fin) fin.hidden = j.display_status !== "Needs Review";
        const reviewed = results.filter((r) => r.review_status).length;
        document.getElementById("reviewed-note").textContent =
          reviewed ? reviewed + " result(s) decided by a teacher." : "Open a result to confirm or override it.";
        Object.entries(counts).forEach(([k, v]) => {
          const n = document.querySelector('[data-count="' + k + '"]');
          if (n) n.textContent = String(v);
        });
        const pct = j.total ? Math.round((100 * j.done) / j.total) : 100;
        document.querySelector("#progress .fill").style.width = pct + "%";
        const running = j.status === "running" || j.status === "queued";
        document.querySelector("#progress .label").textContent = j.status === "queued" && j.done === 0
          ? "Waiting to start…" : "Checking certificates… " + j.done + " of " + j.total;
        downloads.forEach((a) => a.setAttribute("aria-disabled", String(running)));
        if (j.status === "failed") {
          const err = document.getElementById("job-error");
          err.textContent = j.error; err.hidden = false;
        }
        document.getElementById("progress").hidden = !running;
        render();
        if (running) setTimeout(poll, 1500);
      })
      .catch(() => setTimeout(poll, 4000));
  }
  poll();
})();
