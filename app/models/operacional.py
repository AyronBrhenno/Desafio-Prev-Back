"""Registros operacionais: serviços, solicitações, documentos, extrações, verificações, pendências, histórico."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.domain.estados import Situacao
from app.models.base import SCHEMA_OP, Timestamps, UUIDPk

_SITUACOES = ", ".join(f"'{s.value}'" for s in Situacao)
FK_SOL = f"{SCHEMA_OP}.solicitacoes.id"
FK_USR = f"{SCHEMA_OP}.usuarios.id"


class Servico(UUIDPk, Timestamps, Base):
    """Catálogo. Campos, documentos e regras são listas configuráveis de tamanho variável → JSONB justificado."""

    __tablename__ = "servicos"
    __table_args__ = (
        CheckConstraint("disponibilidade IN ('disponivel','orientativo','indisponivel')", name="disponibilidade"),
        {"schema": SCHEMA_OP},
    )

    codigo: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)
    nome: Mapped[str] = mapped_column(String(160), nullable=False)
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    categoria: Mapped[str] = mapped_column(String(60), nullable=False)
    publico_alvo: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    campos: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    documentos_exigidos: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    regras: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    fontes: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    palavras_chave: Mapped[list] = mapped_column(JSONB, nullable=False, default=list)
    limitacoes: Mapped[str | None] = mapped_column(Text)
    versao: Mapped[str] = mapped_column(String(20), nullable=False, default="1.0")
    disponibilidade: Mapped[str] = mapped_column(String(20), nullable=False, default="disponivel")


class ProtocoloSequencia(Base):
    """Contador anual com bloqueio de linha (SELECT ... FOR UPDATE) → protocolos únicos e sequenciais."""

    __tablename__ = "protocolo_sequencias"
    __table_args__ = {"schema": SCHEMA_OP}

    ano: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    ultimo: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Solicitacao(UUIDPk, Timestamps, Base):
    __tablename__ = "solicitacoes"
    __table_args__ = (
        CheckConstraint(f"situacao IN ({_SITUACOES})", name="situacao_valida"),
        CheckConstraint("protocolo ~ '^MTP-[0-9]{4}-[0-9]{6}$'", name="protocolo_formato"),
        UniqueConstraint("solicitante_id", "chave_idempotencia", name="uq_solicitacao_idempotencia"),
        {"schema": SCHEMA_OP},
    )

    protocolo: Mapped[str] = mapped_column(String(20), unique=True, nullable=False)
    solicitante_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_USR, ondelete="RESTRICT"), index=True, nullable=False)
    servico_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(f"{SCHEMA_OP}.servicos.id", ondelete="RESTRICT"), index=True, nullable=False)
    categoria: Mapped[str] = mapped_column(String(10), index=True, nullable=False)
    categoria_sugerida: Mapped[str | None] = mapped_column(String(10))
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    dados_informados: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    situacao: Mapped[str] = mapped_column(String(30), index=True, nullable=False, default=Situacao.RECEBIDA.value)
    responsavel_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(FK_USR, ondelete="SET NULL"), index=True)
    chave_idempotencia: Mapped[str | None] = mapped_column(String(80))
    versao_lock: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    possivel_duplicata_de: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    processamento_iniciado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processamento_concluido_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    respondida_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __mapper_args__ = {"version_id_col": versao_lock}  # bloqueio otimista contra alterações concorrentes

    servico: Mapped[Servico] = relationship(lazy="joined")
    solicitante = relationship("Usuario", foreign_keys=[solicitante_id], lazy="joined")
    responsavel = relationship("Usuario", foreign_keys=[responsavel_id], lazy="joined")
    documentos: Mapped[list[SolicitacaoDocumento]] = relationship(back_populates="solicitacao", lazy="selectin",
                                                                   order_by="SolicitacaoDocumento.criado_em")


class SolicitacaoDocumento(UUIDPk, Base):
    __tablename__ = "solicitacao_documentos"
    __table_args__ = (
        UniqueConstraint("solicitacao_id", "sha256", name="uq_documento_hash_por_solicitacao"),
        CheckConstraint("status IN ('recebido','processando','processado','erro','rejeitado')", name="status_doc"),
        {"schema": SCHEMA_OP},
    )

    solicitacao_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_SOL, ondelete="CASCADE"), index=True, nullable=False)
    enviado_por_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_USR, ondelete="RESTRICT"), nullable=False)
    nome_original: Mapped[str] = mapped_column(String(255), nullable=False)
    extensao: Mapped[str] = mapped_column(String(10), nullable=False)
    mime_detectado: Mapped[str] = mapped_column(String(120), nullable=False)
    formato: Mapped[str] = mapped_column(String(20), nullable=False)  # pdf, docx, json, csv, xlsx, audio, imagem, texto
    tamanho_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    caminho_storage: Mapped[str] = mapped_column(String(400), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="recebido")
    tipo_documental: Mapped[str | None] = mapped_column(String(60))  # classificação (ex.: certidao_obito)
    metodo_extracao: Mapped[str | None] = mapped_column(String(40))
    paginas: Mapped[int | None] = mapped_column(Integer)
    erro: Mapped[str | None] = mapped_column(Text)
    origem: Mapped[str] = mapped_column(String(20), nullable=False, default="solicitacao")
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    processado_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    solicitacao: Mapped[Solicitacao] = relationship(back_populates="documentos")


class DadoExtraido(UUIDPk, Base):
    """Um registro por campo/trecho extraído, com rastreabilidade (arquivo, página, linha, trecho)."""

    __tablename__ = "dados_extraidos"
    __table_args__ = (
        CheckConstraint("tipo IN ('texto','tabela','campo','transcricao','registro')", name="tipo_dado"),
        {"schema": SCHEMA_OP},
    )

    solicitacao_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_SOL, ondelete="CASCADE"), index=True, nullable=False)
    documento_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(f"{SCHEMA_OP}.solicitacao_documentos.id", ondelete="CASCADE"), index=True)
    tipo: Mapped[str] = mapped_column(String(20), nullable=False)
    campo: Mapped[str | None] = mapped_column(String(80))
    valor: Mapped[str | None] = mapped_column(Text)
    valor_normalizado: Mapped[str | None] = mapped_column(Text)
    pagina: Mapped[int | None] = mapped_column(Integer)
    linha: Mapped[int | None] = mapped_column(Integer)
    trecho: Mapped[str | None] = mapped_column(Text)
    metodo: Mapped[str] = mapped_column(String(40), nullable=False)
    corrigido_por_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(FK_USR, ondelete="SET NULL"))
    corrigido_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    valor_original: Mapped[str | None] = mapped_column(Text)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Verificacao(UUIDPk, Base):
    __tablename__ = "verificacoes"
    __table_args__ = (
        CheckConstraint("resultado IN ('conforme','nao_conforme','inconclusivo')", name="resultado_verif"),
        {"schema": SCHEMA_OP},
    )

    solicitacao_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_SOL, ondelete="CASCADE"), index=True, nullable=False)
    execucao_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), index=True)
    codigo: Mapped[str] = mapped_column(String(60), nullable=False)
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    resultado: Mapped[str] = mapped_column(String(20), nullable=False)
    detalhe: Mapped[str | None] = mapped_column(Text)
    fonte: Mapped[str | None] = mapped_column(String(300))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Pendencia(UUIDPk, Base):
    __tablename__ = "pendencias"
    __table_args__ = (
        CheckConstraint("tipo IN ('documento_ausente','dado_ausente','inconsistencia','evidencia_insuficiente',"
                        "'arquivo_ilegivel','transcricao_indisponivel','duplicidade','revisao_humana')", name="tipo_pend"),
        CheckConstraint("situacao IN ('aberta','resolvida','cancelada')", name="situacao_pend"),
        UniqueConstraint("solicitacao_id", "chave", name="uq_pendencia_chave"),
        {"schema": SCHEMA_OP},
    )

    solicitacao_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_SOL, ondelete="CASCADE"), index=True, nullable=False)
    chave: Mapped[str] = mapped_column(String(120), nullable=False)  # idempotência: mesma pendência não duplica
    tipo: Mapped[str] = mapped_column(String(40), nullable=False)
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    fonte: Mapped[str | None] = mapped_column(String(300))
    visivel_cidadao: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    situacao: Mapped[str] = mapped_column(String(20), nullable=False, default="aberta")
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)
    resolvida_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class HistoricoSolicitacao(UUIDPk, Base):
    __tablename__ = "historico_solicitacoes"
    __table_args__ = {"schema": SCHEMA_OP}

    solicitacao_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_SOL, ondelete="CASCADE"), index=True, nullable=False)
    de_situacao: Mapped[str | None] = mapped_column(String(30))
    para_situacao: Mapped[str] = mapped_column(String(30), nullable=False)
    evento: Mapped[str] = mapped_column(String(60), nullable=False)
    descricao: Mapped[str] = mapped_column(Text, nullable=False)
    visivel_cidadao: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    usuario_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(FK_USR, ondelete="SET NULL"))
    ator: Mapped[str] = mapped_column(String(20), nullable=False, default="sistema")  # cidadao|analista|revisor|agente|sistema
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True, nullable=False)


class Complementacao(UUIDPk, Base):
    __tablename__ = "complementacoes"
    __table_args__ = {"schema": SCHEMA_OP}

    solicitacao_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_SOL, ondelete="CASCADE"), index=True, nullable=False)
    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_USR, ondelete="RESTRICT"), nullable=False)
    texto: Mapped[str] = mapped_column(Text, nullable=False)
    dados: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class Notificacao(UUIDPk, Base):
    __tablename__ = "notificacoes"
    __table_args__ = {"schema": SCHEMA_OP}

    usuario_id: Mapped[uuid.UUID] = mapped_column(ForeignKey(FK_USR, ondelete="CASCADE"), index=True, nullable=False)
    titulo: Mapped[str] = mapped_column(String(160), nullable=False)
    mensagem: Mapped[str] = mapped_column(Text, nullable=False)
    link: Mapped[str | None] = mapped_column(String(300))
    lida: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    criado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


class TarefaProcessamento(UUIDPk, Timestamps, Base):
    """Fila persistente de tarefas: idempotência, tentativas e retomada segura após falha/reinício."""

    __tablename__ = "tarefas_processamento"
    __table_args__ = (
        CheckConstraint("situacao IN ('pendente','executando','concluida','falha','cancelada')", name="situacao_tarefa"),
        {"schema": SCHEMA_OP},
    )

    tipo: Mapped[str] = mapped_column(String(40), nullable=False)
    chave_idempotencia: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    solicitacao_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(FK_SOL, ondelete="CASCADE"), index=True)
    referencia_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    situacao: Mapped[str] = mapped_column(String(20), nullable=False, default="pendente", index=True)
    tentativas: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_tentativas: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    ultimo_erro: Mapped[str | None] = mapped_column(Text)
    etapa_atual: Mapped[str | None] = mapped_column(String(60))
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    iniciada_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    concluida_em: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ParametroAplicacao(Base):
    __tablename__ = "parametros_aplicacao"
    __table_args__ = {"schema": SCHEMA_OP}

    chave: Mapped[str] = mapped_column(String(80), primary_key=True)
    valor: Mapped[dict] = mapped_column(JSONB, nullable=False)
    descricao: Mapped[str] = mapped_column(String(300), nullable=False)
    atualizado_por_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey(FK_USR, ondelete="SET NULL"))
    atualizado_em: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False)
