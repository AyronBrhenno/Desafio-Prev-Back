"""Emissão e revisão de relatórios gerenciais."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response
from sqlalchemy.orm import Session

from app.api.deps import exigir
from app.core.database import get_db
from app.core.errors import Conflito
from app.schemas.relatorios import RelatorioIn, RelatorioOut, RevisaoRelatorioIn
from app.security.contexto import Ator
from app.security.rbac import P
from app.services import auditoria, dashboard, relatorios

router = APIRouter(prefix="/relatorios", tags=["Relatórios gerenciais"])


@router.post("", response_model=RelatorioOut, status_code=201, summary="Gera minuta de relatório sob demanda (snapshot congelado)")
def criar_relatorio(dados: RelatorioIn, ator: Ator = Depends(exigir(P.RELATORIO_SOLICITAR)), db: Session = Depends(get_db)):
    r = relatorios.criar(db, ator, dashboard.Filtros(dados.inicio, dados.fim, dados.categoria, dados.situacao), dados.titulo)
    db.commit()
    return r


@router.get("", response_model=list[RelatorioOut])
def listar_relatorios(situacao: str | None = None, ator: Ator = Depends(exigir(P.RELATORIO_LER)), db: Session = Depends(get_db)):
    return relatorios.listar(db, ator, situacao)


@router.get("/{relatorio_id}")
def obter_relatorio(relatorio_id: uuid.UUID, ator: Ator = Depends(exigir(P.RELATORIO_LER)), db: Session = Depends(get_db)):
    r = relatorios.obter(db, ator, relatorio_id)
    return {"relatorio": RelatorioOut.model_validate(r).model_dump(mode="json"),
            "snapshot": {"id": str(r.snapshot.id), "hash": r.snapshot.hash, "versao_dados": r.snapshot.versao_dados,
                         "versao_formulas": r.snapshot.versao_formulas, "criado_em": r.snapshot.criado_em.isoformat(),
                         "dados": r.snapshot.dados},
            "revisoes": [{"decisao": x.decisao, "justificativa": x.justificativa, "versao": x.versao_relatorio,
                          "revisor_id": str(x.revisor_id), "criado_em": x.criado_em.isoformat()} for x in r.revisoes],
            "numeros_fora_do_snapshot": relatorios.validar_numeros(r.texto, r.snapshot.dados)}


@router.get("/{relatorio_id}/versoes", response_model=list[RelatorioOut], summary="Histórico de versões (comparação)")
def versoes_relatorio(relatorio_id: uuid.UUID, ator: Ator = Depends(exigir(P.RELATORIO_LER)), db: Session = Depends(get_db)):
    return relatorios.versoes(db, ator, relatorio_id)


@router.post("/{relatorio_id}/revisoes", response_model=RelatorioOut, summary="Editar, aprovar, reprovar ou solicitar correção")
def revisar_relatorio(relatorio_id: uuid.UUID, dados: RevisaoRelatorioIn, ator: Ator = Depends(exigir(P.RELATORIO_REVISAR)),
                      db: Session = Depends(get_db)):
    r = relatorios.revisar(db, ator, relatorio_id, dados.decisao, dados.justificativa, dados.versao, dados.texto_editado)
    db.commit()
    from app.services.telemetria import emitir
    emitir("HUMAN_REVIEW_APPROVED" if dados.decisao == "aprovar" else "HUMAN_REVIEW_REJECTED" if dados.decisao == "reprovar" else "DRAFT_GENERATED",
        {"relatorio_id": str(r.id), "versao": r.versao, "estado": r.situacao, "decisao": dados.decisao})
    return r


@router.get("/{relatorio_id}/download", summary="PDF do relatório aprovado")
def download(relatorio_id: uuid.UUID, ator: Ator = Depends(exigir(P.RELATORIO_LER)), db: Session = Depends(get_db)):
    r = relatorios.obter(db, ator, relatorio_id)
    if r.situacao != "aprovado":
        raise Conflito("Somente relatórios aprovados podem ser baixados.")
    pdf = relatorios.gerar_pdf(r)
    auditoria.registrar(db, "relatorio.download", "relatorio", r.id, usuario_id=ator.usuario_id, versao_artefato=r.versao)
    db.commit()
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="relatorio_v{r.versao}.pdf"'})
