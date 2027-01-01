export class RagError extends Error {
  constructor(statusCode, detail) {
    super(detail);
    this.statusCode = statusCode;
    this.detail = detail;
  }
}

export class RagClient {
  constructor({ baseUrl, apiKey }) {
    this.baseUrl = baseUrl.replace(/\/$/, "");
    this.apiKey = apiKey;
  }

  async createCorpus(corpusId, name) {
    return this.#json("POST", "/v1/corpora", { corpusId, name: name || corpusId });
  }

  async ingest(corpusId, { sourceUri, text, structured, sourceVersion = "1", metadata = {}, contentType = "text/plain" }) {
    const body = {
      sourceUri,
      sourceVersion,
      contentType: structured ? "application/json" : contentType,
      metadata,
    };
    if (structured !== undefined) body.structured = structured;
    else body.text = text || "";
    return this.#json("POST", `/v1/corpora/${corpusId}/documents`, body);
  }

  async ingestFile(corpusId, file, { sourceUri, sourceVersion = "1", metadata = {} } = {}) {
    const form = new FormData();
    form.append("file", file);
    form.append("sourceUri", sourceUri || `file://${file.name || "upload"}`);
    form.append("sourceVersion", sourceVersion);
    form.append("metadata", JSON.stringify(metadata));
    return this.#request("POST", `/v1/corpora/${corpusId}/documents`, { body: form });
  }

  async getJob(jobId) {
    return this.#json("GET", `/v1/jobs/${jobId}`);
  }

  async waitJob(jobId, { timeoutMs = 20000 } = {}) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const job = await this.getJob(jobId);
      if (job.state === "succeeded" || job.state === "failed") return job;
      await new Promise((resolve) => setTimeout(resolve, 100));
    }
    throw new RagError(408, `job ${jobId} did not finish`);
  }

  async retrieve(query, { corpusIds = [], bindingId, filters = {}, topK, searchType, minScore } = {}) {
    return this.#json("POST", "/v1/retrieve", {
      query,
      corpusIds,
      bindingId,
      filters,
      topK,
      searchType,
      minScore,
    });
  }

  async query(question, { corpusIds = [], bindingId, filters = {}, topK, searchType, minScore, instructions } = {}) {
    return this.#json("POST", "/v1/query", {
      query: question,
      corpusIds,
      bindingId,
      filters,
      topK,
      searchType,
      minScore,
      instructions,
    });
  }

  async putBinding(bindingId, { corpusIds, name, filters = {}, topK = 12, minScore, searchType = "hybrid", instructions = "" }) {
    return this.#json("PUT", `/v1/bindings/${bindingId}`, {
      bindingId,
      name: name || bindingId,
      corpusIds,
      filters,
      topK,
      minScore,
      searchType,
      instructions,
    });
  }

  async deleteDocument(corpusId, documentId) {
    return this.#json("DELETE", `/v1/corpora/${corpusId}/documents/${documentId}`);
  }

  async #json(method, path, body) {
    const options = { method, headers: { Authorization: `Bearer ${this.apiKey}` } };
    if (body !== undefined) {
      options.headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    return this.#request(method, path, options);
  }

  async #request(method, path, options = {}) {
    const headers = { Authorization: `Bearer ${this.apiKey}`, ...(options.headers || {}) };
    const response = await fetch(`${this.baseUrl}${path}`, { ...options, method, headers });
    const text = await response.text();
    let payload = {};
    if (text) {
      try {
        payload = JSON.parse(text);
      } catch {
        payload = { detail: text };
      }
    }
    if (!response.ok) {
      throw new RagError(response.status, typeof payload.detail === "string" ? payload.detail : `${response.status} ${path}`);
    }
    return payload;
  }
}
