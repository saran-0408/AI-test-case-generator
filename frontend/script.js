"use strict";
const $ = (selector) => document.querySelector(selector);
const esc = (value) => String(value ?? "").replace(/[&<>"']/g,
  (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

/* ---------- small per-tab state ---------- */
const memory = {};
const store = {
  get(key) { try { return JSON.parse(sessionStorage.getItem(key)) ?? memory[key]; } catch { return memory[key]; } },
  set(key, value) {
    memory[key] = value;
    try { value == null ? sessionStorage.removeItem(key) : sessionStorage.setItem(key, JSON.stringify(value)); } catch { /* storage unavailable */ }
  },
};

/* ---------- Python syntax highlighting ---------- */
const TOKEN = /(#[^\n]*)|((?:\b[rbfu]{1,2})?(?:"""[\s\S]*?(?:"""|$)|'''[\s\S]*?(?:'''|$)|"(?:\\.|[^"\\\n])*"?|'(?:\\.|[^'\\\n])*'?))|\b(False|None|True|and|as|assert|async|await|break|class|continue|def|del|elif|else|except|finally|for|from|global|if|import|in|is|lambda|nonlocal|not|or|pass|raise|return|try|while|with|yield|match|case)\b|\b(\d+(?:\.\d+)?)\b|\b([A-Za-z_]\w*)(?=\()/g;
function highlight(code) {
  let out = "", last = 0;
  for (const match of code.matchAll(TOKEN)) {
    const kind = ["c", "s", "k", "n", "f"][match.slice(1).findIndex((g) => g !== undefined)];
    out += esc(code.slice(last, match.index)) + `<span class="${kind}">${esc(match[0])}</span>`;
    last = match.index + match[0].length;
  }
  return out + esc(code.slice(last));
}
const codeBlock = (code) => `<pre class="code"><code>${highlight(code)}</code></pre>`;

/* ---------- server calls and messages ---------- */
function notify(text, info = false) {
  const box = $("#message");
  box.textContent = text || "";
  box.style.display = text ? "block" : "none";
  box.className = info ? "info" : "";
}
async function api(url, options = {}) {
  $("#busy").style.display = "block";
  try {
    if (options.json) {
      options = { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(options.json) };
    }
    const response = await fetch(url, options);
    const data = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
    return data;
  } catch (error) {
    if (error instanceof TypeError) throw new Error("Cannot reach the server. Is 'python app.py' still running?");
    throw error;
  } finally {
    $("#busy").style.display = "none";
  }
}
async function guarded(task, button) {
  notify("");
  if (button) button.disabled = true;
  try { await task(); } catch (error) { notify(error.message); window.scrollTo(0, 0); }
  finally { if (button) button.disabled = false; }
}

const table = (headers, rows) => `<div class="table-wrap"><table><thead><tr>${headers.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`).join("")}</tbody></table></div>`;
const badge = (status) => `<span class="badge-s ${esc(status)}">${esc(status)}</span>`;
const stat = (label, value) => `<div class="panel"><b>${esc(value)}</b>${label}</div>`;
const needs = (text, view, label) => `<div class="panel"><p>${text}</p><a class="btn-purple" href="#${view}">${label}</a></div>`;
const downloads = (id) => ["html", "csv", "json"].map((f) => `<a class="btn-soft" href="/api/report/${esc(id)}/${f}">Download ${f.toUpperCase()}</a>`).join(" ");

/* ---------- Home ---------- */
async function showHome() {
  const data = await api("/api/status");
  const total = data.history.reduce((sum, r) => sum + r.total, 0);
  const passed = data.history.reduce((sum, r) => sum + r.passed, 0);
  $("#stats").innerHTML = stat("Test runs", data.history.length) + stat("Tests executed", total) +
    stat("Overall success", total ? `${Math.round(100 * passed / total)}%` : "–") +
    stat("Sandbox", data.sandbox) + stat("Type model accuracy (cross-validation)", `${data.model_accuracy}%`);
  $("#history").innerHTML = historyTable(data.history);
  if (data.sandbox === "disabled") notify("Test execution is off: no sandbox available. Build the Docker image, or restart with: python app.py --local-sandbox (see README).", true);
}
function historyTable(history) {
  if (!history.length) return '<span class="muted">No test runs yet.</span>';
  return table(["File", "Date", "Total", "Passed", "Failed", "Errors", "Success", "Report"], history.slice(0, 20).map((r) =>
    [esc(r.filename), esc(r.generated_at), r.total, r.passed, r.failed, r.errors, `${r.success_percentage}%`, downloads(r.id)]));
}

/* ---------- Upload / editor ---------- */
async function showUpload() {
  const project = store.get("project");
  $("#view").innerHTML = `
  <div class="panel"><h2>Upload or paste Python code</h2>
    <div class="row-gap mb-3">
      <input type="file" id="file" accept=".py" aria-label="Upload a .py file">
      <select id="sample" aria-label="Load a sample program"><option value="">Load a sample…</option></select>
      <input type="text" id="filename" aria-label="File name" value="${esc(project?.filename || "my_code.py")}">
    </div>
    <div class="editor"><pre aria-hidden="true"><code id="shadow"></code></pre>
      <textarea id="code" spellcheck="false" wrap="off" aria-label="Source code" placeholder="# Paste your Python code here"></textarea></div>
    <div class="row-gap mt-3"><button class="btn-purple" id="submit">Validate and analyze</button><button class="btn-soft" id="clear">Clear</button></div>
  </div>`;
  const code = $("#code"), shadow = $("#shadow");
  const sync = () => {
    shadow.innerHTML = highlight(code.value) + "\n ";
    shadow.parentElement.scrollTop = code.scrollTop;
    shadow.parentElement.scrollLeft = code.scrollLeft;
  };
  const load = (text, name) => { code.value = text; if (name) $("#filename").value = name; sync(); };
  load(store.get("draft") ?? project?.code ?? "");
  code.addEventListener("input", () => { store.set("draft", code.value); sync(); });
  code.addEventListener("scroll", sync);
  code.addEventListener("keydown", (e) => {
    if (e.key === "Tab" && !e.shiftKey) { e.preventDefault(); code.setRangeText("    ", code.selectionStart, code.selectionEnd, "end"); sync(); }
  });
  $("#clear").onclick = () => { load("", "my_code.py"); store.set("draft", ""); $("#file").value = ""; };

  const submit = (options) => guarded(async () => {
    const data = await api("/api/upload", options);
    store.set("project", { id: data.id, code: data.code, filename: data.analysis.filename });
    ["generated", "report", "draft"].forEach((k) => store.set(k, null));
    location.hash = "analysis";
  }, $("#submit"));

  $("#file").onchange = (e) => guarded(async () => {
    const file = e.target.files[0];
    if (!file) return;
    if (!file.name.toLowerCase().endsWith(".py")) { e.target.value = ""; throw new Error("Only Python (.py) files are allowed."); }
    if (file.size > 100000) { e.target.value = ""; throw new Error("The file is larger than 100 KB."); }
    load(await file.text(), file.name);
    store.set("draft", code.value);
    notify(`Loaded ${file.name}. Review it below, then choose "Validate and analyze".`, true);
  });
  $("#submit").onclick = () => submit({ json: { code: code.value, filename: $("#filename").value } });

  const samples = await api("/api/samples");
  $("#sample").innerHTML += samples.map((s, i) => `<option value="${i}">${esc(s.name)}</option>`).join("");
  $("#sample").onchange = (e) => { const s = samples[e.target.value]; if (s) { load(s.code, s.name); store.set("draft", s.code); } };
}

/* ---------- Analysis ---------- */
async function showAnalysis() {
  const project = store.get("project");
  if (!project) { $("#view").innerHTML = needs("Submit some code first.", "upload", "Open the editor"); return; }
  const a = await api(`/api/analyze/${project.id}`);
  const functions = a.functions.map((f) => `
    <div class="panel"><div class="row-gap"><h2 class="m-0">${esc(f.qualname)}</h2><span class="badge-s">complexity ${f.complexity}</span>${f.is_async ? '<span class="badge-s">async</span>' : ""}</div>
      <p class="mt-2"><code>${esc(f.signature)}</code></p>
      ${f.parameters.length ? table(["Parameter", "Type", "Detected from", "Confidence", "Default"], f.parameters.map((p) =>
        [esc(p.name), esc(p.type), esc(p.type_source), `${Math.round(p.confidence * 100)}%`, esc(p.default ?? "–")])) : '<p class="muted">No input parameters.</p>'}
      <p class="mt-3 mb-1"><b>Returns:</b> ${esc(f.returns.join("  |  ") || "nothing (None)")}</p>
      ${f.raises.length ? `<p class="mb-1"><b>Raises:</b> ${esc(f.raises.join(", "))}</p>` : ""}
      <p class="mb-0"><b>Mocks needed:</b> ${esc(f.mocks.map((m) => `${m.target} (${m.reason})`).join(", ") || "none")}</p>
      <details><summary>Execution paths (${f.paths.length})</summary><ol>${f.paths.map((p) => `<li><code>${esc(p)}</code></li>`).join("")}</ol></details>
    </div>`).join("");
  $("#view").innerHTML = `
    <div class="stats">${stat("Lines", a.line_count)}${stat("Functions and methods", a.functions.length)}${stat("Classes", a.classes.length)}${stat("Imports", a.imports.length)}</div>
    ${a.safety_problems.length ? `<div class="panel"><h2>${badge("error")} This code will not be executed</h2><ul>${a.safety_problems.map((p) => `<li>${esc(p)}</li>`).join("")}</ul><p class="muted mb-0">You can still analyze it and generate tests.</p></div>` : ""}
    <div class="panel"><h2>${esc(a.filename)}</h2>${codeBlock(project.code)}
      ${a.classes.length ? `<p class="mt-3 mb-0"><b>Classes:</b> ${esc(a.classes.map((c) => `${c.name} [${c.methods.join(", ")}]`).join("; "))}</p>` : ""}
      ${a.mocked_modules.length ? `<p class="mt-2 mb-0"><b>Modules replaced by mocks:</b> ${esc(a.mocked_modules.join(", "))}</p>` : ""}</div>
    <div class="panel row-gap"><label for="framework"><b>Framework</b></label>
      <select id="framework"><option value="pytest">Pytest</option><option value="unittest">Unittest</option></select>
      <button class="btn-purple" id="generate" ${a.functions.length ? "" : "disabled"}>Generate test cases</button></div>
    ${functions || '<div class="panel">No functions were found in this file.</div>'}`;
  $("#generate").onclick = (e) => guarded(async () => {
    const framework = $("#framework").value;
    store.set("generated", await api("/api/generate", { json: { id: project.id, framework } }));
    store.set("report", null);
    location.hash = "tests";
  }, e.target);
}

/* ---------- Generated tests ---------- */
function saveFile(name, text) {
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob([text], { type: "text/plain" }));
  link.download = name;
  link.click();
  URL.revokeObjectURL(link.href);
}
async function showTests() {
  const project = store.get("project"), g = store.get("generated");
  if (!project || !g) { $("#view").innerHTML = needs("Generate test cases from the analysis page first.", "analysis", "Go to analysis"); return; }
  const count = (key) => g.cases.filter((c) => c.polarity === key).length;
  const expectation = (c) => c.expect === "equals" ? `equals ${c.value}` : c.expect === "raises" ? `raises ${c.exceptions[0]}`
    : c.expect === "controlled" ? `handled or ${c.exceptions.join("/")}` : "runs without error";
  const datasets = Object.entries(g.datasets).flatMap(([fn, rows]) => rows.map((d) =>
    [esc(fn), esc(d.parameter), esc(d.type), esc(d.valid.join(", ")), esc(d.boundary.join(", ") || "–"), esc(d.invalid.join(", ") || "–")]));
  $("#view").innerHTML = `
    <div class="stats">${stat("Test cases", g.cases.length)}${stat("Positive", count("positive"))}${stat("Boundary", count("boundary"))}${stat("Negative", count("negative"))}</div>
    <div class="panel row-gap"><button class="btn-purple" id="run" ${g.cases.length ? "" : "disabled"}>Run tests in sandbox</button>
      <button class="btn-soft" id="save">Download test file</button><button class="btn-soft" id="data">Download test data</button></div>
    ${g.skipped.length ? `<div class="panel muted">Skipped: ${esc(g.skipped.map((s) => `${s.function} (${s.reason})`).join(", "))}</div>` : ""}
    <div class="panel"><h2>Test cases</h2><select id="filter" aria-label="Filter test cases" class="mb-2"><option value="">All types</option><option value="positive">Positive</option><option value="boundary">Boundary</option><option value="negative">Negative</option></select><div id="cases"></div></div>
    <div class="panel"><h2>Test data sets</h2>${table(["Function", "Parameter", "Type", "Valid", "Boundary", "Invalid"], datasets)}</div>
    <div class="panel"><h2>Generated ${esc(g.framework)} code</h2>${codeBlock(g.code)}</div>`;
  const draw = () => {
    const wanted = $("#filter").value;
    $("#cases").innerHTML = table(["Function", "Category", "Type", "Description", "Call", "Expected"],
      g.cases.filter((c) => !wanted || c.polarity === wanted).map((c) =>
        [esc(c.function), esc(c.category), badge(c.polarity), esc(c.description), `<code>${esc(c.call)}</code>`, esc(expectation(c))]));
  };
  $("#filter").onchange = draw;
  draw();
  $("#save").onclick = () => saveFile("test_generated.py",
    `# Save your code as module_under_test.py next to this file.\n${g.code}`);
  $("#data").onclick = () => saveFile("test_data.json", JSON.stringify(g.datasets, null, 2));
  $("#run").onclick = (e) => guarded(async () => {
    notify("Running tests in the sandbox…", true);
    store.set("report", await api("/api/execute", { json: { id: project.id, framework: g.framework } }));
    notify("");
    location.hash = "results";
  }, e.target);
}

/* ---------- Results and reports ---------- */
const summary = (r) => `<div class="stats">${stat("Total", r.total)}${stat("Passed", r.passed)}${stat("Failed", r.failed)}${stat("Errors", r.errors)}${stat("Success", `${r.success_percentage}%`)}</div>
  <div class="panel"><div class="bar" role="img" aria-label="${r.success_percentage}% passed"><i style="width:${Number(r.success_percentage)}%"></i></div></div>`;
async function showResults() {
  const r = store.get("report");
  if (!r) { $("#view").innerHTML = needs("No results yet. Generate tests and run them.", "tests", "Go to tests"); return; }
  $("#view").innerHTML = `${summary(r)}
    <div class="panel row-gap"><select id="filter" aria-label="Filter results"><option value="">All results</option><option>passed</option><option>failed</option><option>error</option></select>
      <a class="btn-purple" href="#reports">View report</a><span class="muted">Sandbox: ${esc(r.sandbox)} · ${esc(r.framework)}</span></div>
    <div class="panel" id="rows"></div>`;
  const draw = () => {
    const wanted = $("#filter").value;
    $("#rows").innerHTML = table(["Status", "Function", "Test", "Call", "Execution error"],
      r.results.filter((x) => !wanted || x.status === wanted).map((x) =>
        [badge(x.status), esc(x.function), esc(x.description), `<code>${esc(x.call)}</code>`, esc(x.error || "–")]));
  };
  $("#filter").onchange = draw;
  draw();
}
async function showReports() {
  const data = await api("/api/status");
  const r = store.get("report");
  const current = r ? `${summary(r)}
    <div class="panel"><h2>Current report: ${esc(r.filename)}</h2><div class="row-gap">${downloads(r.id)}</div></div>
    <div class="panel"><h2>Function-wise results</h2>${table(["Function", "Total", "Passed", "Failed", "Errors", "Success"], r.functions.map((f) =>
      [esc(f.function), f.total, f.passed, f.failed, f.errors, `${f.success_percentage}%`]))}</div>
    <div class="panel"><h2>Error descriptions</h2>${r.failures.length ? table(["Status", "Function", "Test", "Error"], r.failures.map((x) =>
      [badge(x.status), esc(x.function), esc(x.description), esc(x.error)])) : "All tests passed."}</div>` : "";
  $("#view").innerHTML = `${current}<div class="panel"><h2>Report history</h2>${historyTable(data.history)}</div>`;
}

/* ---------- routing ---------- */
const VIEWS = {
  upload: ["Code Editor", showUpload], analysis: ["Code Analysis", showAnalysis], tests: ["Generated Test Cases", showTests],
  results: ["Test Execution Results", showResults], reports: ["Test Reports", showReports],
};
function route() {
  const home = document.body.dataset.page === "home";
  const name = home ? "home" : (VIEWS[location.hash.slice(1)] ? location.hash.slice(1) : "upload");
  document.querySelectorAll("#sidebar a").forEach((a) => a.classList.toggle("active", a.dataset.view === name));
  if (home) { guarded(showHome); return; }
  const [title, show] = VIEWS[name];
  $("#title").textContent = title;
  const done = [store.get("project"), store.get("project"), store.get("generated"), store.get("report"), store.get("report")];
  $("#progress").innerHTML = ["Code submitted", "Analyzed", "Tests generated", "Tests executed", "Report ready"]
    .map((label, i) => `<span class="${done[i] ? "done" : ""}">${label}</span>`).join("");
  $("#view").innerHTML = "";
  window.scrollTo(0, 0);
  guarded(show);
}
window.addEventListener("hashchange", route);
route();
