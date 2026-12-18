"""DQ dashboard: runs, lumi blocks, scores, histograms vs reference, Rucio state,
manual approve / reject, and an operations view. Server-rendered, no build step.

    uvicorn services.dashboard.app:app --host 0.0.0.0 --port 8080
"""

from __future__ import annotations

import functools
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.engine import Engine

from services.common import db
from services.common.catalog import CatalogError, CatalogSettings, RucioCatalog
from services.common.features import HISTOGRAMS, MLL_EDGES, OCC_ETA_BINS, OCC_PHI_BINS, PT_EDGES, SCALARS
from services.common.models import ModelStore, TrainedModel
from services.common.naming import dataset_name
from services.common.settings import Settings, configure_logging
from services.common.signoff import InvalidTransition, RunStatus, is_overdue
from services.signoff.controller import SignoffController

from . import svg

HERE = Path(__file__).parent


@dataclass
class Dashboard:
    engine: Engine
    catalog: RucioCatalog
    catalog_settings: CatalogSettings
    store: ModelStore
    pending_timeout: timedelta

    @property
    def controller(self) -> SignoffController:
        return SignoffController(self.engine, self.catalog, self.catalog_settings)

    def reference(self) -> TrainedModel | None:
        version = self.store.latest_version()
        return _load_model(self.store.directory, version) if version is not None else None

    def dataset_state(self, run: int) -> dict:
        """Rucio view of the run's dataset; never fails the page."""
        try:
            info = self.catalog.dataset_info(self.catalog_settings.scope, dataset_name(run))
        except CatalogError as exc:
            return {"available": False, "error": str(exc)}
        if info is None:
            return {"available": True, "exists": False}
        return {"available": True, "exists": True, "is_open": info.is_open, "n_files": len(info.files),
                "rules": [r.__dict__ for r in info.rules], "metadata": info.metadata,
                "did": f"{info.scope}:{info.name}"}


@functools.lru_cache(maxsize=4)
def _load_model(directory: Path, version: int) -> TrainedModel:
    return ModelStore(directory).load(version)


def create_app(dashboard: Dashboard | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        nonlocal dashboard
        if dashboard is None:
            s = Settings()
            engine = db.make_engine(s.database_url)
            db.create_schema(engine)
            dashboard = Dashboard(engine, s.make_catalog(), s.catalog_settings, ModelStore(s.model_dir),
                                  timedelta(minutes=s.pending_timeout_minutes))
        app.state.dashboard = dashboard
        yield

    app = FastAPI(title="Tier-0 DQ dashboard", lifespan=lifespan)
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")

    def d() -> Dashboard:
        return app.state.dashboard

    def runs_view() -> list[dict]:
        now = db.utcnow()
        with d().engine.connect() as conn:
            rows = db.list_runs(conn)
        for r in rows:
            r["overdue"] = is_overdue(r["status"], r["updated_at"], now, d().pending_timeout)
        return rows

    def run_view(run: int) -> dict:
        with d().engine.connect() as conn:
            row = db.get_run(conn, run)
            if row is None:
                raise HTTPException(404, f"unknown run {run}")
            blocks = db.run_blocks(conn, run)
            row |= db.run_block_counts(conn, run)
            decisions = db.run_decisions(conn, run)
        for b in blocks:
            b["latency_s"] = _seconds(b["received_at"], b["processed_at"])
            b.pop("features_json", None)
        return {"run": row, "blocks": blocks, "decisions": decisions, "dataset": d().dataset_state(run)}

    # ------------------------------------------------------------ HTML

    @app.get("/", response_class=HTMLResponse)
    def index(request: Request):
        return templates.TemplateResponse(request, "runs.html", {"runs": runs_view()})

    @app.get("/runs/{run}", response_class=HTMLResponse)
    def run_page(request: Request, run: int):
        view = run_view(run)
        ref = d().reference()
        return templates.TemplateResponse(request, "run.html", view | {
            "threshold": ref.threshold if ref else None,
            "can_decide": view["run"]["status"] == RunStatus.PENDING_MANUAL})

    @app.post("/runs/{run}/decision")
    def decide(run: int, action: str = Form(...), user: str = Form(...), comment: str = Form("")):
        if not user.strip():
            raise HTTPException(422, "user is required")
        try:
            d().controller.decide(run, action, user.strip(), comment.strip())
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except InvalidTransition as exc:
            raise HTTPException(409, str(exc)) from exc
        return RedirectResponse(f"/runs/{run}", status_code=303)

    @app.get("/runs/{run}/blocks/{lb}", response_class=HTMLResponse)
    def block_page(request: Request, run: int, lb: int):
        with d().engine.connect() as conn:
            block = db.get_block(conn, run, lb)
        if block is None:
            raise HTTPException(404, f"unknown block {run}/{lb}")
        ref = d().reference()
        features = block["features_json"] or {}
        reference = ref.reference_mean if ref else {}
        return templates.TemplateResponse(request, "block.html", {
            "block": block, "charts": _block_charts(features, reference) if features else [],
            "scalars": [(name, features.get(name), reference.get(name)) for name in SCALARS],
            "threshold": ref.threshold if ref else None})

    @app.get("/ops", response_class=HTMLResponse)
    def ops_page(request: Request):
        metrics, recent = ops_view()
        charts = [
            svg.line_chart({"reco CPU s / block": [b["reco_seconds"] or 0 for b in recent]},
                           title="Reconstruction CPU time per block", y_label="last processed blocks"),
            svg.line_chart({"latency s": [b["latency_s"] or 0 for b in recent]},
                           title="Latency: received -> processed", y_label="last processed blocks"),
        ]
        return templates.TemplateResponse(request, "ops.html", {"metrics": metrics, "charts": charts})

    def ops_view():
        with d().engine.connect() as conn:
            metrics = db.pipeline_metrics(conn)
            recent = db.recent_processed_blocks(conn)
        for b in recent:
            b["latency_s"] = _seconds(b["received_at"], b["processed_at"])
        return metrics, recent

    # ------------------------------------------------------------ JSON

    @app.get("/api/runs")
    def api_runs():
        return runs_view()

    @app.get("/api/runs/{run}")
    def api_run(run: int):
        return run_view(run)

    @app.get("/api/metrics")
    def api_metrics():
        metrics, recent = ops_view()
        return metrics | {"recent_blocks": recent}

    @app.get("/healthz")
    def healthz():
        return {"status": "ok"}

    return app


def _seconds(start, end) -> float | None:
    return (end - start).total_seconds() if start and end else None


def _block_charts(features: dict, reference: dict) -> list[str]:
    shape = (OCC_ETA_BINS, OCC_PHI_BINS)
    charts = []
    for group, label in (("occ_e", "electrons"), ("occ_mu", "muons")):
        charts.append(svg.heatmap(features[group], shape, title=f"{label}: eta x phi occupancy"))
        if reference.get(group):
            ratio = [(v / r if r else 1.0) for v, r in zip(features[group], reference[group], strict=True)]
            charts.append(svg.heatmap(ratio, shape, title=f"{label}: block / reference", diverging=True))
    axis = {
        "mll": ("dilepton mass, best SFOS pair", (f"{MLL_EDGES[0]:.0f} GeV", f"{MLL_EDGES[-1]:.0f} GeV")),
        "pt_e": ("electron pT (log bins)", (f"{PT_EDGES[0]:.0f} GeV", f"{PT_EDGES[-1]:.0f} GeV")),
        "pt_mu": ("muon pT (log bins)", (f"{PT_EDGES[0]:.0f} GeV", f"{PT_EDGES[-1]:.0f} GeV")),
        "multiplicity": ("leptons per event", ("0", "4+")),
    }
    for group in HISTOGRAMS:
        if group in axis:
            title, labels = axis[group]
            charts.append(svg.histogram(features[group], reference.get(group), title=title, x_labels=labels))
    return charts


configure_logging()
app = create_app()
