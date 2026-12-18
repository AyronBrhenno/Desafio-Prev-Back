"""Abre protocolos quando o cidadão solicita atendimento humano pelo chat."""

from __future__ import annotations

import hashlib
import hmac
import re
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import ErroAplicacao, LinguagemOfensiva, NaoEncontrado
from app.domain.dicionario import DicionarioResposta, ResultadoProposto
from app.domain.estados import Situacao
from app.models.chat import Conversa, Mensagem
from app.models.operacional import Solicitacao
from app.models.revisao import MinutaIndividual
from app.rules import catalogo
from app.security import moderacao
from app.security.contexto import Ator
from app.services import notificacoes, solicitacoes

TIPO = "encaminhamento_chat"
PEDIR_ATENDIMENTO = "Quero atendimento humano"

_PEDIDO = re.compile(
    r"(?:(?:oi|ola|bom dia|boa tarde|boa noite|sim|por favor|eu) )*"
    r"(?:(?:quero(?: que(?: voce)?)?|gostaria de|preciso(?: de)?|solicito|peco|pode|poderia) )?"
    r"(?:(?:um |uma )?(?:atendimento humano|atendente(?: humano)?)"
    r"|(?:falar|conversar|ser atendid[oa]) (?:com|por) (?:um |uma )?"
    r"(?:atendente(?: humano)?|humano|pessoa(?: de verdade)?|servidor do mtprev|alguem(?: do mtprev)?)"
    r"|(?:me )?encaminh(?:ar|e) (?:para|ao) (?:o |um )?(?:atendimento humano|atendente(?: humano)?)"
    r"|(?:(?:me )?(?:abrir|abr[ae]|gerar|ger[ae]|criar|cri[ae]|registrar|registr[ae])|"
    r"quero|gostaria de|preciso de|solicito|peco) (?:um |o )?protocolo(?: de atendimento(?: humano)?)?)"
    r"(?: para mim| por favor| obrigad[oa])*"
)


def solicitado(texto: str) -> bool:
    """Distingue um pedido feito pelo cidadão de uma simples menção ao atendimento."""
    normalizado = re.sub(r"[,!?.;]+", " ", catalogo.normalizar(texto))
    return _PEDIDO.fullmatch(" ".join(normalizado.split())) is not None


def contexto_anterior(anteriores: list[str]) -> str:
    return next((mensagem for mensagem in reversed(anteriores) if mensagem.strip() and not solicitado(mensagem)), "")


def preparar_retomada(pergunta: str, anteriores: list[str], resposta: str, servico: str | None, origem: str) -> str:
    s = get_settings()
    return jwt.encode({
        "typ": TIPO, "exp": datetime.now(UTC) + timedelta(hours=1), "jti": str(uuid.uuid4()),
        "pergunta": pergunta[:4000], "anterior": anteriores[-1][-500:] if anteriores else "",
        "resposta": resposta[:1000], "servico": servico, "origem": origem,
    }, s.jwt_segredo, algorithm=s.jwt_algoritmo)


def _bloquear(db: Session, chave: str) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:chave, 0))"), {"chave": chave})


def _chave(conversa_id: uuid.UUID, pergunta: str) -> str:
    digest = hmac.new(get_settings().jwt_segredo.encode(), f"{conversa_id}:{pergunta.strip()}".encode(),
                      hashlib.sha256).hexdigest()
    return f"{TIPO}:{digest[:48]}"


def registrar(db: Session, ator: Ator, conversa: Conversa, pergunta: str, resposta: str,
              servico: str | None, anterior: str = "") -> Solicitacao:
    chave = _chave(conversa.id, pergunta)
    _bloquear(db, chave)
    descricao = f"Encaminhamento do TchapIA para atendimento humano.\n\nÚltima mensagem do cidadão:\n{pergunta.strip()}"
    if anterior:
        descricao += f"\n\nMensagem anterior do cidadão:\n{anterior[-400:]}"
    descricao += f"\n\nÚltima resposta do TchapIA:\n{resposta[:400]}"
    categoria = servico if servico in {"MTP01", "MTP02", "MTP03"} else "MTP04"
    sol, _, criada = solicitacoes.criar(db, ator, categoria, descricao, {}, [], chave)
    if criada:
        sistema = Ator.sistema()
        solicitacoes.transitar(db, sol, Situacao.EM_PROCESSAMENTO, "triagem_chat", "Triagem pelo TchapIA.", sistema)
        resultado = ResultadoProposto(tipo="encaminhamento_analise_humana", cobertura_evidencias="insuficiente",
                                      resumo="O gestor precisa redigir a resposta ao encaminhamento do chat.")
        dic = DicionarioResposta(protocolo=sol.protocolo, categoria=sol.categoria,
                                 servico_nome="Atendimento humano pelo TchapIA", resultado_proposto=resultado,
                                 versao=1, gerado_em=datetime.now(UTC), modelo=TIPO, versao_prompt="")
        db.add(MinutaIndividual(solicitacao_id=sol.id, versao=1, dicionario=dic.model_dump(mode="json"),
                                minuta_texto="", resultado_proposto=resultado.tipo, hash_conteudo=dic.hash_conteudo(),
                                modelo=TIPO, cobertura_evidencias="insuficiente"))
        solicitacoes.transitar(db, sol, Situacao.AGUARDANDO_REVISAO, "encaminhamento_chat",
                               "Conversa encaminhada para resposta do gestor.", sistema)
        notificacoes.notificar_perfil(db, "GESTOR", "Atendimento humano solicitado",
                                      f"Redija a resposta do protocolo {sol.protocolo}.", f"/painel/solicitacoes/{sol.id}")
    return sol


def confirmacao(sol: Solicitacao) -> str:
    return f"Registrei o encaminhamento para atendimento humano. Protocolo {sol.protocolo}. Acompanhe em Minhas solicitações."


def retomar(db: Session, ator: Ator, token: str) -> tuple[Conversa, Solicitacao]:
    s = get_settings()
    try:
        dados = jwt.decode(token, s.jwt_segredo, algorithms=[s.jwt_algoritmo], options={"require": ["exp", "jti"]})
        if dados.get("typ") != TIPO or not isinstance(dados.get("pergunta"), str):
            raise jwt.InvalidTokenError("tipo de token inválido")
        conversa_id = uuid.UUID(dados["jti"])
    except (jwt.InvalidTokenError, ValueError) as e:
        raise ErroAplicacao("O encaminhamento expirou ou é inválido. Envie a pergunta novamente no chat.") from e

    if moderacao.contem_ofensa(dados["pergunta"], dados.get("anterior")):
        raise LinguagemOfensiva(moderacao.AVISO)
    if not solicitado(dados["pergunta"]):
        raise ErroAplicacao("Peça atendimento humano no chat para registrar um protocolo.")

    _bloquear(db, str(conversa_id))
    conversa = db.get(Conversa, conversa_id)
    if conversa is not None and conversa.usuario_id != ator.usuario_id:
        raise NaoEncontrado("Encaminhamento não encontrado.")
    sol_existente = db.scalar(select(Solicitacao).where(Solicitacao.chave_idempotencia == _chave(conversa_id, dados["pergunta"])))
    if sol_existente is not None:
        if conversa is None or sol_existente.solicitante_id != ator.usuario_id:
            raise NaoEncontrado("Encaminhamento não encontrado.")
        return conversa, sol_existente
    nova = conversa is None
    agora = datetime.now(UTC)
    if nova:
        conversa = Conversa(id=conversa_id, usuario_id=ator.usuario_id, titulo=dados["pergunta"][:80],
                           expira_em=agora + timedelta(days=s.retencao_conversas_dias))
        db.add(conversa)
        db.flush()
    sol = registrar(db, ator, conversa, dados["pergunta"], dados["resposta"], dados["servico"], dados["anterior"])
    if nova:
        db.add_all([
            Mensagem(conversa_id=conversa.id, papel="usuario", conteudo=dados["pergunta"], origem=dados["origem"],
                     criado_em=agora),
            Mensagem(conversa_id=conversa.id, papel="assistente", conteudo=confirmacao(sol),
                     intencao="atendimento_humano", encaminhada_humano=True, criado_em=agora + timedelta(microseconds=1)),
        ])
    return conversa, sol
