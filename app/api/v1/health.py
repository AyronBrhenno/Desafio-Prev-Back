"""Verificações de saúde e prontidão."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_db

router = APIRouter(prefix="/health", tags=["Operação"])


@router.get("/live")
def live():
    return {"status": "ok"}


@router.get("/ready")
def ready(db: Session = Depends(get_db)):
    from fastapi.responses import JSONResponse

    checks = {}
    try:
        db.execute(text("SELECT 1"))
        checks["postgres"] = "ok"
        checks["pgvector"] = "ok" if db.scalar(text("SELECT count(*) FROM pg_extension WHERE extname='vector'")) else "ausente"
        checks["migracoes"] = db.scalar(text("SELECT version_num FROM operacional.alembic_version"))
    except Exception as e:
        checks["postgres"] = f"erro: {type(e).__name__}"
    try:
        import redis

        redis.Redis.from_url(get_settings().redis_url, socket_timeout=1).ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "indisponivel"
    ok = checks.get("postgres") == "ok" and checks.get("pgvector") == "ok"
    return JSONResponse(status_code=200 if ok else 503, content={"status": "ok" if ok else "degradado", "checks": checks})
