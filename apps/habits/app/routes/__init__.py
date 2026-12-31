from __future__ import annotations

from app.routes import experiments, logs_pulses, profile_facets, reminders, reports, tags_meds
from app.routes.advisor import register_focus_advisor_routes

ALL_ROUTERS = (
    profile_facets.router,
    logs_pulses.router,
    tags_meds.router,
    experiments.router,
    reminders.router,
    reports.router,
)

__all__ = ["ALL_ROUTERS", "register_focus_advisor_routes"]
