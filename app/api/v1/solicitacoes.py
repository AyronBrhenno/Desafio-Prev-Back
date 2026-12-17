from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, File, Form, Header, Query, Response, UploadFile
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import ator_atual, exigir
from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import ArquivoInvalido, Conflito, ErroAplicacao, NaoEncontrado
from app.domain.estados import (
    PERMITE_COMPLEMENTACAO,
    PERMITE_CORRIGIR_DADOS,
    PERMITE_REPROCESSAR,
    ROTULOS,
    Situacao,
)
from app.models.gestao import RelatorioGerencial
from app.models.operacional import (
    DadoExtraido,
    Pendencia,
    Solicitacao,
    SolicitacaoDocumento,
    Verificacao,
)
from app.models.revisao import MinutaIndividual, RespostaAprovada
from app.repositories import solicitacoes as repo
from app.schemas.comum import Pagina
from app.schemas.revisoes import CorrecaoDadoIn
from app.schemas.solicitacoes import (
    AnexoResultado,
    CriacaoOut,
    DocumentoOut,
    HistoricoOut,
    PendenciaOut,
    RespostaPublicaOut,
    SolicitacaoDetalhe,
    SolicitacaoResumo,
)
from app.security.contexto import Ator
from app.security.rbac import P
from app.services import atendimento, auditoria, storage
from app.services import revisao_individual as rev
from app.services import solicitacoes as svc
from app.workers import fila

router = APIRouter(prefix="/solicitacoes", tags=["Solicitações"])
MAX_ARQUIVOS = 10


def _resumo(db: Session, s: Solicitacao, ator: Ator) -> SolicitacaoResumo:
    pend = db.scalar(select(func.count()).where(Pendencia.solicitacao_id == s.id, Pendencia.situacao == "aberta")) or 0
    interno = not ator.tem(P.SOLICITACAO_LER_PROPRIA) or ator.tem(P.SOLICITACAO_LER_ATRIBUIDA) or ator.tem(P.SOLICITACAO_LER_TODAS)
    return SolicitacaoResumo(id=s.id, protocolo=s.protocolo, categoria=s.categoria, servico_nome=s.servico.nome, situacao=s.situacao,
                             situacao_rotulo=ROTULOS[Situacao(s.situacao)], criado_em=s.criado_em, atualizado_em=s.atualizado_em,
                             responsavel_nome=s.responsavel.nome if (s.responsavel and interno) else None,
                             solicitante_nome=s.solicitante.nome if interno else None, pendencias_abertas=pend)


def _detalhe(db: Session, s: Solicitacao, ator: Ator) -> SolicitacaoDetalhe:
    r = _resumo(db, s, ator)
    cidadao = s.solicitante_id == ator.usuario_id
    pend = db.scalars(select(Pendencia).where(Pendencia.solicitacao_id == s.id).order_by(Pendencia.criado_em)).all()
    if cidadao and not ator.tem(P.MINUTA_LER):
        pend = [p for p in pend if p.visivel_cidadao]
    resposta = db.scalar(select(RespostaAprovada.id).where(RespostaAprovada.solicitacao_id == s.id, RespostaAprovada.invalidada_em.is_(None)))
    removiveis = svc.anexos_removiveis(db, ator, s)
    documentos = [DocumentoOut.model_validate(d).model_copy(update={"pode_remover": d.id in removiveis}) for d in s.documentos]
    return SolicitacaoDetalhe(**r.model_dump(), descricao=s.descricao, dados_informados=s.dados_informados or {},
                              documentos=documentos, pendencias=[PendenciaOut.model_validate(p) for p in pend],
                              pode_complementar=cidadao and s.situacao in {x.value for x in PERMITE_COMPLEMENTACAO},
                              resposta_disponivel=bool(resposta) and s.situacao == Situacao.RESPONDIDA.value,
                              possivel_duplicata=bool(s.possivel_duplicata_de) and not cidadao,
                              categoria_sugerida=s.categoria_sugerida if not cidadao else None)


async def _ler(arquivos: list[UploadFile] | None) -> list[tuple[str, bytes]]:
    arquivos = [a for a in (arquivos or []) if a and a.filename]
    if len(arquivos) > MAX_ARQUIVOS:
        raise ErroAplicacao(f"Envie no máximo {MAX_ARQUIVOS} arquivos por vez.")
    limite = get_settings().upload_max_mb * 1024 * 1024
    saida = []
    for a in arquivos:
        conteudo = await a.read(limite + 1)
        if len(conteudo) > limite:
            raise ArquivoInvalido(f"'{a.filename}' excede o limite de {get_settings().upload_max_mb} MB.")
        saida.append((a.filename or "arquivo", conteudo))
    return saida


def _dados_json(dados: str | None) -> dict:
    if not dados:
        return {}
    try:
        v = json.loads(dados)
    except json.JSONDecodeError as e:
        raise ErroAplicacao("Campo 'dados' deve ser um JSON válido.") from e
    if not isinstance(v, dict):
        raise ErroAplicacao("Campo 'dados' deve ser um objeto JSON.")
    return v


@router.post("", response_model=CriacaoOut, status_code=201, summary="Registra solicitação com anexos (multipart)")
async def criar(servico: str = Form(..., pattern=r"^MTP0[1-5]$"), descricao: str = Form(..., max_length=5000),
                dados: str | None = Form(default=None), arquivos: list[UploadFile] | None = File(default=None),
                jornada_chat_id: uuid.UUID | None = Form(default=None),
                idempotency_key: str | None = Header(default=None, max_length=80),
                ator: Ator = Depends(exigir(P.SOLICITACAO_CRIAR)), db: Session = Depends(get_db)):
    conteudos = await _ler(arquivos)
    sol, anexos, criada = svc.criar(db, ator, servico, descricao, _dados_json(dados), conteudos, idempotency_key)
    tarefa = fila.enfileirar(db, "processar_solicitacao", sol.id, sol.id) if criada else None
    if criada and jornada_chat_id:
        auditoria.registrar(db, "chat.formulario_enviado", "solicitacao", sol.id, usuario_id=ator.usuario_id,
                            detalhes={"jornada": {"id": str(jornada_chat_id), "etapa": "enviado", "servico": servico}})
    db.commit()
    if tarefa:
        fila.despachar(tarefa.id)
        db.expire_all()
    sol = repo.obter(db, ator, sol.id)
    return CriacaoOut(solicitacao=_detalhe(db, sol, ator), anexos=[AnexoResultado(**a) for a in anexos], criada=criada)


@router.get("", response_model=Pagina[SolicitacaoResumo], summary="Lista solicitações visíveis ao usuário (paginada)")
def listar(situacao: str | None = None, categoria: str | None = None, busca: str | None = Query(default=None, max_length=100),
           inicio: date | None = None, fim: date | None = None, minhas: bool = False,
           ordenar: str = Query(default="-criado_em", pattern=r"^-?(criado_em|atualizado_em|protocolo|situacao)$"),
           pagina: int = Query(default=1, ge=1), tamanho: int = Query(default=20, ge=1, le=100),
           ator: Ator = Depends(ator_atual), db: Session = Depends(get_db)):
    itens, total = repo.listar(db, ator, situacao=situacao, categoria=categoria, busca=busca, inicio=inicio, fim=fim,
                               somente_minhas=minhas, ordenar=ordenar, pagina=pagina, tamanho=tamanho)
    return Pagina(itens=[_resumo(db, s, ator) for s in itens], total=total, pagina=pagina, tamanho=tamanho)


@router.get("/resumo-gestao", summary="Contadores do atendimento e das aprovações do gestor")
def resumo_gestao(_: Ator = Depends(exigir(P.SOLICITACAO_LER_TODAS)), db: Session = Depends(get_db)):
    contagens = dict(db.execute(select(Solicitacao.situacao, func.count()).group_by(Solicitacao.situacao)).all())
    relatorios = db.scalar(select(func.count()).select_from(RelatorioGerencial).where(
        RelatorioGerencial.situacao.in_(["aguardando_revisao", "em_correcao"]))) or 0
    return {"total": sum(contagens.values()), "por_situacao": contagens,
            "aguardando_aprovacao": contagens.get(Situacao.AGUARDANDO_REVISAO, 0), "relatorios_pendentes": relatorios,
            "em_correcao": contagens.get(Situacao.EM_CORRECAO, 0) + contagens.get(Situacao.REPROVADA, 0),
            "aguardando_cidadao": contagens.get(Situacao.AGUARDANDO_COMPLEMENTACAO, 0),
            "respondidas": contagens.get(Situacao.RESPONDIDA, 0)}


@router.get("/{solicitacao_id}", response_model=SolicitacaoDetalhe)
def detalhe(solicitacao_id: uuid.UUID, ator: Ator = Depends(ator_atual), db: Session = Depends(get_db)):
    return _detalhe(db, repo.obter(db, ator, solicitacao_id), ator)


@router.get("/{solicitacao_id}/historico", response_model=list[HistoricoOut])
def historico(solicitacao_id: uuid.UUID, ator: Ator = Depends(ator_atual), db: Session = Depends(get_db)):
    return svc.historico(db, ator, solicitacao_id)


@router.post("/{solicitacao_id}/documentos", response_model=list[AnexoResultado], status_code=201)
async def anexar(solicitacao_id: uuid.UUID, arquivos: list[UploadFile] = File(...), ator: Ator = Depends(ator_atual),
                 db: Session = Depends(get_db)):
    conteudos = await _ler(arquivos)
    sol = repo.obter(db, ator, solicitacao_id, para_atualizar=True)
    res = [svc.anexar(db, ator, sol, n, c, origem="complementacao") for n, c in conteudos]
    tarefa = None
    if sol.situacao == Situacao.AGUARDANDO_COMPLEMENTACAO.value and any(r["status"] == "recebido" for r in res):
        tarefa = fila.enfileirar(db, "reprocessar_complementacao", sol.id, uuid.uuid4())
    db.commit()
    if tarefa:
        fila.despachar(tarefa.id)
    return [AnexoResultado(**r) for r in res]


@router.delete("/{solicitacao_id}/documentos/{documento_id}", response_model=SolicitacaoDetalhe)
def remover_documento(solicitacao_id: uuid.UUID, documento_id: uuid.UUID,
                      ator: Ator = Depends(exigir(P.SOLICITACAO_COMPLEMENTAR)), db: Session = Depends(get_db)):
    sol = repo.obter(db, ator, solicitacao_id, para_atualizar=True)
    svc.remover_anexo(db, ator, sol, documento_id)
    tarefa = None
    if sol.situacao == Situacao.EM_PROCESSAMENTO:
        tarefa = fila.enfileirar(db, "reprocessar_complementacao", sol.id, documento_id)
    db.commit()
    if tarefa:
        fila.despachar(tarefa.id)
    db.expire_all()
    return _detalhe(db, repo.obter(db, ator, solicitacao_id), ator)


@router.post("/{solicitacao_id}/complementacoes", response_model=SolicitacaoDetalhe, status_code=201)
async def complementar(solicitacao_id: uuid.UUID, texto: str = Form(default="", max_length=5000), dados: str | None = Form(default=None),
                       arquivos: list[UploadFile] | None = File(default=None), ator: Ator = Depends(ator_atual),
                       db: Session = Depends(get_db)):
    conteudos = await _ler(arquivos)
    sol, _ = svc.complementar(db, ator, solicitacao_id, texto, _dados_json(dados), conteudos)
    tarefa = fila.enfileirar(db, "reprocessar_complementacao", sol.id, uuid.uuid4())
    db.commit()
    fila.despachar(tarefa.id)
    db.expire_all()
    return _detalhe(db, repo.obter(db, ator, solicitacao_id), ator)


@router.get("/{solicitacao_id}/resposta", response_model=RespostaPublicaOut, summary="Resposta aprovada (somente versão aprovada)")
def resposta(solicitacao_id: uuid.UUID, ator: Ator = Depends(ator_atual), db: Session = Depends(get_db)):
    r = rev.resposta_publica(db, ator, solicitacao_id)
    return RespostaPublicaOut(**r.conteudo_publico)


@router.get("/{solicitacao_id}/documentos/{documento_id}/arquivo", summary="Original do documento (pré-visualização)")
def arquivo(solicitacao_id: uuid.UUID, documento_id: uuid.UUID, ator: Ator = Depends(ator_atual), db: Session = Depends(get_db)):
    sol = repo.obter(db, ator, solicitacao_id)
    doc = db.scalar(select(SolicitacaoDocumento).where(SolicitacaoDocumento.id == documento_id,
                                                       SolicitacaoDocumento.solicitacao_id == sol.id))
    if doc is None or not doc.caminho_storage:
        raise NaoEncontrado("Documento não encontrado.")
    seguro = doc.mime_detectado if doc.formato in ("pdf", "imagem", "audio") else "application/octet-stream"
    auditoria.registrar(db, "documento.acessado", "documento", doc.id, usuario_id=ator.usuario_id, protocolo=sol.protocolo)
    db.commit()
    nome = doc.nome_original.encode("ascii", "ignore").decode() or "documento"
    return Response(storage.ler(doc.caminho_storage), media_type=seguro,
                    headers={"Content-Disposition": f'inline; filename="{nome}"', "X-Content-Type-Options": "nosniff",
                             "Content-Security-Policy": "sandbox", "Cache-Control": "no-store"})


# ----------------------------------------------------------------- operações do gestor
@router.get("/{solicitacao_id}/analise", summary="Dados internos: extrações, verificações, minutas, fontes")
def analise(solicitacao_id: uuid.UUID, ator: Ator = Depends(exigir(P.MINUTA_LER)), db: Session = Depends(get_db)):
    sol = repo.obter(db, ator, solicitacao_id)
    extraidos = db.execute(select(DadoExtraido, SolicitacaoDocumento.nome_original).outerjoin(SolicitacaoDocumento)
                           .where(DadoExtraido.solicitacao_id == sol.id).order_by(DadoExtraido.criado_em).limit(500)).all()
    verifs = db.scalars(select(Verificacao).where(Verificacao.solicitacao_id == sol.id).order_by(Verificacao.codigo)).all()
    minutas = db.scalars(select(MinutaIndividual).where(MinutaIndividual.solicitacao_id == sol.id).order_by(MinutaIndividual.versao)).all()
    from app.services.revisao_individual import minuta_vigente

    vig = minuta_vigente(db, sol.id)
    return {
        "solicitacao": _detalhe(db, sol, ator).model_dump(mode="json"),
        "acoes": atendimento.acoes_disponiveis(db, ator, sol, vig),
        "minuta_vigente": ({"id": str(vig.id), "versao": vig.versao, "situacao": vig.situacao, "hash_conteudo": vig.hash_conteudo}
                           if vig else None),
        "dados_extraidos": [{"id": str(d.id), "documento": nome, "tipo": d.tipo, "campo": d.campo, "valor": d.valor,
                             "valor_normalizado": d.valor_normalizado, "pagina": d.pagina, "linha": d.linha,
                             "trecho": (d.trecho or "")[:1500], "metodo": d.metodo, "corrigido": bool(d.corrigido_por_id),
                             "valor_original": d.valor_original} for d, nome in extraidos],
        "verificacoes": [{"codigo": v.codigo, "descricao": v.descricao, "resultado": v.resultado, "detalhe": v.detalhe,
                          "fonte": v.fonte} for v in verifs],
        "minutas": [{"id": str(m.id), "versao": m.versao, "situacao": m.situacao, "autoria": m.autoria, "modelo": m.modelo,
                     "versao_prompt": m.versao_prompt, "cobertura_evidencias": m.cobertura_evidencias, "hash_conteudo": m.hash_conteudo,
                     "minuta_texto": m.minuta_texto, "dicionario": m.dicionario, "criado_em": m.criado_em.isoformat(),
                     "revisoes": [{"decisao": r.decisao, "justificativa": r.justificativa, "versao": r.versao_minuta,
                                   "revisor_id": str(r.revisor_id), "criado_em": r.criado_em.isoformat()} for r in m.revisoes]}
                    for m in minutas],
    }


@router.patch("/{solicitacao_id}/dados-extraidos/{dado_id}", summary="Corrige dado extraído (preserva valor original)")
def corrigir_dado(solicitacao_id: uuid.UUID, dado_id: uuid.UUID, dados: CorrecaoDadoIn,
                  ator: Ator = Depends(exigir(P.DADOS_CORRIGIR)), db: Session = Depends(get_db)):
    sol = repo.obter(db, ator, solicitacao_id, para_atualizar=True)
    if sol.situacao not in PERMITE_CORRIGIR_DADOS:
        raise Conflito("Não é possível corrigir dados nesta situação. Retifique a resposta antes de alterar um pedido já respondido.")
    d = db.scalar(select(DadoExtraido).where(DadoExtraido.id == dado_id, DadoExtraido.solicitacao_id == sol.id))
    if d is None or d.tipo != "campo" or not d.campo:
        raise NaoEncontrado("Dado não encontrado.")
    d.valor_original = d.valor_original if d.valor_original is not None else d.valor
    d.valor, d.valor_normalizado = dados.valor, dados.valor
    d.corrigido_por_id, d.corrigido_em = ator.usuario_id, datetime.now(UTC)
    if sol.situacao == Situacao.AGUARDANDO_REVISAO:
        svc.transitar(db, sol, Situacao.EM_CORRECAO, "dados_corrigidos", "Dados corrigidos pelo gestor; aguardando nova análise.", ator)
    svc.registrar_historico(db, sol, "dado_corrigido", f"Dado '{d.campo}' corrigido pelo gestor.", ator, visivel=False)
    auditoria.registrar(db, "dado_extraido.corrigido", "dado_extraido", d.id, usuario_id=ator.usuario_id, protocolo=sol.protocolo,
                        detalhes={"campo": d.campo, "justificativa": dados.justificativa})
    db.commit()
    return {"id": str(d.id), "valor": d.valor, "valor_original": d.valor_original}


@router.post("/{solicitacao_id}/reprocessar", summary="Reprocessa (após reprovação, correção ou erro)")
def reprocessar(solicitacao_id: uuid.UUID, ator: Ator = Depends(exigir(P.SOLICITACAO_REPROCESSAR)), db: Session = Depends(get_db)):
    sol = repo.obter(db, ator, solicitacao_id)
    if sol.situacao not in PERMITE_REPROCESSAR:
        raise ErroAplicacao(f"Reprocessamento não permitido na situação {sol.situacao}.")
    tarefa = fila.enfileirar(db, "reprocessar_correcao", sol.id, uuid.uuid4())
    auditoria.registrar(db, "solicitacao.reprocessamento_solicitado", "solicitacao", sol.id, usuario_id=ator.usuario_id,
                        protocolo=sol.protocolo)
    db.commit()
    fila.despachar(tarefa.id)
    db.expire_all()
    return {"situacao": repo.obter(db, ator, solicitacao_id).situacao, "tarefa_id": str(tarefa.id)}


@router.post("/{solicitacao_id}/atribuir", summary="Define o gestor autenticado como responsável")
def atribuir(solicitacao_id: uuid.UUID, ator: Ator = Depends(exigir(P.SOLICITACAO_ATRIBUIR)), db: Session = Depends(get_db)):
    sol = svc.atribuir(db, ator, solicitacao_id, None)
    db.commit()
    return {"responsavel_id": str(sol.responsavel_id)}
