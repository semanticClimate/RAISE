"""
RAISE Reasoning Memory Store (Inspired by Google ReasoningBank 2026)
Records verified retrieval trajectories, entity alias resolutions, and verification failure patterns.
Guides future query planning without overriding ground-truth source evidence.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class ReasoningTrajectory:
    trajectory_id: str
    query_pattern: str
    successful_tools: List[str]
    resolved_entities: Dict[str, str]
    key_metrics: List[str] = field(default_factory=list)
    confidence_score: float = 0.0
    verification_passed: bool = True
    notes: str = ""
    domain_archetype: str = "general_report"
    cue: str = ""
    lesson: str = ""
    evidence: str = ""
    adopted_profile_diff: Dict[str, Any] = field(default_factory=dict)

    @property
    def metrics(self) -> List[str]:
        """Backward-compatible alias for key_metrics."""
        return self.key_metrics

    @metrics.setter
    def metrics(self, value: List[str]):
        self.key_metrics = value

    def has_experience(self) -> bool:
        """Return True when this trajectory encodes a concrete reusable cue/lesson/diff."""
        return bool(self.lesson.strip() or self.cue.strip() or self.adopted_profile_diff)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["metrics"] = self.key_metrics
        return d

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "ReasoningTrajectory":
        metrics = data.get("metrics") or data.get("key_metrics") or []
        return cls(
            trajectory_id=data.get("trajectory_id", "traj_0001"),
            query_pattern=data.get("query_pattern", data.get("query", "")),
            successful_tools=data.get("successful_tools", data.get("tools_used", [])),
            resolved_entities=data.get("resolved_entities", {}),
            key_metrics=metrics,
            confidence_score=data.get("confidence_score", data.get("confidence", 0.0)),
            verification_passed=data.get("verification_passed", data.get("passed", True)),
            notes=data.get("notes", ""),
            domain_archetype=str(data.get("domain_archetype") or "general_report"),
            cue=str(data.get("cue") or ""),
            lesson=str(data.get("lesson") or ""),
            evidence=str(data.get("evidence") or ""),
            adopted_profile_diff=dict(data.get("adopted_profile_diff") or {}),
        )


GENERIC_DOCUMENT_ARCHETYPES: tuple[str, ...] = (
    "financial_audit",
    "tabular_roster",
    "scanned_ocr_report",
    "research_compendium",
    "general_report",
)


def classify_document_archetype(
    docs_or_chunks: Optional[List[Any]] = None,
    query: str = "",
) -> str:
    """
    Classify active reports/chunks into a generic structural document archetype
    strictly independent of any institution name.
    """
    parts: List[str] = [str(query or "")]
    for item in docs_or_chunks or []:
        if isinstance(item, dict):
            parts.append(str(item.get("text") or item.get("plain_text") or ""))
            parts.append(str(item.get("heading") or ""))
            parts.append(str(item.get("pdf_filename") or ""))
        else:
            parts.append(str(item))
    corpus = " ".join(parts).lower()

    if any(k in corpus for k in ("ocr", "scanned", "image_page", "handwritten", "facsimile")):
        return "scanned_ocr_report"
    if any(k in corpus for k in ("balance sheet", "auditor", "audit", "expenditure", "receipts and payments", "crore", "lakh", "budget", "revenue", "deficit")):
        return "financial_audit"
    if any(k in corpus for k in ("sl. no", "serial", "roster", "enrolled", "fellows list", "awardees", "| name |", "total count")):
        return "tabular_roster"
    if any(k in corpus for k in ("patent", "publication", "grant", "research", "fellowship", "conference", "scientific", "annual report")):
        return "research_compendium"
    return "general_report"


class ReasoningMemory:
    """
    In-memory and file-persisted store for agent reasoning patterns.
    """

    def __init__(self, storage_path: Optional[Path | str] = None):
        if storage_path:
            self.storage_path = Path(storage_path).resolve()
        else:
            self.storage_path = (Path(__file__).resolve().parent.parent / ".runtime" / "reasoning_memory.json").resolve()
        self.trajectories: List[ReasoningTrajectory] = []
        self._load()

    def _load(self):
        if self.storage_path.exists():
            try:
                data = json.loads(self.storage_path.read_text(encoding="utf-8"))
                self.trajectories = [ReasoningTrajectory.from_dict(t) if isinstance(t, dict) else t for t in data]
            except Exception:
                self.trajectories = []


    def record_trajectory(
        self,
        query: str,
        tools_used: List[str],
        resolved_entities: Dict[str, str],
        metrics: List[str],
        confidence: float,
        passed: bool,
        notes: str = "",
        *,
        domain_archetype: str = "general_report",
        cue: str = "",
        lesson: str = "",
        evidence: str = "",
        adopted_profile_diff: Optional[Dict[str, Any]] = None,
    ) -> ReasoningTrajectory:
        """
        Save a completed reasoning trajectory and structured archetype experience to memory.
        """
        traj_id = f"traj_{len(self.trajectories)+1:04d}"
        arch = domain_archetype if domain_archetype in GENERIC_DOCUMENT_ARCHETYPES else "general_report"
        traj = ReasoningTrajectory(
            trajectory_id=traj_id,
            query_pattern=query,
            successful_tools=tools_used,
            resolved_entities=resolved_entities,
            key_metrics=metrics,
            confidence_score=confidence,
            verification_passed=passed,
            notes=notes,
            domain_archetype=arch,
            cue=cue,
            lesson=lesson,
            evidence=evidence,
            adopted_profile_diff=dict(adopted_profile_diff or {}),
        )
        self.trajectories.append(traj)
        self._save()
        return traj

    def has_experience(self, domain_archetype: Optional[str] = None) -> bool:
        """Return True if validated archetype lessons exist (overall or for a given archetype)."""
        for t in self.trajectories:
            if not t.verification_passed or not t.has_experience():
                continue
            if domain_archetype is None or t.domain_archetype == domain_archetype:
                return True
        return False

    def get_experience_lessons(
        self,
        domain_archetype: str,
        query: str = "",
        limit: int = 3,
    ) -> List[Dict[str, Any]]:
        """Retrieve top verified, non-refusal experience lessons and profile diffs grouped by archetype."""
        q_tokens = set(re.findall(r"\b[a-zA-Z0-9_]{3,}\b", (query or "").lower()))
        matches: List[tuple[float, ReasoningTrajectory]] = []
        blocked_notes = (
            "outside this scope",
            "refusal",
            "abstain",
            "unable to verify",
            "do not contain information",
            "do not report",
            "insufficient evidence",
        )
        for idx, t in enumerate(reversed(self.trajectories)):
            if not t.verification_passed or not t.has_experience():
                continue
            conf = float(t.confidence_score or 0.0)
            if conf < 0.70:
                continue
            note_blob = f"{t.notes} {t.evidence}".lower()
            if any(b in note_blob for b in blocked_notes):
                continue
            if t.domain_archetype != domain_archetype and domain_archetype != "general_report":
                continue
            text_blob = f"{t.cue} {t.lesson} {t.query_pattern}".lower()
            t_tokens = set(re.findall(r"\b[a-zA-Z0-9_]{3,}\b", text_blob))
            overlap = len(q_tokens.intersection(t_tokens)) if q_tokens else 0
            recency_bonus = max(0.0, 0.05 - 0.005 * idx)
            score = conf + 0.1 * overlap + recency_bonus
            matches.append((score, t))

        matches.sort(key=lambda row: row[0], reverse=True)
        out: List[Dict[str, Any]] = []
        for _, traj in matches[: max(1, limit)]:
            out.append({
                "trajectory_id": traj.trajectory_id,
                "domain_archetype": traj.domain_archetype,
                "cue": traj.cue,
                "lesson": traj.lesson,
                "evidence": traj.evidence,
                "adopted_profile_diff": traj.adopted_profile_diff,
                "confidence_score": traj.confidence_score,
            })
        return out

    def find_similar_strategy(self, query: str) -> Optional[ReasoningTrajectory]:
        """
        Lookup past verified trajectory with meaningful semantic overlap,
        excluding conversational stop words and trivial pronouns.
        """
        stop_words = {"what", "is", "my", "the", "a", "an", "and", "or", "tell", "me", "who", "am", "i", "are", "you", "user", "using", "now", "to", "for", "in", "of", "on", "about"}
        q_words = set(w.lower() for w in re.findall(r"\b[a-zA-Z0-9_]{3,}\b", query) if w.lower() not in stop_words)
        
        if not q_words:
            return None

        best_match = None
        best_score = 0

        for t in reversed(self.trajectories):
            # Only recall trajectories that passed verification and have positive confidence
            if not t.verification_passed or t.confidence_score <= 0.0:
                continue
            # Never recall trajectories that recorded out-of-scope refusals
            if "outside this scope" in t.notes.lower() or "refusal" in t.notes.lower():
                continue

            t_words = set(w.lower() for w in re.findall(r"\b[a-zA-Z0-9_]{3,}\b", t.query_pattern) if w.lower() not in stop_words)
            if not t_words:
                continue
                
            intersection = len(q_words.intersection(t_words))
            if intersection >= 2 and intersection > best_score:
                # Prevent trajectory lock-in on follow-ups asking for specific names/details when prior trajectory did not
                is_drilldown = any(w in q_words for w in ["names", "name", "list", "who", "members", "personnel", "invitees"]) and not any(w in t_words for w in ["names", "name", "list", "who", "members", "personnel", "invitees"])
                if not is_drilldown:
                    best_score = intersection
                    best_match = t

        return best_match

    def clear(self):
        """Clears all stored trajectories in memory and on disk."""
        self.trajectories = []
        if self.storage_path.exists():
            try:
                self.storage_path.unlink()
            except Exception:
                try:
                    self.storage_path.write_text("[]", encoding="utf-8")
                except Exception:
                    pass

    def remove_document_trajectories(self, doc_id_or_name: str) -> int:
        """Removes trajectories that referenced a specific document or filename."""
        clean_target = doc_id_or_name.lower()
        initial_len = len(self.trajectories)
        self.trajectories = [
            t for t in self.trajectories
            if clean_target not in t.query_pattern.lower() and clean_target not in t.notes.lower()
        ]
        self._save()
        return initial_len - len(self.trajectories)

    def _save(self):
        try:
            self.storage_path.parent.mkdir(parents=True, exist_ok=True)
            self.storage_path.write_text(
                json.dumps([t.to_dict() for t in self.trajectories], indent=2),
                encoding="utf-8",
            )
        except Exception:
            pass
