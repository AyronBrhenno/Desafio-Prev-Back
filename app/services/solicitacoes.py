"""Casos de uso de solicitações: registro com protocolo único, anexos, complementação, transições e histórico."""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.errors import AcessoNegado, ArquivoInvalido, Conflito, ErroAplicacao, LinguagemOfensiva, NaoEncontrado
from app.core.logging import correlation_id_var
from app.domain.estados import PERMITE_COMPLEMENTACAO, ROTULOS, Situacao, validar_transicao
from app.integracoes import n8n
from app.models.operacional import (
    Complementacao,
    HistoricoSolicitacao,
    Pendencia,
    ProtocoloSequencia,
    Servico,
    Solicitacao,
    SolicitacaoDocumento,
)
from app.processors import validacao
from app.processors.normalizacao import validar_campo
from app.repositories import solicitacoes as repo
from app.rules import catalogo
from app.security import moderacao
from app.security.contexto import Ator
from app.security.rbac import P
from app.services import auditoria, notificacoes, processamento, storage

log = logging.getLogger("mtprev.solicitacoes")
FINAIS = {Situacao.RESPONDIDA.value}
SITUACOES_REMOVER_ANEXO = PERMITE_COMPLEMENTACAO | {Situacao.AGUARDANDO_REVISAO}


def gerar_protocolo(db: Session, ano: int | None = None) -> str:
    """Sequência anual com bloqueio de linha: único mesmo sob concorrência (reforçado por UNIQUE no banco)."""
    ano = ano or datetime.now(UTC).year
    db.execute(text("INSERT INTO operacional.protocolo_sequencias (ano, ultimo) VALUES (:a, 0) ON CONFLICT (ano) DO NOTHING"), {"a": ano})
    seq = db.scalar(select(ProtocoloSequencia).where(ProtocoloSequencia.ano == ano).with_for_update())
    seq.ultimo += 1
    db.flush()
    return f"MTP-{ano}-{seq.ultimo:06d}"


def _ator_rotulo(ator: Ator) -> str:
    if ator.eh_sistema:
        return ator.perfis[0].lower() if ator.perfis else "sistema"
    return ator.perfil_principal.lower()


def registrar_historico(db: Session, sol: Solicitacao, evento: str, descricao: str, ator: Ator,
                        de: str | None = None, para: str | None = None, visivel: bool = True) -> None:
    db.add(HistoricoSolicitacao(solicitacao_id=sol.id, de_situacao=de, para_situacao=para or sol.situacao, evento=evento,
                                descricao=descricao, visivel_cidadao=visivel, usuario_id=ator.usuario_id,
                                ator=_ator_rotulo(ator), correlation_id=correlation_id_var.get()))
    # Automação n8n (best-effort, sem dados pessoais): "nova solicitação" (evento=registro) e
    # "mudança de situação" vão para webhooks distintos.
    _evento_n8n = "solicitacao-criada" if evento == "registro" else "solicitacao-situacao"
    n8n.emitir(_evento_n8n, {"protocolo": sol.protocolo, "servico": sol.categoria,
                             "situacao": para or sol.situacao, "evento": evento})


def transitar(db: Session, sol: Solicitacao, para: Situacao, evento: str, descricao: str, ator: Ator,
              visivel: bool = True, detalhes: dict | None = None) -> None:
    de = sol.situacao
    validar_transicao(de, para)
    sol.situacao = para.value
    agora = datetime.now(UTC)
    if para == Situacao.EM_PROCESSAMENTO:
        sol.processamento_iniciado_em = sol.processamento_iniciado_em or agora
    if para in (Situacao.AGUARDANDO_REVISAO, Situacao.AGUARDANDO_COMPLEMENTACAO):
        sol.processamento_concluido_em = agora
    if para == Situacao.RESPONDIDA:
        sol.respondida_em = agora
    registrar_historico(db, sol, evento, descricao, ator, de=de, para=para.value, visivel=visivel)
    auditoria.registrar(db, f"solicitacao.transicao.{evento}", "solicitacao", sol.id, usuario_id=ator.usuario_id,
                        perfil=ator.perfil_principal, protocolo=sol.protocolo, etapa=para.value,
                        detalhes={"de": de, "para": para.value, **(detalhes or {})}, ip=ator.ip)
    db.flush()


def _validar_campos(servico: dict, dados: dict) -> dict:
    """Valida tipos dos campos informados. Ausências viram pendência no processamento (não bloqueiam o registro)."""
    erros = {}
    extras = dados.get("servicos_adicionais", [])
    if not isinstance(extras, list) or len(extras) > 4 or any(not isinstance(c, str) or c not in {"MTP01", "MTP02", "MTP03", "MTP04", "MTP05"} for c in extras):
        return {"servicos_adicionais": "Selecione somente serviços MTP01–MTP05."}
    campos = {c["nome"]: c for cfg in [servico, *(catalogo.servico(cod) for cod in extras)] for c in cfg["campos"]}
    nomes = set(campos) | {"servicos_adicionais"}
    for k in list(dados):
        if k not in nomes:
            dados.pop(k)  # descarta campos não previstos (mass assignment)
    for c in campos.values():
        v = dados.get(c["nome"])
        if v in (None, ""):
            continue
        msg = validar_campo(c["tipo"], v)
        if msg:
            erros[c["nome"]] = msg
        if c["tipo"] == "opcao" and str(v) not in c.get("opcoes", []):
            erros[c["nome"]] = "opção inválida"
    return erros


def criar(db: Session, ator: Ator, codigo_servico: str, descricao: str, dados: dict, arquivos: list[tuple[str, bytes]],
          chave_idempotencia: str | None = None) -> tuple[Solicitacao, list[dict], bool]:
    """Registra a solicitação e anexos numa transação. Retorna (solicitação, resultado_anexos, criada?)."""
    ator.exigir(P.SOLICITACAO_CRIAR)
    if moderacao.contem_ofensa(descricao, dados):
        raise LinguagemOfensiva(moderacao.AVISO)
    if chave_idempotencia:
        existente = db.scalar(select(Solicitacao).where(Solicitacao.solicitante_id == ator.usuario_id,
                                                        Solicitacao.chave_idempotencia == chave_idempotencia))
        if existente:
            return existente, [], False
    cfg = catalogo.servico(codigo_servico)
    servico = db.scalar(select(Servico).where(Servico.codigo == codigo_servico))
    if not cfg or not servico:
        raise NaoEncontrado("Serviço não encontrado.")
    if servico.disponibilidade == "indisponivel":
        raise Conflito("Serviço indisponível no momento.")
    if not cfg.get("gera_protocolo", True):
        raise Conflito("Este serviço é uma consulta e não gera protocolo. Use 'Minhas solicitações' ou o assistente TchapIA.")
    descricao = (descricao or "").strip()
    if len(descricao) < 10:
        raise ErroAplicacao("Descreva sua solicitação com pelo menos 10 caracteres.")
    erros = _validar_campos(cfg, dados)
    if erros:
        raise ErroAplicacao("Há campos inválidos no formulário.", {"campos": erros})
    sugerido, _ = catalogo.classificar_servico(descricao)
    sol = Solicitacao(protocolo=gerar_protocolo(db), solicitante_id=ator.usuario_id, servico_id=servico.id,
                      categoria=codigo_servico, categoria_sugerida=sugerido, descricao=descricao[:5000], dados_informados=dados,
                      situacao=Situacao.RECEBIDA.value, chave_idempotencia=chave_idempotencia)
    db.add(sol)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        raise Conflito("Solicitação duplicada (mesma chave de idempotência).") from e
    registrar_historico(db, sol, "registro", f"Solicitação registrada — protocolo {sol.protocolo}.", ator, para=Situacao.RECEBIDA.value)
    auditoria.registrar(db, "solicitacao.criada", "solicitacao", sol.id, usuario_id=ator.usuario_id, perfil=ator.perfil_principal,
                        protocolo=sol.protocolo, etapa="RECEBIDA", detalhes={"servico": codigo_servico, "anexos": len(arquivos)}, ip=ator.ip)
    resultados = [anexar(db, ator, sol, nome, conteudo, origem="solicitacao", _auditar_acesso=False) for nome, conteudo in arquivos]
    notificacoes.notificar(db, ator.usuario_id, "Solicitação registrada",
                           f"Seu protocolo é {sol.protocolo}. Acompanhe o andamento em Minhas solicitações.",
                           f"/solicitacoes/{sol.id}")
    return sol, resultados, True


def anexar(db: Session, ator: Ator, sol: Solicitacao, nome: str, conteudo: bytes, origem: str = "solicitacao",
           _auditar_acesso: bool = True) -> dict:
    """Valida e grava um anexo. Inválidos são registrados como 'rejeitado' (sem guardar o conteúdo) e não interrompem o fluxo."""
    if _auditar_acesso:
        if sol.solicitante_id != ator.usuario_id:
            raise AcessoNegado("Somente o solicitante pode anexar documentos.")
        if sol.situacao not in {s.value for s in PERMITE_COMPLEMENTACAO}:
            raise Conflito(f"Não é possível anexar documentos na situação '{ROTULOS[Situacao(sol.situacao)]}'.")
    import hashlib

    sha = hashlib.sha256(conteudo).hexdigest()
    existente = db.scalar(select(SolicitacaoDocumento).where(SolicitacaoDocumento.solicitacao_id == sol.id,
                                                             SolicitacaoDocumento.sha256 == sha))
    if existente:
        return {"nome": nome, "status": "duplicado", "documento_id": str(existente.id),
                "mensagem": "Este arquivo já foi enviado nesta solicitação."}
    try:
        arq = validacao.validar(nome, conteudo)
    except ArquivoInvalido as e:
        doc = SolicitacaoDocumento(solicitacao_id=sol.id, enviado_por_id=ator.usuario_id, nome_original=nome[:255],
                                   extensao=(nome.rsplit(".", 1)[-1].lower()[:10] if "." in nome else ""), mime_detectado="rejeitado",
                                   formato="invalido", tamanho_bytes=len(conteudo), sha256=sha, caminho_storage="",
                                   status="rejeitado", erro=e.mensagem, origem=origem)
        db.add(doc)
        db.flush()
        _pendencia(db, sol, f"arquivo_rejeitado:{sha[:16]}", "arquivo_ilegivel",
                   f"O arquivo '{nome[:80]}' não pôde ser aceito: {e.mensagem} Envie novamente em formato válido.")
        auditoria.registrar(db, "documento.rejeitado", "documento", doc.id, usuario_id=ator.usuario_id, protocolo=sol.protocolo,
                            resultado="falha", detalhes={"motivo": e.mensagem})
        from app.services.telemetria import emitir
        emitir("DOCUMENT_REJECTED", {"categoria": "documentos_rejeitados", "documento_id": str(doc.id),
            "protocolo": sol.protocolo, "estado": "rejeitado", "motivo": "formato_ou_conteudo_invalido"}, solicitacao_id=sol.id)
        return {"nome": nome, "status": "rejeitado", "documento_id": str(doc.id), "mensagem": e.mensagem}
    caminho = storage.salvar(arq.sha256, arq.extensao, conteudo)
    doc = SolicitacaoDocumento(solicitacao_id=sol.id, enviado_por_id=ator.usuario_id, nome_original=arq.nome,
                               extensao=arq.extensao, mime_detectado=arq.mime, formato=arq.formato, tamanho_bytes=arq.tamanho,
                               sha256=arq.sha256, caminho_storage=caminho, status="recebido", origem=origem)
    db.add(doc)
    db.flush()
    registrar_historico(db, sol, "documento_recebido", f"Documento recebido: {arq.nome}.", ator)
    auditoria.registrar(db, "documento.recebido", "documento", doc.id, usuario_id=ator.usuario_id, protocolo=sol.protocolo,
                        detalhes={"formato": arq.formato, "tamanho": arq.tamanho, "sha256": arq.sha256})
    return {"nome": arq.nome, "status": "recebido", "documento_id": str(doc.id), "formato": arq.formato}


def _pendencia(db: Session, sol: Solicitacao, chave: str, tipo: str, descricao: str, fonte: str | None = None,
               visivel: bool = True) -> None:
    pendencia = db.scalar(select(Pendencia).where(Pendencia.solicitacao_id == sol.id, Pendencia.chave == chave))
    if pendencia is None:
        db.add(Pendencia(solicitacao_id=sol.id, chave=chave, tipo=tipo, descricao=descricao, fonte=fonte, visivel_cidadao=visivel))
    elif pendencia.situacao == "cancelada":
        pendencia.situacao, pendencia.resolvida_em, pendencia.descricao = "aberta", None, descricao
    db.flush()


def chave_bloqueio_processamento(solicitacao_id: uuid.UUID) -> int:
    return int.from_bytes(solicitacao_id.bytes[:8], "big", signed=True)


def anexos_removiveis(db: Session, ator: Ator, sol: Solicitacao) -> set[uuid.UUID]:
    if sol.solicitante_id != ator.usuario_id or not ator.tem(P.SOLICITACAO_COMPLEMENTAR) or sol.situacao not in SITUACOES_REMOVER_ANEXO:
        return set()
    candidatos = [d for d in sol.documentos if d.status in ("processado", "erro", "rejeitado")]
    if not candidatos:
        return set()
    adicionais = (sol.dados_informados or {}).get("servicos_adicionais", [])
    servicos = {sol.categoria, *adicionais}
    dados = {campo: dado.valor for campo, dado in processamento.consolidar_dados(db, sol).items()}
    obrigatorios = {req["tipo"] for codigo in servicos for req in catalogo.documentos_exigidos(codigo, dados)
                    if req.get("obrigatorio", True)}
    return {d.id for d in candidatos if d.status != "processado" or d.tipo_documental not in obrigatorios}


def remover_anexo(db: Session, ator: Ator, sol: Solicitacao, documento_id: uuid.UUID) -> None:
    if sol.solicitante_id != ator.usuario_id:
        raise AcessoNegado("Somente o solicitante pode remover documentos.")
    doc = next((d for d in sol.documentos if d.id == documento_id), None)
    if doc is None:
        raise NaoEncontrado("Documento não encontrado.")
    if documento_id not in anexos_removiveis(db, ator, sol):
        raise Conflito("Este arquivo está em análise, atende a um requisito obrigatório ou não pode ser removido nesta etapa.")
    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(:chave)"), {"chave": chave_bloqueio_processamento(sol.id)}):
        raise Conflito("A análise está em execução. Aguarde um momento e tente novamente.")

    # O original é endereçado por conteúdo e pode ser usado em outros protocolos.
    db.delete(doc)
    chaves = (f"arquivo_rejeitado:{doc.sha256[:16]}", f"ilegivel:{doc.sha256[:16]}")
    pendencias = db.scalars(select(Pendencia).where(Pendencia.solicitacao_id == sol.id, Pendencia.chave.in_(chaves),
                                                    Pendencia.situacao == "aberta"))
    for pendencia in pendencias:
        pendencia.situacao, pendencia.resolvida_em = "cancelada", datetime.now(UTC)
    descricao = f"Anexo removido pelo solicitante: {doc.nome_original}."
    if sol.situacao != Situacao.RECEBIDA:
        transitar(db, sol, Situacao.EM_PROCESSAMENTO, "documento_removido", descricao, ator)
    else:
        registrar_historico(db, sol, "documento_removido", descricao, ator)
    auditoria.registrar(db, "documento.removido", "documento", documento_id, usuario_id=ator.usuario_id, protocolo=sol.protocolo,
                        detalhes={"sha256": doc.sha256, "status": doc.status, "tipo_documental": doc.tipo_documental})


def complementar(db: Session, ator: Ator, solicitacao_id: uuid.UUID, texto: str, dados: dict,
                 arquivos: list[tuple[str, bytes]]) -> tuple[Solicitacao, list[dict]]:
    ator.exigir(P.SOLICITACAO_COMPLEMENTAR)
    sol = repo.obter(db, ator, solicitacao_id, para_atualizar=True)
    if sol.solicitante_id != ator.usuario_id:
        raise AcessoNegado("Somente o solicitante pode complementar a solicitação.")
    if sol.situacao not in {s.value for s in PERMITE_COMPLEMENTACAO}:
        raise Conflito(f"Complementação não permitida na situação '{ROTULOS[Situacao(sol.situacao)]}'.")
    cfg = catalogo.servico(sol.categoria) or {"campos": []}
    dados = dict(dados or {})
    adicionais_atuais = (sol.dados_informados or {}).get("servicos_adicionais", [])
    adicionais = dados.setdefault("servicos_adicionais", adicionais_atuais)
    erros = _validar_campos(cfg, dados)
    if erros:
        raise ErroAplicacao("Há campos inválidos na complementação.", {"campos": erros})
    if not set(adicionais).issubset(adicionais_atuais):
        raise ErroAplicacao("Na complementação, você pode desmarcar serviços adicionais do pedido.")
    removidos = sorted(set(adicionais_atuais) - set(adicionais))
    if not removidos:
        dados.pop("servicos_adicionais")
    elif not db.scalar(text("SELECT pg_try_advisory_xact_lock(:chave)"), {"chave": chave_bloqueio_processamento(sol.id)}):
        raise Conflito("A análise está em execução. Aguarde um momento e tente novamente.")
    if not (texto or "").strip() and not dados and not arquivos:
        raise ErroAplicacao("Informe um texto, dados ou documentos para complementar.")
    if dados:
        sol.dados_informados = {**(sol.dados_informados or {}), **dados}
    db.add(Complementacao(solicitacao_id=sol.id, usuario_id=ator.usuario_id, texto=(texto or "")[:5000], dados=dados))
    resultados = [anexar(db, ator, sol, n, c, origem="complementacao") for n, c in arquivos]
    if removidos and sol.situacao != Situacao.RECEBIDA:
        transitar(db, sol, Situacao.EM_PROCESSAMENTO, "complementacao", "A análise será refeita com os serviços selecionados.", ator)
    else:
        registrar_historico(db, sol, "complementacao", "Cidadão enviou complementação de informações.", ator)
    auditoria.registrar(db, "solicitacao.complementada", "solicitacao", sol.id, usuario_id=ator.usuario_id,
                        protocolo=sol.protocolo, detalhes={"campos": sorted(dados), "anexos": len(arquivos),
                                                          "servicos_adicionais_removidos": removidos})
    return sol, resultados


def historico(db: Session, ator: Ator, solicitacao_id: uuid.UUID) -> list[HistoricoSolicitacao]:
    sol = repo.obter(db, ator, solicitacao_id)
    stmt = select(HistoricoSolicitacao).where(HistoricoSolicitacao.solicitacao_id == sol.id).order_by(HistoricoSolicitacao.criado_em)
    if ator.tem(P.SOLICITACAO_LER_PROPRIA) and not (ator.tem(P.SOLICITACAO_LER_ATRIBUIDA) or ator.tem(P.SOLICITACAO_LER_TODAS)):
        stmt = stmt.where(HistoricoSolicitacao.visivel_cidadao)
    return list(db.scalars(stmt).all())


def atribuir(db: Session, ator: Ator, solicitacao_id: uuid.UUID, responsavel_id: uuid.UUID | None) -> Solicitacao:
    ator.exigir(P.SOLICITACAO_ATRIBUIR)
    sol = repo.obter(db, ator, solicitacao_id, para_atualizar=True)
    sol.responsavel_id = responsavel_id or ator.usuario_id
    registrar_historico(db, sol, "atribuicao", "Solicitação atribuída a um analista.", ator)
    auditoria.registrar(db, "solicitacao.atribuida", "solicitacao", sol.id, usuario_id=ator.usuario_id, protocolo=sol.protocolo,
                        detalhes={"responsavel_id": str(sol.responsavel_id)})
    return sol


def contar_por_solicitante(db: Session, usuario_id: uuid.UUID) -> int:
    return db.scalar(select(func.count()).where(Solicitacao.solicitante_id == usuario_id)) or 0
