import { RagClient } from "../sdk/js/rag-sdk.mjs";

const baseUrl = process.env.RAG_BASE_URL || "http://127.0.0.1:8900";
const apiKey = process.env.RAG_API_KEY || "key-tenant-a";
const corpusId = `sdk_${Math.random().toString(16).slice(2, 10)}`;

const client = new RagClient({ baseUrl, apiKey });
await client.createCorpus(corpusId, "SDK sample");
const accepted = await client.ingest(corpusId, {
  sourceUri: "doc://walnut-chair",
  text: "Walnut lounge chair with a curved seat and brass feet.",
  metadata: { kind: "note" },
});
const job = await client.waitJob(accepted.jobId);
if (job.state !== "succeeded") {
  throw new Error(job.error || "ingest failed");
}
const answer = await client.query("What kind of chair is described?", {
  corpusIds: [corpusId],
  filters: { kind: "note" },
});
console.log(answer.answer);
for (const citation of answer.citations) {
  console.log(`- ${citation.sourceUri}: ${citation.text}`);
}
