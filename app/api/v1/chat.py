"""Conversas autenticadas e atendimento público do TchapIA."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import exigir, ip_cliente
from app.chat import conversas, encaminhamento
from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import ArquivoInvalido, ErroAplicacao, NaoEncontrado
from app.models.chat import Conversa, Mensagem
from app.processors import validacao
from app.schemas.chat import (
    ConversaOut,
    EncaminhamentoOut,
    FormularioChat,
    MensagemIn,
    MensagemOut,
    MensagemPublicaIn,
    NarracaoIn,
    RespostaChatPublicaOut,
    RetomadaEncaminhamentoIn,
    TrocaOut,
)
from app.security import moderacao, ratelimit
from app.security.contexto import Ator
from app.security.rbac import P
from app.services import auditoria, metricas_chat

router = APIRouter(prefix="/chat", tags=["Assistente TchapIA"])


def _conversa(db: Session, ator: Ator, conversa_id: uuid.UUID) -> Conversa:
    c = db.scalar(select(Conversa).where(Conversa.id == conversa_id, Conversa.usuario_id == ator.usuario_id))
    if c is None:  # isolamento: conversa de outro usuário é tratada como inexistente
        raise NaoEncontrado("Conversa não encontrada.")
    return c


@router.post("/conversas", response_model=ConversaOut, status_code=201)
def nova_conversa(ator: Ator = Depends(exigir(P.CHAT_USAR)), db: Session = Depends(get_db)):
    c = Conversa(
        usuario_id=ator.usuario_id,
        expira_em=datetime.now(UTC) + timedelta(days=get_settings().retencao_conversas_dias),
    )
    db.add(c)
    db.commit()
    return c


@router.get("/conversas", response_model=list[ConversaOut])
def listar_conversas(ator: Ator = Depends(exigir(P.CHAT_USAR)), db: Session = Depends(get_db)):
    return db.scalars(
        select(Conversa)
        .where(Conversa.usuario_id == ator.usuario_id)
        .order_by(Conversa.criado_em.desc())
        .limit(50)
    ).all()


@router.get("/conversas/{conversa_id}/mensagens", response_model=list[MensagemOut])
def mensagens(
    conversa_id: uuid.UUID, ator: Ator = Depends(exigir(P.CHAT_USAR)), db: Session = Depends(get_db)
):
    c = _conversa(db, ator, conversa_id)
    return db.scalars(select(Mensagem).where(Mensagem.conversa_id == c.id).order_by(Mensagem.criado_em)).all()


def _trocar(db: Session, ator: Ator, c: Conversa, texto: str, origem: str) -> TrocaOut:
    if not c.ativa:
        raise ErroAplicacao("Conversa encerrada. Inicie uma nova conversa.")
    ratelimit.verificar(f"chat:{ator.usuario_id}", get_settings().rate_limit_chat_por_minuto)
    with metricas_chat.capturar() as metricas:
        mu, ma, r = conversas.processar_mensagem(db, ator, c, texto, origem)
    auditoria.registrar(
        db,
        "chat.mensagem",
        "conversa",
        c.id,
        usuario_id=ator.usuario_id,
        perfil=ator.perfil_principal,
        etapa=r.intencao,
        resultado="alerta" if r.alerta_seguranca else "sucesso",
        detalhes={
            "servico": r.servico,
            "fontes": [f["identificador"] for f in r.fontes],
            "modo": r.modo,
            "encaminhada_humano": r.encaminhada_humano,
            "metricas": metricas,
            "jornada": r.jornada,
        },
    )
    db.commit()
    return TrocaOut(
        mensagem_usuario=MensagemOut.model_validate(mu),
        resposta=MensagemOut.model_validate(ma),
        sugestoes=r.sugestoes,
        acoes=r.acoes,
        perfil=r.perfil,
        navegacao=r.navegacao,
    )


@router.post("/conversas/{conversa_id}/mensagens", response_model=TrocaOut, status_code=201)
def enviar(
    conversa_id: uuid.UUID,
    dados: MensagemIn,
    ator: Ator = Depends(exigir(P.CHAT_USAR)),
    db: Session = Depends(get_db),
):
    return _trocar(db, ator, _conversa(db, ator, conversa_id), dados.conteudo, dados.origem)


async def _transcrever_upload(arquivo: UploadFile) -> str:
    from app.ai.transcricao import transcrever

    conteudo = await arquivo.read(10 * 1024 * 1024 + 1)
    arq = validacao.validar(arquivo.filename or "audio.webm", conteudo)
    if arq.formato != "audio":
        raise ArquivoInvalido("Envie um arquivo de áudio.")
    res = transcrever(conteudo, arq.nome)
    if res.erro or not res.texto.strip():
        raise ErroAplicacao(res.erro or "Não foi possível transcrever o áudio. Digite sua mensagem.")
    return res.texto.strip()


@router.post(
    "/conversas/{conversa_id}/audio",
    response_model=TrocaOut,
    status_code=201,
    summary="Mensagem por áudio (transcrita)",
)
async def enviar_audio(
    conversa_id: uuid.UUID,
    arquivo: UploadFile = File(...),
    ator: Ator = Depends(exigir(P.CHAT_USAR)),
    db: Session = Depends(get_db),
):
    c = _conversa(db, ator, conversa_id)
    return _trocar(db, ator, c, await _transcrever_upload(arquivo), "audio")


# ---- atendimento sem login: orientação pública, sem persistir mensagens e sem acesso a dados de usuário
def _responder_publico(
    db: Session,
    request: Request,
    texto: str,
    anteriores: list[str],
    origem: str,
    transcricao: str | None = None,
    formulario: FormularioChat | None = None,
) -> RespostaChatPublicaOut:
    ip = ip_cliente(request)
    ratelimit.verificar(f"chat-publico:{ip}", get_settings().rate_limit_chat_por_minuto)
    anteriores = [mensagem[:4000] for mensagem in anteriores[-6:] if not moderacao.contem_ofensa(mensagem[:4000])]
    visitante = Ator(None, ("VISITANTE",), ip, "visitante")
    with metricas_chat.capturar() as metricas:
        r = conversas.responder(
            db,
            visitante,
            texto,
            anteriores,
            visitante=True,
            formulario=formulario,
        )
    retomada = None
    if (
        texto.strip()
        and not r.alerta_seguranca
        and (r.encaminhada_humano or r.intencao == "atendimento_humano")
    ):
        retomada = encaminhamento.preparar_retomada(texto, anteriores, r.conteudo, r.servico, origem)
        if r.intencao != "atendimento_humano":
            r.conteudo += "\n\n" + encaminhamento.MENSAGEM_LOGIN
        r.acoes = [
            {"rotulo": "Entrar para encaminhar", "link": "/entrar?proximo=%2Fassistente"},
            {"rotulo": "Criar conta", "link": "/cadastro"},
        ]
    auditoria.registrar(
        db,
        "chat.mensagem_publica",
        "chat_publico",
        None,
        etapa=r.intencao,
        ip=ip,
        resultado="alerta" if r.alerta_seguranca else "sucesso",
        detalhes={
            "servico": r.servico,
            "fontes": [f["identificador"] for f in r.fontes],
            "modo": r.modo,
            "origem": origem,
            "metricas": metricas,
            "jornada": r.jornada,
        },
    )
    db.commit()
    return RespostaChatPublicaOut(
        conteudo=r.conteudo,
        transcricao=transcricao,
        intencao=r.intencao,
        servico_codigo=r.servico,
        fontes=r.fontes,
        encaminhada_humano=False,
        alerta_seguranca=r.alerta_seguranca,
        modo_geracao=r.modo,
        sugestoes=r.sugestoes,
        acoes=r.acoes,
        navegacao=r.navegacao,
        formulario=None if r.intencao == "formulario_cancelado" else (r.formulario or formulario),
        retomada_encaminhamento=retomada,
    )


@router.post(
    "/publico/mensagens", response_model=RespostaChatPublicaOut, summary="Conversa sem login (não gravada)"
)
def enviar_publico(dados: MensagemPublicaIn, request: Request, db: Session = Depends(get_db)):
    return _responder_publico(
        db, request, dados.conteudo, dados.anteriores, dados.origem, formulario=dados.formulario
    )


@router.post(
    "/publico/audio",
    response_model=RespostaChatPublicaOut,
    summary="Áudio sem login (transcrito; não gravado)",
)
async def enviar_audio_publico(
    request: Request,
    arquivo: UploadFile = File(...),
    anteriores: list[str] = Form(default=[]),
    formulario: str | None = Form(default=None, max_length=8000),
    db: Session = Depends(get_db),
):
    ratelimit.verificar(f"chat-publico-audio:{ip_cliente(request)}", 10)
    try:
        estado = FormularioChat.model_validate_json(formulario) if formulario else None
    except ValidationError as e:
        raise ErroAplicacao("Não consegui retomar os dados do formulário.") from e
    texto = await _transcrever_upload(arquivo)
    return _responder_publico(db, request, texto, anteriores, "audio", transcricao=texto, formulario=estado)


@router.post("/encaminhamentos/retomar", response_model=EncaminhamentoOut)
def retomar_encaminhamento(
    dados: RetomadaEncaminhamentoIn,
    ator: Ator = Depends(exigir(P.SOLICITACAO_CRIAR)),
    db: Session = Depends(get_db),
):
    conversa, sol = encaminhamento.retomar(db, ator, dados.token)
    db.commit()
    return EncaminhamentoOut(conversa_id=conversa.id, solicitacao_id=sol.id, protocolo=sol.protocolo)


@router.get("/audio/disponivel", summary="Indica se o servidor transcreve áudio")
def audio_disponivel():
    from app.ai.transcricao import provedor_disponivel

    return {"disponivel": provedor_disponivel()}


@router.post(
    "/narracao",
    response_class=Response,
    summary="Narra o texto de uma resposta com voz da OpenAI",
    responses={200: {"content": {"audio/wav": {}}}},
)
async def narracao(dados: NarracaoIn, request: Request):
    from app.ai.narracao import narrar

    ratelimit.verificar(f"chat-narracao:{ip_cliente(request)}", get_settings().rate_limit_narracao_por_minuto)
    audio = await narrar(dados.texto)
    return Response(content=audio, media_type="audio/wav", headers={"Cache-Control": "no-store"})


@router.post("/conversas/{conversa_id}/encerrar", response_model=ConversaOut)
def encerrar(
    conversa_id: uuid.UUID, ator: Ator = Depends(exigir(P.CHAT_USAR)), db: Session = Depends(get_db)
):
    c = _conversa(db, ator, conversa_id)
    c.ativa, c.encerrada_em = False, datetime.now(UTC)
    db.commit()
    return c


@router.delete("/conversas/{conversa_id}", status_code=204, summary="Exclui a conversa e suas mensagens")
def excluir(conversa_id: uuid.UUID, ator: Ator = Depends(exigir(P.CHAT_USAR)), db: Session = Depends(get_db)):
    c = _conversa(db, ator, conversa_id)
    db.delete(c)
    auditoria.registrar(db, "chat.conversa_excluida", "conversa", conversa_id, usuario_id=ator.usuario_id)
    db.commit()


@router.get("/sugestoes")
def sugestoes():
    return {"sugestoes": conversas.SUGESTOES}
