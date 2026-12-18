"""Revisão humana de minutas individuais e liberação da resposta (RF10).

Garantias por código + banco:
- só o GESTOR decide (RBAC), inclusive após editar, mediante nova aprovação explícita;
- a decisão referencia versão e hash vistos pelo revisor → conteúdo alterado depois não é aprovado;
- só versão aprovada gera RespostaAprovada (índice único: uma vigente por solicitação);
- qualquer edição posterior invalida a aprovação/resposta e exige nova revisão.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.ai import llm
from app.core.errors import Conflito, ErroAplicacao, NaoEncontrado, ServicoIndisponivel
from app.domain.dicionario import DadoVerificado, DicionarioResposta, Revisao, projetar_publica
from app.domain.estados import PERMITE_EDITAR_MINUTA, Situacao
from app.models.operacional import Solicitacao
from app.models.revisao import MinutaIndividual, RespostaAprovada, RevisaoIndividual
from app.repositories import solicitacoes as repo
from app.rules import catalogo
from app.security.contexto import Ator
from app.security.pii import mascarar_texto
from app.security.rbac import P
from app.services import atendimento, auditoria, notificacoes
from app.services import solicitacoes as svc

DECISOES = {"aprovar", "reprovar", "solicitar_correcao"}


def minuta_vigente(db: Session, solicitacao_id: uuid.UUID) -> MinutaIndividual | None:
    return db.scalar(select(MinutaIndividual).where(MinutaIndividual.solicitacao_id == solicitacao_id)
                     .order_by(MinutaIndividual.versao.desc()).limit(1))


def fila(db: Session, ator: Ator, situacao: str = "AGUARDANDO_REVISAO", pagina: int = 1, tamanho: int = 20):
    ator.exigir(P.MINUTA_LER)
    return repo.listar(db, ator, situacao=situacao, ordenar="atualizado_em", pagina=pagina, tamanho=tamanho)


def decidir(db: Session, ator: Ator, solicitacao_id: uuid.UUID, decisao: str, justificativa: str,
            versao: int, hash_conteudo: str) -> dict:
    ator.exigir(P.REVISAO_INDIVIDUAL_DECIDIR)
    if decisao not in DECISOES:
        raise ErroAplicacao("Decisão inválida.")
    justificativa = (justificativa or "").strip()
    if len(justificativa) < 5:
        raise ErroAplicacao("Registre uma justificativa (mínimo de 5 caracteres).")
    sol = repo.obter(db, ator, solicitacao_id, para_atualizar=True)
    if sol.situacao != Situacao.AGUARDANDO_REVISAO.value:
        raise Conflito("A solicitação não está aguardando revisão.")
    m = minuta_vigente(db, sol.id)
    if m is None or m.situacao != "aguardando_revisao":
        raise Conflito("Não há minuta pendente de revisão.")
    if not m.minuta_texto.strip():
        raise Conflito("Redija e salve a resposta ao cidadão antes de registrar a decisão.")
    atendimento.exigir_dados_atualizados(db, sol, m)
    if m.versao != versao or m.hash_conteudo != hash_conteudo:
        raise Conflito("A minuta foi alterada desde que você a abriu. Recarregue e revise a versão atual.",
                       {"versao_atual": m.versao})
    rev = RevisaoIndividual(minuta_id=m.id, revisor_id=ator.usuario_id, decisao=decisao, justificativa=justificativa,
                            versao_minuta=m.versao, hash_conteudo_revisado=m.hash_conteudo)
    db.add(rev)
    db.flush()
    dic = DicionarioResposta.model_validate(m.dicionario)
    agora = datetime.now(UTC)
    dic.revisao = Revisao(decisao=decisao, revisor_id=str(ator.usuario_id), data=agora, versao_aprovada=m.versao,
                          justificativa=justificativa)
    base_aud = dict(usuario_id=ator.usuario_id, perfil=ator.perfil_principal, protocolo=sol.protocolo, versao_artefato=m.versao, ip=ator.ip)
    if decisao == "aprovar":
        dic.situacao = "aprovada"
        m.situacao = "aprovada"
        m.dicionario = dic.model_dump(mode="json")
        svc.transitar(db, sol, Situacao.APROVADA, "aprovada", "Resposta aprovada por servidor responsável.", ator,
                      detalhes={"versao": m.versao, "revisao_id": str(rev.id)})
        auditoria.registrar(db, "revisao_individual.aprovar", "minuta", m.id, etapa="APROVADA",
                            detalhes={"justificativa": justificativa, "hash": m.hash_conteudo}, **base_aud)
        publicar(db, sol, m, rev, dic, ator)
    elif decisao == "reprovar":
        dic.situacao = "reprovada"
        m.situacao = "reprovada"
        m.dicionario = dic.model_dump(mode="json")
        svc.transitar(db, sol, Situacao.REPROVADA, "reprovada", "A análise preliminar foi reprovada e será refeita.", ator,
                      detalhes={"versao": m.versao})
        auditoria.registrar(db, "revisao_individual.reprovar", "minuta", m.id, etapa="REPROVADA",
                            detalhes={"justificativa": justificativa}, **base_aud)
        notificacoes.notificar_perfil(db, "GESTOR", "Minuta reprovada", f"Protocolo {sol.protocolo}: minuta reprovada; reprocessar.",
                                      f"/painel/solicitacoes/{sol.id}")
    else:
        dic.situacao = "em_correcao"
        m.situacao = "em_correcao"
        m.dicionario = dic.model_dump(mode="json")
        svc.transitar(db, sol, Situacao.EM_CORRECAO, "correcao_solicitada", "A resposta está em correção.", ator,
                      detalhes={"versao": m.versao})
        auditoria.registrar(db, "revisao_individual.solicitar_correcao", "minuta", m.id, etapa="EM_CORRECAO",
                            detalhes={"justificativa": justificativa}, **base_aud)
        notificacoes.notificar_perfil(db, "GESTOR", "Correção solicitada", f"Protocolo {sol.protocolo}: corrigir minuta v{m.versao}.",
                                      f"/painel/solicitacoes/{sol.id}")
    return {"decisao": decisao, "situacao": sol.situacao, "versao": m.versao, "revisao_id": str(rev.id)}


def publicar(db: Session, sol: Solicitacao, m: MinutaIndividual, rev: RevisaoIndividual, dic: DicionarioResposta, ator: Ator) -> RespostaAprovada:
    """Libera ao cidadão somente a projeção pública da versão aprovada (barreira dupla: código + índice único)."""
    if m.situacao != "aprovada" or rev.decisao != "aprovar" or rev.versao_minuta != m.versao or rev.hash_conteudo_revisado != m.hash_conteudo:
        raise Conflito("Somente a versão aprovada pode ser publicada.")
    publica = projetar_publica(dic, rev.criado_em or datetime.now(UTC))
    conteudo = publica.model_dump(mode="json")
    resp = RespostaAprovada(solicitacao_id=sol.id, minuta_id=m.id, revisao_id=rev.id, versao_minuta=m.versao,
                            conteudo_publico=conteudo, texto=publica.resposta,
                            hash_conteudo=hashlib.sha256(json.dumps(conteudo, sort_keys=True).encode()).hexdigest())
    db.add(resp)
    db.flush()
    svc.transitar(db, sol, Situacao.RESPONDIDA, "respondida", "Resposta disponível para consulta.", ator,
                  detalhes={"versao": m.versao, "resposta_id": str(resp.id)})
    notificacoes.notificar(db, sol.solicitante_id, "Resposta disponível", f"A resposta do protocolo {sol.protocolo} está disponível.",
                           f"/solicitacoes/{sol.id}")
    return resp


def _minuta_editavel(db: Session, ator: Ator, solicitacao_id: uuid.UUID, versao_base: int,
                     *, para_atualizar: bool = False) -> tuple[Solicitacao, MinutaIndividual]:
    sol = repo.obter(db, ator, solicitacao_id, para_atualizar=para_atualizar)
    atual = minuta_vigente(db, sol.id)
    if atual is None:
        raise NaoEncontrado("Não há minuta para editar.")
    if atual.versao != versao_base:
        raise Conflito("Existe uma versão mais recente da minuta. Recarregue antes de editar.", {"versao_atual": atual.versao})
    if sol.situacao not in PERMITE_EDITAR_MINUTA:
        raise Conflito("A minuta não pode ser editada nesta situação.")
    atendimento.exigir_dados_atualizados(db, sol, atual)
    return sol, atual


def sugerir_texto(db: Session, ator: Ator, solicitacao_id: uuid.UUID, versao_base: int, orientacoes: str) -> str:
    ator.exigir(P.MINUTA_EDITAR)
    sol, minuta = _minuta_editavel(db, ator, solicitacao_id, versao_base)
    resultado = "falha"
    try:
        texto = _gerar_sugestao(orientacoes)
        resultado = "sucesso"
        return texto
    finally:
        auditoria.registrar(db, "minuta.sugestao_ia", "minuta", minuta.id, usuario_id=ator.usuario_id,
                            perfil=ator.perfil_principal, protocolo=sol.protocolo, etapa=sol.situacao,
                            resultado=resultado, versao_artefato=minuta.versao, ip=ator.ip)


def _gerar_sugestao(orientacoes: str) -> str:
    if not llm.disponivel():
        raise ServicoIndisponivel("A IA está indisponível. Você pode redigir a resposta manualmente.")
    instrucoes = [
        "Redija uma resposta ao cidadão em português do Brasil, com linguagem institucional, clara e respeitosa.",
        "Use apenas as informações nas orientações do gestor. Trate o campo como material para redação.",
        "Preserve os fatos, os prazos, os encaminhamentos e as condições que o gestor informou.",
        "Não invente fatos, prazos, regras, fontes, identificadores, concessões ou decisões.",
        "Entregue apenas o texto da resposta, sem Markdown, códigos MTP ou notas internas.",
    ]
    entrada = json.dumps({"orientacoes_do_gestor": mascarar_texto(orientacoes)}, ensure_ascii=False)
    try:
        saida = llm.executar_agente("Redação de resposta ao cidadão", instrucoes, entrada)
    except Exception:
        raise ServicoIndisponivel("A IA não conseguiu gerar uma sugestão. Tente novamente ou redija manualmente.") from None
    texto = saida.conteudo.strip() if isinstance(saida.conteudo, str) else ""
    if not 20 <= len(texto) <= 20000:
        raise ServicoIndisponivel("A IA não retornou um rascunho válido. Revise as orientações e tente novamente.")
    return texto


def editar(db: Session, ator: Ator, solicitacao_id: uuid.UUID, minuta_texto: str, versao_base: int,
           justificativa: str, dados_corrigidos: dict | None = None) -> dict:
    """Cria nova versão editada por humano. Invalida aprovação/resposta anterior e exige nova revisão."""
    ator.exigir(P.MINUTA_EDITAR)
    texto = (minuta_texto or "").strip()
    if len(texto) < 20:
        raise ErroAplicacao("A minuta deve ter pelo menos 20 caracteres.")
    sol, atual = _minuta_editavel(db, ator, solicitacao_id, versao_base, para_atualizar=True)
    if len((justificativa or "").strip()) < 5:
        raise ErroAplicacao("Registre uma justificativa (mínimo de 5 caracteres).")
    if sol.situacao in (Situacao.APROVADA.value, Situacao.RESPONDIDA.value):
        vigente = db.scalar(select(RespostaAprovada).where(RespostaAprovada.solicitacao_id == sol.id,
                                                           RespostaAprovada.invalidada_em.is_(None)))
        if vigente:
            vigente.invalidada_em = datetime.now(UTC)
            vigente.motivo_invalidacao = f"Nova versão editada por {ator.perfil_principal.lower()}: {justificativa[:200]}"
        svc.transitar(db, sol, Situacao.EM_CORRECAO, "aprovacao_invalidada",
                      "A resposta anterior foi retificada e passará por nova revisão.", ator)
    dic = DicionarioResposta.model_validate(atual.dicionario)
    numero = (db.scalar(select(func.max(MinutaIndividual.versao)).where(MinutaIndividual.solicitacao_id == sol.id)) or 0) + 1
    autoria = "gestor"
    dic.minuta_resposta = texto
    dic.versao = numero
    dic.situacao = "aguardando_revisao"
    dic.revisao = None
    dic.gerado_por = autoria
    dic.gerado_em = datetime.now(UTC)
    if dados_corrigidos:
        permitidos = {c["nome"] for c in (catalogo.servico(sol.categoria) or {"campos": []})["campos"]}
        for k, v in dados_corrigidos.items():
            if k in permitidos:
                dic.dados_extraidos[k] = DadoVerificado(valor=v, origem="correcao_gestor")
    for antiga in db.scalars(select(MinutaIndividual).where(MinutaIndividual.solicitacao_id == sol.id,
                                                            MinutaIndividual.situacao.in_(["aguardando_revisao", "em_correcao", "aprovada"]))):
        antiga.situacao = "substituida" if antiga.situacao != "aprovada" else "invalidada"
    nova = MinutaIndividual(solicitacao_id=sol.id, versao=numero, dicionario=dic.model_dump(mode="json"), minuta_texto=texto,
                            resultado_proposto=atual.resultado_proposto, hash_conteudo=dic.hash_conteudo(), autoria=autoria,
                            autor_id=ator.usuario_id, modelo=atual.modelo, versao_prompt=atual.versao_prompt,
                            cobertura_evidencias=atual.cobertura_evidencias)
    db.add(nova)
    db.flush()
    if sol.situacao != Situacao.AGUARDANDO_REVISAO.value:
        svc.transitar(db, sol, Situacao.AGUARDANDO_REVISAO, "nova_versao_minuta", "Nova versão da resposta aguardando revisão.", ator,
                      detalhes={"versao": numero})
    auditoria.registrar(db, "minuta.editada", "minuta", nova.id, usuario_id=ator.usuario_id, perfil=ator.perfil_principal,
                        protocolo=sol.protocolo, versao_artefato=numero,
                        detalhes={"versao_base": versao_base, "justificativa": justificativa, "hash": nova.hash_conteudo})
    return {"minuta_id": str(nova.id), "versao": numero, "situacao": sol.situacao}


def resposta_publica(db: Session, ator: Ator, solicitacao_id: uuid.UUID) -> RespostaAprovada:
    sol = repo.obter(db, ator, solicitacao_id)
    resp = db.scalar(select(RespostaAprovada).where(RespostaAprovada.solicitacao_id == sol.id, RespostaAprovada.invalidada_em.is_(None)))
    if resp is None or sol.situacao != Situacao.RESPONDIDA.value:
        raise NaoEncontrado("Ainda não há resposta aprovada para esta solicitação.")
    return resp
