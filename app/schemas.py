from typing import Any

from pydantic import BaseModel, Field


class OntologyBody(BaseModel):
    kinds: list[dict[str, Any]] = Field(default_factory=list)
    metadataFields: list[str] = Field(default_factory=list)
    scopeLevels: list[dict[str, Any]] = Field(default_factory=list)
    extractors: list[dict[str, Any]] = Field(default_factory=list)


class CorpusCreate(BaseModel):
    corpusId: str
    name: str | None = None
    indexMode: str = "auto"
    embeddingModelRef: str | None = None
    dimensions: int | None = None
    chunkSize: int = 800
    chunkOverlap: int = 100


class DocumentIngest(BaseModel):
    sourceUri: str
    sourceVersion: str = "1"
    contentType: str = "text/plain"
    text: str | None = None
    structured: Any | None = None
    blobRef: str | None = None
    fileBase64: str | None = None
    filename: str | None = None
    artifactClass: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    tenantId: str | None = None


class ExtractorsBody(BaseModel):
    extractors: list[dict[str, Any]] = Field(default_factory=list)


class RetrieveRequest(BaseModel):
    corpusIds: list[str] = Field(default_factory=list)
    bindingId: str | None = None
    query: str
    filters: dict[str, Any] = Field(default_factory=dict)
    topK: int | None = None
    minScore: float | None = None
    searchType: str | None = None
    tenantId: str | None = None


class QueryRequest(RetrieveRequest):
    instructions: str | None = None


class PlacementBody(BaseModel):
    mode: str = "saas_shared"
    corpusStore: str = "postgres"
    vectorStore: str = "pgvector"
    objectStore: str = "local"


class TenantCreate(BaseModel):
    tenantId: str
    apiKey: str
    placement: PlacementBody | None = None


class BindingBody(BaseModel):
    bindingId: str
    name: str | None = None
    corpusIds: list[str]
    filters: dict[str, Any] = Field(default_factory=dict)
    topK: int = 12
    minScore: float | None = None
    searchType: str = "hybrid"
    instructions: str = ""
