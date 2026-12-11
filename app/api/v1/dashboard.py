"""Indicadores, tabelas e exportações do painel."""

from __future__ import annotations

import csv
import io
from datetime import date

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.orm import Session

from app.api.deps import exigir
from app.core.database import get_db
from app.core.errors import ErroAplicacao
from app.security.contexto import Ator
from app.security.rbac import P
from app.services import auditoria, dashboard

router = APIRouter(prefix="/dashboard", tags=["Dashboard"])


def _filtros(inicio: date | None = None, fim: date | None = None, categoria: str | None = Query(default=None, pattern=r"^[A-Z0-9,]+$"),
             situacao: str | None = Query(default=None, pattern=r"^[A-Z_,]+$")) -> dashboard.Filtros:
    if inicio and fim and inicio > fim:
        raise ErroAplicacao("Data inicial posterior à final.")
    return dashboard.Filtros(inicio, fim, categoria, situacao)


@router.get("/indicadores", summary="Indicadores principais + fórmulas e denominadores")
def indicadores(f: dashboard.Filtros = Depends(_filtros), _: Ator = Depends(exigir(P.DASHBOARD_VER)), db: Session = Depends(get_db)):
    d = dashboard.calcular(db, f)
    return {"indicadores": d["indicadores"], "metadados": d["metadados"], "filtros": d["filtros"]}


@router.get("/series", summary="Séries dos 5 gráficos")
def series(f: dashboard.Filtros = Depends(_filtros), _: Ator = Depends(exigir(P.DASHBOARD_VER)), db: Session = Depends(get_db)):
    return dashboard.calcular(db, f)["series"]


@router.get("/tabelas", summary="As 5 tabelas do dashboard")
def tabelas(f: dashboard.Filtros = Depends(_filtros), _: Ator = Depends(exigir(P.DASHBOARD_VER)), db: Session = Depends(get_db)):
    return dashboard.calcular(db, f)["tabelas"]


@router.get("/exportar", summary="Exporta indicadores e tabelas (CSV ou XLSX)")
def exportar(formato: str = Query(default="csv", pattern="^(csv|xlsx)$"), f: dashboard.Filtros = Depends(_filtros),
             ator: Ator = Depends(exigir(P.DASHBOARD_VER)), db: Session = Depends(get_db)):
    d = dashboard.calcular(db, f)
    auditoria.registrar(db, "dashboard.exportado", "dashboard", None, usuario_id=ator.usuario_id, detalhes={"formato": formato, "filtros": f.to_dict()})
    db.commit()
    blocos = {"indicadores": [{"indicador": k, "valor": v, "formula": dashboard.FORMULAS.get(k)} for k, v in d["indicadores"].items()]}
    blocos.update(d["tabelas"])
    if formato == "csv":
        buf = io.StringIO()
        w = csv.writer(buf, delimiter=";")
        for nome, linhas in blocos.items():
            w.writerow([f"# {nome}"])
            if linhas:
                w.writerow(linhas[0].keys())
                for linha in linhas:
                    w.writerow(linha.values())
            w.writerow([])
        return Response(buf.getvalue().encode("utf-8-sig"), media_type="text/csv",
                        headers={"Content-Disposition": 'attachment; filename="mtprev_indicadores.csv"'})
    import pandas as pd

    out = io.BytesIO()
    with pd.ExcelWriter(out, engine="openpyxl") as xw:
        for nome, linhas in blocos.items():
            pd.DataFrame(linhas or [{"info": "sem dados"}]).to_excel(xw, sheet_name=nome[:31], index=False)
    return Response(out.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": 'attachment; filename="mtprev_indicadores.xlsx"'})
