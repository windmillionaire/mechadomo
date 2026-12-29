from __future__ import annotations

from app.routes import advisor, experiments, logs_pulses, profile_facets, reports, tags_meds

ALL_ROUTERS = (
    profile_facets.router,
    logs_pulses.router,
    tags_meds.router,
    experiments.router,
    reports.router,
    advisor.router,
)

__all__ = ["ALL_ROUTERS"]
