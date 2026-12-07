"""Response dashboard route: `GET /api/projects/{pid}/dashboard` (needs `view`). Per-engineer
numbers (`byInitials`, `byEngineer`, detail initials) only for PM, Admin and every firm
Principal (`can_see_people`). Error bodies carry codes only."""
from __future__ import annotations

from fastapi import Depends, FastAPI, Query

from backend.access import Access, allowed
from backend.api_deps import ProjectCtx, json_response, project_access
from backend.dashboard import DashboardService


def can_see_people(access: Access) -> bool:
    """PM / Admin (`manage_members`) and every firm Principal, assigned or not."""
    return allowed(access, "manage_members") or access.role in ("admin", "principal")


def add_dashboard_routes(app: FastAPI) -> None:
    @app.get("/api/projects/{pid}/dashboard")
    def dashboard(view: str | None = None, weeks: int = 26, detail: str = "0",
                  person: str | None = Query(None, max_length=64),
                  ctx: ProjectCtx = Depends(project_access("view"))):
        """The project's (or a saved view's) response dashboard. `person`: the project-scope
        Person column "Open RFIs per engineer" counts (default the first). 400
        `invalid_weeks`, `invalid_person_column` (unknown, archived, view-scope or not a
        Person column); 404 unknown or another user's private view."""
        rt = ctx.runtime
        service = rt.dashboard or DashboardService(rt.views)
        try:
            data = service.summary(view or None, ctx.user, weeks=weeks,
                                   detail=detail.lower() in ("1", "true", "yes"),
                                   can_see_people=can_see_people(ctx.access),
                                   person_column=person or None)
        except ValueError as e:
            if str(e) in ("invalid_weeks", "invalid_person_column"):
                return json_response({"error": str(e)}, 400)
            raise
        dur = float(data.get("durationMs") or 0.0)
        return json_response(data, headers={"Server-Timing": f"dashboard;dur={dur:.1f}"})
