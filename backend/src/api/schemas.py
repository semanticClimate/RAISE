"""
RAISE API Pydantic Schemas
Strict request and response contracts for all endpoints.
"""

from typing import Any, Dict, List, Optional, Union
from pydantic import BaseModel, ConfigDict


class QueryRequest(BaseModel):
    query: str
    thread_id: Optional[str] = None
    session_id: Optional[str] = None
    chat_history: Optional[List[Dict[str, str]]] = None
    hops: Optional[int] = 2
    top_k: Optional[int] = 4
    document_filter: Optional[str] = None
    active_docs: Optional[List[str]] = None
    mode: Optional[str] = "fast"
    library: Optional[str] = None
    parser: Optional[str] = None
    engine: Optional[str] = None
    parse_mode: Optional[str] = None
    extract_tables: Optional[Union[bool, str]] = None
    full_potential: Optional[Union[bool, str]] = None
    query_images: Optional[List[str]] = None


class ChatMessageRequest(BaseModel):
    message: Optional[str] = None
    query: Optional[str] = None
    mode: Optional[str] = "fast"
    session_id: Optional[str] = None
    thread_id: Optional[str] = None
    request_id: Optional[str] = None
    stream: Optional[bool] = False
    library: Optional[str] = None
    hops: Optional[int] = 2
    top_k: Optional[int] = 4
    chat_history: Optional[List[Dict[str, Any]]] = None
    active_docs: Optional[List[str]] = None
    document_filter: Optional[str] = None
    format: Optional[str] = "sse"
    parser: Optional[str] = None
    engine: Optional[str] = None
    parse_mode: Optional[str] = None
    extract_tables: Optional[Union[bool, str]] = None
    full_potential: Optional[Union[bool, str]] = None
    query_images: Optional[List[str]] = None


class AbortRequest(BaseModel):
    session_id: Optional[str] = None
    request_id: Optional[str] = None
    thread_id: Optional[str] = None


class FeedbackRequest(BaseModel):
    session_id: Optional[str] = None
    rating: Any
    reason: Optional[str] = None
    query: Optional[str] = None
    message_id: Optional[str] = None


class BatchChatRequest(BaseModel):
    query: str
    doc_filters: Optional[List[str]] = None
    documents: Optional[List[str]] = None
    mode: Optional[str] = "fast"


class ChatHistorySyncRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    session_id: Optional[str] = None
    thread_id: Optional[str] = None
    title: Optional[str] = None
    messages: List[Dict[str, Any]] = []
    attached_docs: Optional[List[str]] = None
    selectedSourceIds: Optional[List[str]] = None
    sources: Optional[List[Any]] = None
    username: Optional[str] = None
    is_saved: Optional[bool] = None


class VisualEvidencePage(BaseModel):
    model_config = ConfigDict(extra="allow")

    pdf_filename: str
    page: int = 1
    page_image_path: Optional[str] = None
    page_image_url: Optional[str] = None
    chunk_id: Optional[str] = None
    has_visual_elements: bool = False


class ChatResponse(BaseModel):
    model_config = ConfigDict(extra="allow")

    status: str = "SUCCESS"
    query: Optional[str] = None
    corrected_query: Optional[str] = None
    command: Optional[str] = None
    answer: str = ""
    reply: Optional[str] = None
    grounded_answer: Optional[str] = None
    thread_id: Optional[str] = None
    session_id: Optional[str] = None
    citations: List[Dict[str, Any]] = []
    suggestions: List[str] = []
    sources: List[str] = []
    follow_up_inquiries: List[str] = []
    verified_claims: List[Dict[str, Any]] = []
    subgraph: Dict[str, Any] = {"nodes": [], "edges": []}
    top_chunks: List[Dict[str, Any]] = []
    quality_gate_decision: str = "accept"
    quality_gate_report: Optional[Dict[str, Any]] = None
    stage_ledger: Optional[Dict[str, Any]] = None
    synthesis_metadata: Optional[Dict[str, Any]] = None
    multimodal_active: bool = False
    reranker_mode_used: str = "text"
    reranker_model_used: Optional[str] = None
    vl_escalation_reason: Optional[str] = None
    visual_evidence_pages: List[VisualEvidencePage] = []
    selected_tools: List[str] = []
    decomposed_queries: List[str] = []
    traceability_score: float = 0.95
    execution_time: float = 0.0
    latency_sec: float = 0.0
    durationSec: float = 0.0
    mode_used: str = "fast"
    pipeline_info: Optional[Dict[str, Any]] = None
    storage_used: Optional[str] = None
    llm_provider: Optional[str] = None
    llm_model: Optional[str] = None
    encoder_model: Optional[str] = None
    reranker_model: Optional[str] = None
    nli_verifier_model: Optional[str] = None
    persisted: bool = True
    saved: bool = True
    persistence_status: str = "saved"
    persistence_error: Optional[str] = None

