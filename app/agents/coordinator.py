"""Coordinator (task 3.7): code that applies the gates, hands typed messages between the agents,
allows one revision, saves the shared record after each step and sets the draft state.

Raw question text lives only in memory inside `handle`; only the redacted text is stored, logged or sent
to a model. This module must not import `app.actions` (checked by a test).
"""
import json
import sqlite3
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone

from app.agents import orchestrator, rag, reviewer
from app.agents.fingerprint import fingerprint
from app.agents.llm import ModelClient
from app.agents.models import Draft, EvidenceItem, RouteDecision
from app.agents.render import render_reply
from app.agents.retrieval import KnowledgeIndex
from app.agents.tools import Tools
from app.guardrails import advice, pii, templates

ADVICE_LIKE = {"advice", "comparison", "performance"}


@dataclass
class Outcome:
    question_id: str
    status: str                  # drafted | flagged | refused | not_covered
    kind: str                    # answer | refusal | privacy | not_covered | out_of_scope | clarify | flagged
    text: str = ""               # the reply to show; empty when flagged
    url: str | None = None
    flags: list[str] = field(default_factory=list)
    routing_note: str = ""
    scheme_name: str | None = None      # scheme whose facts were used, for follow-up questions
    scheme_isin: str | None = None
    mentions: list[str] = field(default_factory=list)     # scheme names the question referred to
    draft_id: str | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Coordinator:
    def __init__(self, index: KnowledgeIndex, app_db: sqlite3.Connection, client: ModelClient):
        self.index, self.db, self.client = index, app_db, client

    # ---- saved state ----------------------------------------------------
    def _save(self, qid: str, state: dict, status: str | None = None, intent: str | None = None) -> None:
        sets, args = ["state_json = ?"], [json.dumps(state)]
        if status:
            sets.append("status = ?")
            args.append(status)
        if intent:
            sets.append("intent = ?")
            args.append(intent)
        self.db.execute(f"UPDATE questions SET {', '.join(sets)} WHERE question_id = ?", (*args, qid))
        self.db.commit()

    def _draft(self, qid: str, kind: str, text: str, *, source_id=None, last_updated=None, flags=None,
               note: str = "", evidence: list | None = None) -> str:
        draft_id = uuid.uuid4().hex
        version = self.db.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM drafts WHERE question_id = ?",
                                  (qid,)).fetchone()[0]
        self.db.execute("INSERT INTO drafts VALUES (?,?,?,?,?,?,?,?,?,?)",
                        (draft_id, qid, version, kind, text, source_id, last_updated,
                         json.dumps(flags or []), note, _now()))
        for item in evidence or []:
            self.db.execute("INSERT INTO claims VALUES (?,?,?,?,?,?,?)",
                            (uuid.uuid4().hex, "draft", draft_id, item.claim, source_id, None, item.quote))
        self.db.commit()
        return draft_id

    def _finish(self, qid, state, status, kind, reply: templates.Reply | None, flags, note, **extra) -> Outcome:
        text = reply.text if reply else ""
        draft_id = self._draft(qid, kind, text, flags=flags, note=note, **extra.pop("draft_args", {}))
        self._save(qid, state, status)
        if status != "refused" and kind != "out_of_scope":
            self._fingerprint(qid, state)
        return Outcome(qid, status, kind, text, reply.url if reply else None, flags, note,
                       draft_id=draft_id, mentions=state.get("route", {}).get("scheme_mentions", []), **extra)

    def _fingerprint(self, qid: str, state: dict) -> None:
        """So repeated questions can be counted. Never allowed to lose a question."""
        route = state.get("route")
        if not route:
            return
        (question,) = self.db.execute("SELECT redacted_text FROM questions WHERE question_id = ?", (qid,)).fetchone()
        try:
            key = fingerprint(self.index, route["intent"], question, isin=state.get("scheme_isin"),
                              fields=route["fields"])
        except Exception:
            return
        self.db.execute("UPDATE questions SET fingerprint = ? WHERE question_id = ?", (key, qid))
        self.db.commit()

    def _from_explainer(self, qid: str, question: str, decision: RouteDecision, state: dict) -> Outcome | None:
        """Reply from an approved explainer, if one matches and passes review. None means: search as usual."""
        if decision.intent not in ("concept", "process_help") or decision.scheme_mentions:
            return None
        tools = Tools(self.index, self.db)
        found = tools.find_explainer(question)
        if not found["found"]:
            return None
        draft = Draft(status="answered", sentences=[found["text"]], source_id=found["source_id"],
                      evidence=[EvidenceItem(claim=found["text"], quote=q) for q in found["quotes"][:6]])
        result = reviewer.review(self.client, tools, question, draft)
        state["explainer"] = {"id": found["explainer_id"], "passed": result.passed}
        state["steps"].append("explainer")
        if not result.passed:
            return None
        url, fetched_on = tools.source_info(draft.source_id)             # type: ignore[arg-type]
        note = f"{decision.routing_note}; used explainer {found['explainer_id']}".lstrip("; ")
        return self._finish(qid, state, "drafted", "answer", render_reply(draft.sentences, url, fetched_on), [], note,
                            draft_args={"source_id": draft.source_id, "last_updated": fetched_on,
                                        "evidence": draft.evidence})

    # ---- the loop -------------------------------------------------------
    def handle(self, raw_text: str, *, conversation_id: str | None = None,
               last_scheme: str | None = None) -> Outcome:
        found = pii.redact(raw_text)                      # the gate runs before anything is stored
        question = found.text
        qid = uuid.uuid4().hex
        self.db.execute("INSERT INTO questions (question_id, conversation_id, redacted_text, received_at, status)"
                        " VALUES (?,?,?,?, 'new')", (qid, conversation_id, question, _now()))
        self.db.commit()
        state: dict = {"steps": []}

        if found.found:                                   # no model call
            state["steps"].append("pii_gate")
            return self._finish(qid, state, "refused", "privacy", templates.privacy_notice(),
                                [f"pii:{t}" for t in found.types], "personal data removed; no model call")
        kind = advice.classify(question)
        if kind:                                          # no model call
            state["steps"].append("advice_gate")
            return self._finish(qid, state, "refused", "refusal", templates.refusal(kind),
                                [f"gate:{kind}"], f"{kind} pattern; no model call")
        try:
            return self._run_agents(qid, question, last_scheme, state)
        except Exception as exc:                          # a failed question is queued as flagged, never dropped
            state["steps"].append(f"error:{type(exc).__name__}")
            return self._finish(qid, state, "flagged", "flagged", None, [f"error:{type(exc).__name__}"],
                                "the agents could not finish; a person should answer")

    def _run_agents(self, qid: str, question: str, last_scheme: str | None, state: dict) -> Outcome:
        decision = orchestrator.route(self.client, question, last_scheme)
        state["route"] = decision.model_dump()
        state["steps"].append("orchestrator")
        self._save(qid, state, intent=decision.intent)
        note = decision.routing_note

        if decision.intent in ADVICE_LIKE:                # code, not the model, acts on the route
            return self._finish(qid, state, "refused", "refusal", templates.refusal(decision.intent),
                                [f"intent:{decision.intent}"], note)
        if decision.intent == "out_of_scope":
            return self._finish(qid, state, "not_covered", "out_of_scope", templates.out_of_scope(),
                                ["intent:out_of_scope"], note)
        if decision.route == "refuse":
            return self._finish(qid, state, "refused", "refusal", templates.refusal("advice"),
                                ["route:refuse"], note)
        if decision.route == "not_covered":
            return self._finish(qid, state, "not_covered", "not_covered", templates.not_covered([]), [], note)

        reused = self._from_explainer(qid, question, decision, state)
        if reused:
            return reused

        tools = Tools(self.index)
        draft: Draft | None = None
        feedback: str | None = None
        state["drafts"], state["verdicts"], state["revisions"] = [], [], 0
        for attempt in (0, 1):                            # the first draft, then one revision
            draft = rag.draft_answer(self.client, tools, question, decision, feedback=feedback, previous=draft)
            state["steps"].append(f"rag:{attempt}")
            state["drafts"].append({"status": draft.status, "sentences": draft.sentences,
                                    "source_id": draft.source_id})
            state["tool_log"] = tools.log
            state["scheme_isin"] = tools.facts_scheme[0] if tools.facts_scheme else None
            self._save(qid, state)
            if draft.status == "needs_clarification":
                return self._finish(qid, state, "drafted", "clarify", templates.clarify_scheme(tools.ambiguous),
                                    ["needs_clarification"], note)
            if draft.status == "not_covered":
                searched = list(dict.fromkeys(tools.searched))
                return self._finish(qid, state, "not_covered", "not_covered", templates.not_covered(searched),
                                    [], note)
            result = reviewer.review(self.client, tools, question, draft)
            state["verdicts"].append({"passed": result.passed, "problems": result.problems,
                                      "flags": result.flags, "reason": result.reason})
            state["steps"].append(f"review:{attempt}")
            self._save(qid, state)
            if result.passed:
                url, fetched_on = tools.source_info(draft.source_id)      # type: ignore[arg-type]
                reply = render_reply(draft.sentences, url, fetched_on)
                isin, name = tools.facts_scheme or (None, None)
                return self._finish(qid, state, "drafted", "answer", reply, [], note,
                                    scheme_name=name, scheme_isin=isin,
                                    draft_args={"source_id": draft.source_id, "last_updated": fetched_on,
                                                "evidence": draft.evidence})
            feedback = result.feedback()
            state["revisions"] = 1                       # one revision, then flagged
        # the revision also failed: flagged, with no suggested answer text
        flags = sorted(set(result.flags)) or ["review_failed"]
        isin, name = tools.facts_scheme or (None, None)   # still the scheme a follow-up question means
        return self._finish(qid, state, "flagged", "flagged", None, flags,
                            f"{note}; review failed twice: {result.feedback()}"[:500],
                            scheme_name=name, scheme_isin=isin)
