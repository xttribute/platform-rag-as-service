const IS_LOCAL = window.location.hostname === "localhost" || window.location.hostname === "127.0.0.1";
const DEFAULT_KEY = IS_LOCAL ? "key-xttribute" : "";
const DEFAULT_ADMIN_KEY = IS_LOCAL ? "key-rag-admin" : "";
const IDENTITY_API_URL = IS_LOCAL ? "http://localhost:4100" : "https://api.xttribute.com";
const WEB_APP_URL = IS_LOCAL ? "http://localhost:3001" : "https://app.xttribute.com";
const CONSOLE_BASE = window.location.pathname.startsWith("/rag/") ? "/rag" : "";

if (window.location.hostname === "127.0.0.1") {
  window.location.replace(`http://localhost:8900${window.location.pathname}${window.location.search}`);
}
const ACCESS_TOKEN_NAME = "login_access_token";
const TABS = ["tenant", "placement", "ontology", "extractors", "corpus", "ingest", "documents", "retrieve", "query", "bindings"];

const state = {
  key: localStorage.getItem("ragApiKey") || DEFAULT_KEY,
  adminKey: localStorage.getItem("ragAdminKey") || DEFAULT_ADMIN_KEY,
  corpusId: localStorage.getItem("ragCorpusId") || "fun_c8dd600f-c7e1-4d6b-b9b7-d4dd4f298d95",
  tab: localStorage.getItem("ragConsoleTab") || "retrieve",
};

const $ = (id) => document.getElementById(id);
$("api-key").value = state.key;
$("admin-key").value = state.adminKey;
$("corpus-id").value = state.corpusId;
if ($("retrieve-corpus-id")) $("retrieve-corpus-id").value = state.corpusId;

function readCookie(name) {
  const parts = document.cookie.split(";");
  for (const part of parts) {
    const [key, ...rest] = part.trim().split("=");
    if (key === name) return decodeURIComponent(rest.join("="));
  }
  return "";
}

function showAccessGate(message, showHome) {
  $("console-shell").hidden = true;
  $("access-gate").hidden = false;
  $("access-gate-message").textContent = message;
  $("access-gate-home").hidden = !showHome;
  $("access-gate-home").href = `${WEB_APP_URL}/apps`;
}

function showConsole() {
  $("access-gate").hidden = true;
  $("console-shell").hidden = false;
}

async function requireAdminSession() {
  const token = readCookie(ACCESS_TOKEN_NAME);
  if (!token) {
    window.location.replace(`${WEB_APP_URL}/login`);
    throw new Error("Redirecting to login");
  }
  const response = await fetch(`${IDENTITY_API_URL}/api/auth/me`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!response.ok) {
    window.location.replace(`${WEB_APP_URL}/login`);
    throw new Error("Redirecting to login");
  }
  const session = await response.json();
  const roles = session.roles || [];
  if (!roles.includes("admin")) {
    showAccessGate("This account does not have admin access.", true);
    throw new Error("Admin access required");
  }
  showConsole();
  return session;
}

function showError(message) {
  const text = message || "";
  for (const id of ["error", "auth-error"]) {
    const el = $(id);
    el.hidden = !text;
    el.textContent = text;
  }
}

function credentialError(message) {
  if (message === "invalid credential") {
    return "invalid credential. Enter the tenant API key, not the tenant id.";
  }
  return message;
}

function setTenantLabel(text) {
  $("tenant-label").textContent = text;
}

function showTab(tab) {
  const next = TABS.includes(tab) ? tab : "tenant";
  state.tab = next;
  localStorage.setItem("ragConsoleTab", next);
  for (const button of document.querySelectorAll("#step-tabs [data-tab]")) {
    button.classList.toggle("active", button.dataset.tab === next);
  }
  for (const panel of document.querySelectorAll("[data-panel]")) {
    panel.classList.toggle("active", panel.dataset.panel === next);
  }
}

function clearResults() {
  $("pack-meta").textContent = "";
  $("hits").innerHTML = "";
  $("job-status").textContent = "No job yet.";
  $("answer").textContent = "No answer yet.";
  $("citations").innerHTML = "";
}

async function api(path, options = {}) {
  const isForm = typeof FormData !== "undefined" && options.body instanceof FormData;
  const headers = {
    Authorization: `Bearer ${state.key}`,
    ...(options.body && !isForm ? { "Content-Type": "application/json" } : {}),
    ...(options.headers || {}),
  };
  const response = await fetch(`${CONSOLE_BASE}${path}`, { ...options, headers });
  const text = await response.text();
  let data = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      throw new Error(`${response.status} ${path}`);
    }
  }
  if (!response.ok) {
    const detail = data.detail;
    throw new Error(typeof detail === "string" ? detail : `${response.status} ${path}`);
  }
  return data;
}

async function adminApi(path, options = {}) {
  const adminKey = $("admin-key").value.trim();
  if (!adminKey) throw new Error("Enter the admin key.");
  const headers = {
    Authorization: `Bearer ${adminKey}`,
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(options.headers || {}),
  };
  const response = await fetch(`${CONSOLE_BASE}${path}`, { ...options, headers });
  const text = await response.text();
  let data = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      throw new Error(`${response.status} ${path}`);
    }
  }
  if (!response.ok) {
    const detail = data.detail;
    throw new Error(typeof detail === "string" ? detail : `${response.status} ${path}`);
  }
  localStorage.setItem("ragAdminKey", adminKey);
  state.adminKey = adminKey;
  return data;
}

function showTenant(tenant) {
  $("tenant-view").textContent = JSON.stringify(tenant, null, 2);
  const placement = tenant.placement || {};
  $("placement-mode").value = placement.mode || "saas_shared";
  $("placement-corpus").value = placement.corpusStore || "postgres";
  $("placement-vector").value = placement.vectorStore || "pgvector";
  $("placement-object").value = placement.objectStore || "local";
}

async function apiBlob(path) {
  const response = await fetch(`${CONSOLE_BASE}${path}`, { headers: { Authorization: `Bearer ${state.key}` } });
  if (!response.ok) {
    throw new Error(`${response.status} ${path}`);
  }
  return response.blob();
}

async function connect() {
  const key = $("api-key").value.trim();
  if (!key) {
    setTenantLabel("Not connected");
    throw new Error(
      IS_LOCAL
        ? "Enter a tenant API key. Local keys are key-xttribute, key-tenant-a, and key-tenant-b."
        : "Enter the Xttribute tenant API key."
    );
  }
  state.key = key;
  setTenantLabel("Connecting…");
  clearResults();
  const ontology = await api("/v1/ontology");
  const tenant = await api("/v1/tenant");
  localStorage.setItem("ragApiKey", state.key);
  setTenantLabel(`Tenant ${ontology.tenantId}`);
  $("ontology-json").value = JSON.stringify(ontology.ontology, null, 2);
  $("extractors-json").value = JSON.stringify(ontology.ontology.extractors || [], null, 2);
  showTenant(tenant);
  await refreshCorpora();
  await refreshDocuments();
  await refreshBindings();
}

function setCorpusId(corpusId) {
  state.corpusId = corpusId;
  $("corpus-id").value = corpusId;
  if ($("retrieve-corpus-id")) $("retrieve-corpus-id").value = corpusId;
  localStorage.setItem("ragCorpusId", corpusId);
}

async function refreshCorpora() {
  const data = await api("/v1/corpora");
  const list = $("corpus-list");
  list.innerHTML = "";
  const ids = data.corpora.map((corpus) => corpus.corpus_id);
  for (const corpus of data.corpora) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = `${corpus.corpus_id} · ${corpus.corpus_hash || "no hash yet"}`;
    button.addEventListener("click", () => {
      setCorpusId(corpus.corpus_id);
    });
    item.appendChild(button);
    list.appendChild(item);
  }
  if (ids.length && !ids.includes($("corpus-id").value.trim())) {
    setCorpusId(ids[0]);
  } else {
    setCorpusId($("corpus-id").value.trim() || state.corpusId);
  }
}

async function waitJob(jobId) {
  for (let i = 0; i < 40; i += 1) {
    const job = await api(`/v1/jobs/${jobId}`);
    $("job-status").textContent = JSON.stringify(job, null, 2);
    if (job.state === "succeeded" || job.state === "failed") return job;
    await new Promise((resolve) => setTimeout(resolve, 150));
  }
  throw new Error("job did not finish");
}

document.querySelector("#step-tabs").addEventListener("click", (event) => {
  const button = event.target.closest("[data-tab]");
  if (button) showTab(button.dataset.tab);
});

document.querySelector("main").addEventListener("click", (event) => {
  const button = event.target.closest("[data-next]");
  if (button) showTab(button.dataset.next);
});

$("tenant-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    const created = await adminApi("/v1/tenants", {
      method: "POST",
      body: JSON.stringify({
        tenantId: $("new-tenant-id").value.trim(),
        apiKey: $("new-tenant-key").value.trim(),
        placement: {
          mode: $("placement-mode").value,
          corpusStore: $("placement-corpus").value,
          vectorStore: $("placement-vector").value,
          objectStore: $("placement-object").value,
        },
      }),
    });
    showTenant(created);
    $("api-key").value = created.apiKey;
    await connect();
    await refreshTenantList();
    showTab("placement");
  } catch (err) {
    if (String(err.message).includes("already exists")) {
      $("api-key").value = $("new-tenant-key").value.trim();
      try {
        await connect();
        await refreshTenantList();
        showError("Tenant already exists. Connected with the tenant API key.");
        return;
      } catch (connectErr) {
        showError(credentialError(connectErr.message));
        return;
      }
    }
    showError(err.message);
  }
});

async function refreshTenantList() {
  const data = await adminApi("/v1/admin/tenants");
  const list = $("tenant-list");
  list.innerHTML = "";
  for (const tenant of data.tenants) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = `${tenant.tenantId} · ${tenant.apiKey || "no api key stored"} · ${tenant.placement.vectorStore} · ${tenant.placement.objectStore}`;
    button.addEventListener("click", () => {
      if (tenant.apiKey) $("api-key").value = tenant.apiKey;
    });
    item.appendChild(button);
    list.appendChild(item);
  }
}

$("list-tenants").addEventListener("click", async () => {
  showError("");
  try {
    await refreshTenantList();
  } catch (err) {
    showError(err.message);
  }
});

$("load-tenant").addEventListener("click", async () => {
  showError("");
  try {
    showTenant(await api("/v1/tenant"));
  } catch (err) {
    showError(credentialError(err.message));
  }
});

$("placement-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    const saved = await api("/v1/tenant/placement", {
      method: "PUT",
      body: JSON.stringify({
        mode: $("placement-mode").value,
        corpusStore: $("placement-corpus").value,
        vectorStore: $("placement-vector").value,
        objectStore: $("placement-object").value,
      }),
    });
    showTenant(saved);
  } catch (err) {
    showError(credentialError(err.message));
  }
});

$("auth-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    await connect();
  } catch (err) {
    setTenantLabel("Not connected");
    $("corpus-list").innerHTML = "";
    showError(credentialError(err.message));
  }
});

$("refresh-corpora").addEventListener("click", async () => {
  showError("");
  try {
    await refreshCorpora();
  } catch (err) {
    showError(credentialError(err.message));
  }
});

$("corpus-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    const corpusId = $("corpus-id").value.trim();
    try {
      await api("/v1/corpora", {
        method: "POST",
        body: JSON.stringify({ corpusId, name: $("corpus-name").value.trim() || corpusId }),
      });
    } catch (err) {
      if (!String(err.message).includes("already exists")) throw err;
    }
    setCorpusId(corpusId);
    await refreshCorpora();
  } catch (err) {
    showError(credentialError(err.message));
  }
});

$("ingest-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    const corpusId = $("corpus-id").value.trim();
    const metadata = JSON.parse($("metadata").value || "{}");
    const accepted = await api(`/v1/corpora/${corpusId}/documents`, {
      method: "POST",
      body: JSON.stringify({
        sourceUri: $("source-uri").value.trim(),
        sourceVersion: $("source-version").value.trim() || "1",
        contentType: "text/plain",
        text: $("ingest-text").value,
        metadata,
      }),
    });
    $("job-status").textContent = JSON.stringify(accepted, null, 2);
    if (accepted.jobId) await waitJob(accepted.jobId);
    await refreshCorpora();
    await refreshDocuments();
  } catch (err) {
    showError(credentialError(err.message));
  }
});

async function refreshDocuments() {
  const corpusId = $("corpus-id").value.trim();
  const root = $("document-list");
  root.innerHTML = "";
  let data;
  try {
    data = await api(`/v1/corpora/${corpusId}/documents`);
  } catch (err) {
    if (String(err.message).includes("corpus not found")) return;
    throw err;
  }
  for (const document of data.documents) {
    const row = window.document.createElement("article");
    row.className = "doc";
    row.innerHTML = `<strong>${document.sourceUri}</strong> · ${document.artifactClass || "unstructured"} · ${document.status}
      <div class="doc-actions"></div>
      <pre>${document.extractText || ""}</pre>`;
    const actions = row.querySelector(".doc-actions");
    const download = window.document.createElement("button");
    download.type = "button";
    download.textContent = "Download";
    download.addEventListener("click", async () => {
      try {
        const blob = await apiBlob(`/v1/corpora/${corpusId}/documents/${document.documentId}/content?raw=true`);
        const url = URL.createObjectURL(blob);
        const link = window.document.createElement("a");
        link.href = url;
        link.download = document.filename || document.documentId;
        link.click();
        URL.revokeObjectURL(url);
      } catch (err) {
        showError(err.message);
      }
    });
    const view = window.document.createElement("button");
    view.type = "button";
    view.textContent = "View extract";
    view.addEventListener("click", async () => {
      try {
        if (document.artifactClass === "structured") {
          const extract = await api(`/v1/corpora/${corpusId}/extracts/${document.documentId}`);
          $("extract-view").textContent = JSON.stringify(extract, null, 2);
        } else {
          $("extract-view").textContent = document.extractText || "No extract text.";
        }
      } catch (err) {
        showError(err.message);
      }
    });
    const remove = window.document.createElement("button");
    remove.type = "button";
    remove.textContent = "Delete";
    remove.addEventListener("click", async () => {
      try {
        await api(`/v1/corpora/${corpusId}/documents/${document.documentId}`, { method: "DELETE" });
        await refreshDocuments();
        await refreshCorpora();
      } catch (err) {
        showError(err.message);
      }
    });
    actions.append(download, view, remove);
    root.appendChild(row);
  }
}

$("file-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    const corpusId = $("corpus-id").value.trim();
    const file = $("file-input").files[0];
    const structured = $("structured-json").value.trim();
    let accepted;
    if (file) {
      const form = new FormData();
      form.append("file", file);
      form.append("sourceUri", $("file-source-uri").value.trim());
      form.append("sourceVersion", $("file-source-version").value.trim() || "1");
      form.append("metadata", $("file-metadata").value || "{}");
      accepted = await api(`/v1/corpora/${corpusId}/documents`, { method: "POST", body: form });
    } else if (structured) {
      accepted = await api(`/v1/corpora/${corpusId}/documents`, {
        method: "POST",
        body: JSON.stringify({
          sourceUri: $("file-source-uri").value.trim(),
          sourceVersion: $("file-source-version").value.trim() || "1",
          contentType: "application/json",
          structured: JSON.parse(structured),
          metadata: JSON.parse($("file-metadata").value || "{}"),
        }),
      });
    } else {
      throw new Error("Choose a file or paste structured JSON.");
    }
    $("job-status").textContent = JSON.stringify(accepted, null, 2);
    if (accepted.jobId) {
      const job = await waitJob(accepted.jobId);
      if (job.state === "failed") throw new Error(job.error || "ingest failed");
    }
    await refreshCorpora();
    await refreshDocuments();
  } catch (err) {
    showError(credentialError(err.message));
  }
});

$("refresh-documents").addEventListener("click", async () => {
  showError("");
  try {
    await refreshDocuments();
  } catch (err) {
    showError(credentialError(err.message));
  }
});

if ($("retrieve-corpus-id")) {
  $("retrieve-corpus-id").addEventListener("change", () => {
    setCorpusId($("retrieve-corpus-id").value.trim());
  });
}
$("corpus-id").addEventListener("change", () => {
  setCorpusId($("corpus-id").value.trim());
});

$("retrieve-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    const pack = await api("/v1/retrieve", {
      method: "POST",
      body: JSON.stringify({
        corpusIds: [($("retrieve-corpus-id") && $("retrieve-corpus-id").value.trim()) || $("corpus-id").value.trim()],
        query: $("query").value,
        filters: JSON.parse($("filters").value || "{}"),
        searchType: $("search-type").value,
        topK: 8,
      }),
    });
    $("pack-meta").textContent = `corpusHash ${pack.corpusHash || "none"} · ${pack.chunks.length} hits`;
    $("hits").innerHTML = pack.chunks
      .map(
        (hit) => `<article class="hit">
          <strong>${hit.score.toFixed(4)}</strong> · ${hit.citation.sourceUri}<br />
          ${hit.text}
        </article>`
      )
      .join("");
  } catch (err) {
    clearResults();
    showError(credentialError(err.message));
  }
});

$("query-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    const bindingId = $("query-binding-id").value.trim();
    const result = await api("/v1/query", {
      method: "POST",
      body: JSON.stringify({
        query: $("question").value,
        corpusIds: bindingId ? [] : [$("corpus-id").value.trim()],
        bindingId: bindingId || null,
        filters: JSON.parse($("query-filters").value || "{}"),
        searchType: $("query-search-type").value,
        topK: 8,
      }),
    });
    $("answer").textContent = result.answer;
    $("citations").innerHTML = (result.citations || [])
      .map(
        (citation) => `<article class="hit">
          <strong>${citation.score.toFixed(4)}</strong> · ${citation.sourceUri}<br />
          ${citation.text}
        </article>`
      )
      .join("");
  } catch (err) {
    $("answer").textContent = "No answer yet.";
    $("citations").innerHTML = "";
    showError(credentialError(err.message));
  }
});

async function refreshBindings() {
  const data = await api("/v1/bindings");
  const list = $("binding-list");
  list.innerHTML = "";
  for (const binding of data.bindings) {
    const item = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = `${binding.bindingId} · ${binding.corpusIds.join(", ")}`;
    button.addEventListener("click", () => {
      $("binding-id").value = binding.bindingId;
      $("binding-name").value = binding.name;
      $("binding-corpora").value = binding.corpusIds.join(",");
      $("binding-filters").value = JSON.stringify(binding.filters || {});
      $("binding-instructions").value = binding.instructions || "";
      $("binding-search-type").value = binding.searchType || "hybrid";
      $("query-binding-id").value = binding.bindingId;
      $("binding-view").textContent = JSON.stringify(binding, null, 2);
    });
    item.appendChild(button);
    list.appendChild(item);
  }
}

$("binding-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    const bindingId = $("binding-id").value.trim();
    const saved = await api(`/v1/bindings/${bindingId}`, {
      method: "PUT",
      body: JSON.stringify({
        bindingId,
        name: $("binding-name").value.trim() || bindingId,
        corpusIds: $("binding-corpora").value.split(",").map((item) => item.trim()).filter(Boolean),
        filters: JSON.parse($("binding-filters").value || "{}"),
        searchType: $("binding-search-type").value,
        instructions: $("binding-instructions").value,
        topK: 8,
      }),
    });
    $("binding-view").textContent = JSON.stringify(saved, null, 2);
    $("query-binding-id").value = saved.bindingId;
    await refreshBindings();
  } catch (err) {
    showError(credentialError(err.message));
  }
});

$("load-bindings").addEventListener("click", async () => {
  showError("");
  try {
    await refreshBindings();
  } catch (err) {
    showError(credentialError(err.message));
  }
});

$("ontology-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    const body = JSON.parse($("ontology-json").value);
    const saved = await api("/v1/ontology", { method: "PUT", body: JSON.stringify(body) });
    $("ontology-json").value = JSON.stringify(saved.ontology, null, 2);
  } catch (err) {
    showError(credentialError(err.message));
  }
});

$("extractor-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  showError("");
  try {
    const extractors = JSON.parse($("extractors-json").value || "[]");
    const saved = await api("/v1/extractors", { method: "PUT", body: JSON.stringify({ extractors }) });
    $("extractors-json").value = JSON.stringify(saved.extractors, null, 2);
  } catch (err) {
    showError(credentialError(err.message));
  }
});

$("load-extractors").addEventListener("click", async () => {
  showError("");
  try {
    const data = await api("/v1/extractors");
    $("extractors-json").value = JSON.stringify(data.extractors, null, 2);
  } catch (err) {
    showError(credentialError(err.message));
  }
});

$("load-ontology").addEventListener("click", async () => {
  showError("");
  try {
    const data = await api("/v1/ontology");
    $("ontology-json").value = JSON.stringify(data.ontology, null, 2);
  } catch (err) {
    showError(credentialError(err.message));
  }
});

showTab(state.tab);

requireAdminSession()
  .then(() => connect())
  .catch((err) => {
    const message = String(err.message || "");
    if (message.includes("Redirecting") || message.includes("Admin access")) {
      return;
    }
    if (!$("console-shell").hidden) {
      showError(credentialError(err.message) || "Could not connect the tenant.");
      return;
    }
    showAccessGate(err.message || "Could not verify the Xttribute admin session.", true);
  });
