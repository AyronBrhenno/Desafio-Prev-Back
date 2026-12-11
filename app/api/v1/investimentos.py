"""Ranking bancário e atualização dos dados do Banco Central."""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import exigir
from app.core.database import get_db
from app.security.contexto import Ator
from app.security.rbac import P
from app.services import auditoria, robo_bancos

router = APIRouter(prefix="/investimentos", tags=["Investimentos — Banco Central Robô"])


@router.get("/bancos", summary="Último ranking de solidez bancária (IF.data/BCB) e situação da execução do robô")
def ranking_bancos(_: Ator = Depends(exigir(P.DASHBOARD_VER))):
    return {"ranking": robo_bancos.ultimo(), "execucao": robo_bancos.estado()}


@router.post("/bancos/atualizar", status_code=202, summary="Dispara o robô em segundo plano (consulta o Banco Central)")
def atualizar_bancos(ator: Ator = Depends(exigir(P.DASHBOARD_VER)), db: Session = Depends(get_db)):
    iniciou, execucao = robo_bancos.iniciar()
    if iniciou:
        auditoria.registrar(db, "investimentos.robo_bancos", "ranking_bancos", None, usuario_id=ator.usuario_id,
                            perfil=",".join(ator.perfis), detalhes={"acao": "execucao_manual"})
        db.commit()
    return {"iniciado": iniciou, "execucao": execucao}
