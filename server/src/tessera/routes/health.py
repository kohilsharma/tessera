from datetime import UTC, datetime

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from tessera.db.session import get_session
from tessera.lib.encoding import JSONResponse
from tessera.lib.logging import log
from tessera.lib.routing import ExpressRoute

router = APIRouter(prefix="/api/v1", route_class=ExpressRoute)


@router.get("/health")
def health(session: Session = Depends(get_session)) -> JSONResponse:
    try:
        session.execute(text("SELECT 1"))
        db_ok = True
    except Exception:
        log("error", "health.database_failed", errorCode="database_unavailable", resultStatus=500)
        db_ok = False
    state = "ok" if db_ok else "error"
    return JSONResponse(
        {"status": state, "db": state, "timestamp": datetime.now(UTC)},
        status_code=200 if db_ok else 500,
    )
