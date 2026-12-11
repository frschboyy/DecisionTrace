"""FastAPI application. Route handlers only validate input and delegate to
services; no Cypher lives here, and no endpoint executes arbitrary queries.

Run:  uvicorn backend.api.app:app --port 8000
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

import relate
from fastapi import APIRouter, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from backend.config import DB_PATH, ROOT
from backend.database.connection import Graph
from backend.database.migrate import upgrade
from backend.database.schema import ensure_schema
from backend.models import schemas as S
from backend.repositories.graph_repository import GraphRepository
from backend.seed.seed import is_seeded, seed_graph
from backend.services.explorer import ExplorerService
from backend.services.history import HistoryService
from backend.services.integrity import IntegrityService
from backend.services.review import ReviewError, ReviewService

FRONTEND_DIST = ROOT / "frontend" / "dist"


class Services:
    def __init__(self, graph: Graph):
        self.graph = graph
        self.repo = GraphRepository(graph)
        self.reviews = ReviewService(self.repo)
        self.explorer = ExplorerService(self.repo, self.reviews)
        self.history = HistoryService(self.repo)
        self.integrity = IntegrityService(self.repo)


def create_app(db_path=None) -> FastAPI:
    state: dict[str, Services] = {}

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        graph = Graph(db_path or DB_PATH)
        if not is_seeded(graph):
            seed_graph(graph)
        else:
            ensure_schema(graph)
            upgrade(graph)  # additive only; a no-op on current stores
        state["s"] = Services(graph)
        yield
        graph.close()

    app = FastAPI(title="DecisionTrace API", version="1.0.0", lifespan=lifespan)
    app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
                       allow_methods=["*"], allow_headers=["*"])
    api = APIRouter(prefix="/api")

    def s() -> Services:
        return state["s"]

    def read(fn):
        return s().graph.read(fn)  # one unit on the worker thread: no write lands mid-answer

    def found(value, what: str):
        if value is None:
            raise HTTPException(404, f"{what} not found")
        return value

    @api.get("/health")
    def health():
        report = read(s().integrity.report)
        return {"ok": True, "relate_version": relate.__version__, "store": str(s().graph.path), "counts": s().repo.counts(),
                "integrity": {k: report[k] for k in ("ok", "errors", "warnings", "summary")}}

    @api.get("/integrity")
    def integrity():
        """Read-only graph integrity report: cycles, double supersession, status/edge mismatches,
        orphaned proposals and missing or inconsistent timestamps. Nothing is repaired."""
        return s().integrity.report()

    @api.get("/overview")
    def overview():
        return read(s().explorer.overview)

    @api.get("/decisions", response_model=list[S.DecisionListItem])
    def list_decisions(q: Optional[str] = None, status: Optional[str] = None, component: Optional[str] = None,
                       needs_review: Optional[bool] = None):
        return read(lambda: s().explorer.list_decisions(q, status, component, needs_review))

    @api.get("/decisions/{decision_id}", response_model=S.DecisionDetail)
    def decision(decision_id: str):
        return found(read(lambda: s().explorer.decision_detail(decision_id)), f"Decision {decision_id}")

    @api.get("/decisions/{decision_id}/impact", response_model=S.Impact)
    def impact(decision_id: str):
        return found(read(lambda: s().explorer.impact(decision_id)), f"Decision {decision_id}")

    @api.get("/reassessment")
    def reassessment(decision_id: Optional[str] = Query(None, max_length=40)):
        return read(lambda: s().explorer.reassessment(decision_id))

    @api.get("/decisions/{decision_id}/graph", response_model=S.Neighbourhood)
    def graph(decision_id: str):
        return found(read(lambda: s().explorer.neighbourhood(decision_id)), f"Decision {decision_id}")

    @api.get("/decisions/{decision_id}/state", response_model=S.DecisionStateAsOf)
    def state_as_of(decision_id: str, as_of: str = Query(..., description="YYYY-MM-DD or ISO timestamp")):
        found(s().repo.get_decision(decision_id), f"Decision {decision_id}")
        try:
            return s().history.decision_state(decision_id, as_of)
        except ValueError:
            raise HTTPException(422, "as_of must be YYYY-MM-DD or an ISO-8601 timestamp")

    @api.post("/decisions/{decision_id}/review", response_model=S.ReviewActionResult)
    def review_action(decision_id: str, body: S.ReviewActionRequest):
        try:
            return s().reviews.apply_action(decision_id, body.action, body.actor, body.reason, body.acknowledge_evidence)
        except ReviewError as err:
            raise HTTPException(err.status, str(err))

    @api.post("/decisions/{decision_id}/evidence/{evidence_id}/acknowledge", response_model=S.ReviewActionResult)
    def acknowledge(decision_id: str, evidence_id: str, body: S.AcknowledgeRequest):
        try:
            return s().reviews.acknowledge(decision_id, evidence_id, body.actor, body.reason)
        except ReviewError as err:
            raise HTTPException(err.status, str(err))

    @api.post("/decisions/{decision_id}/stewardship", response_model=S.ReviewActionResult)
    def stewardship(decision_id: str, body: S.StewardshipRequest):
        changes = {}
        if "owner" in body.model_fields_set:
            if body.owner is None:
                raise HTTPException(422, "owner cannot be cleared; set a new owner instead")
            changes["owner"] = body.owner
        if "next_review_at" in body.model_fields_set:
            changes["next_review_at"] = body.next_review_at and f"{body.next_review_at.isoformat()}T00:00:00Z"
        if not changes:
            raise HTTPException(422, "send owner and/or next_review_at")
        try:
            return s().reviews.update_stewardship(decision_id, body.actor, body.reason, changes)
        except ReviewError as err:
            raise HTTPException(err.status, str(err))

    @api.post("/evidence/{evidence_id}/supersede")
    def supersede_evidence(evidence_id: str, body: S.SupersedeEvidenceRequest):
        try:
            return s().reviews.supersede_evidence(evidence_id, body.actor, body.reason, body.replacement_id)
        except ReviewError as err:
            raise HTTPException(err.status, str(err))

    @api.post("/evidence/{evidence_id}/retract-supersession")
    def retract_supersession(evidence_id: str, body: S.RetractSupersessionRequest):
        try:
            return s().reviews.retract_evidence_supersession(evidence_id, body.actor, body.reason)
        except ReviewError as err:
            raise HTTPException(err.status, str(err))

    @api.get("/evidence/{evidence_id}/replacement-candidates")
    def replacement_candidates(evidence_id: str):
        return found(s().reviews.replacement_candidates(evidence_id), f"Evidence {evidence_id}")

    @api.get("/nodes/{node_id}", response_model=S.NodeDetail)
    def node(node_id: str):
        return found(s().explorer.node(node_id), f"Entity {node_id}")

    @api.get("/evidence/{evidence_id}")
    def evidence(evidence_id: str):
        return found(s().explorer.evidence(evidence_id), f"Evidence {evidence_id}")

    @api.get("/sources")
    def sources():
        return s().explorer.sources()

    @api.get("/sources/{source_id}", response_model=S.SourceDetail)
    def source(source_id: str):
        return found(s().explorer.source(source_id), f"Source {source_id}")

    @api.get("/reviews")
    def reviews():
        return read(s().reviews.items)

    @api.get("/history", response_model=S.Timeline)
    def history(as_of: Optional[str] = None):
        try:
            return read(lambda: s().history.timeline(as_of))
        except ValueError:
            raise HTTPException(422, "as_of must be YYYY-MM-DD or an ISO-8601 timestamp")

    @api.get("/search", response_model=list[S.SearchHit])
    def search(q: str = Query("", max_length=100)):
        return s().explorer.search(q)

    app.include_router(api)

    # Serve the built frontend (npm run build) so the whole app runs on one port.
    if (FRONTEND_DIST / "index.html").is_file():
        root = FRONTEND_DIST.resolve()

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path == "api" or path.startswith("api/"):
                raise HTTPException(404, "Not found")
            file = (root / path).resolve()
            if path and file.is_relative_to(root) and file.is_file():
                return FileResponse(file)
            return FileResponse(root / "index.html")  # client-side routes

    return app


app = create_app()
