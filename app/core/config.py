"""Configuração centralizada (12-factor). Todos os valores vêm de variáveis de ambiente / .env."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

RAIZ_BACKEND = Path(__file__).resolve().parents[2]
MODELO_OPENAI_PADRAO = "gpt-6.2-astra"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Aplicação
    app_nome: str = "MTPrev Digital"
    app_versao: str = "1.0.0"
    ambiente: Literal["desenvolvimento", "teste", "producao"] = "desenvolvimento"
    api_prefixo: str = "/api/v1"
    cors_origens: list[str] = Field(default_factory=lambda: ["http://localhost:5173", "http://localhost:8080"])

    # Banco e fila
    database_url: str = "postgresql+psycopg://mtprev:mtprev@localhost:5432/mtprev"
    redis_url: str = "redis://localhost:6379/0"
    celery_eager: bool = False  # True: executa tarefas no próprio processo (testes / sem worker)

    # Segurança
    jwt_segredo: str = "trocar-em-producao-segredo-de-desenvolvimento-com-64-caracteres-minimo"
    jwt_algoritmo: str = "HS256"
    access_token_minutos: int = 15
    refresh_token_dias: int = 7
    cookie_secure: bool = False  # True em produção (HTTPS)
    rate_limit_login_por_minuto: int = 10
    rate_limit_chat_por_minuto: int = 30

    # Armazenamento
    storage_dir: Path = Path("./storage")
    upload_max_mb: int = 15
    acervo_dir: Path = RAIZ_BACKEND / "dados"

    # IA
    llm_provedor: Literal["nenhum", "openai"] = "nenhum"
    llm_modelo: str = MODELO_OPENAI_PADRAO
    openai_api_key: str | None = None
    embeddings_provedor: Literal["hash", "local", "openai"] = "hash"
    embeddings_modelo: str = "hash-768-v1"
    embeddings_dimensao: int = 768
    embeddings_modelo_dir: Path = RAIZ_BACKEND / ".modelos" / "multilingual-e5-base"
    transcricao_provedor: Literal["nenhum", "openai"] = "nenhum"
    narracao_modelo: str = "gpt-realtime-2.1-mini"
    narracao_voz: Literal["alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse", "marin", "cedar"] = "marin"
    narracao_timeout_s: int = Field(default=120, gt=0, le=300)
    rate_limit_narracao_por_minuto: int = Field(default=10, gt=0)
    ocr_provedor: Literal["nenhum", "openai"] = "nenhum"
    ocr_modelo: str = MODELO_OPENAI_PADRAO
    ocr_idioma: str = "por"
    rag_top_k: int = 8
    rag_score_minimo: float = 0.015  # RRF mínimo do melhor trecho para considerar evidência suficiente
    rag_min_evidencias: int = 1

    # Agente
    agente_max_chamadas: int = 25
    agente_timeout_ferramenta_s: int = 120
    agente_max_tentativas: int = 3
    agente_backoff_base_s: float = 0.5
    versao_prompt: str = "previa-prompts-v1.0"

    # Integração n8n (automações / RF). Eventos de domínio são emitidos para webhooks do n8n
    # (best-effort, sem dados pessoais) e as chamadas de volta do n8n exigem o segredo compartilhado.
    n8n_habilitado: bool = False
    n8n_webhook_base: str | None = None  # ex.: http://n8n:5678/webhook
    n8n_secret: str | None = None
    n8n_timeout_s: float = 3.0
    chat_n8n_habilitado: bool = False
    ai_workflows_n8n: bool = False
    ai_workflow_timeout_s: int = 120
    ai_fallback_local: bool = True
    agente_max_duracao_s: int = 600
    agente_orcamento_usd: float = 0.25
    demonstracao_habilitada: bool = True
    demonstracao_audio_dir: Path = RAIZ_BACKEND / "docs" / "demonstracao"

    # Retenção (dias)
    retencao_conversas_dias: int = 30

    @field_validator("cors_origens", mode="before")
    @classmethod
    def _split(cls, v: object) -> object:
        if isinstance(v, str) and not v.startswith("["):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @property
    def llm_habilitado(self) -> bool:
        return self.llm_provedor != "nenhum"


@lru_cache
def get_settings() -> Settings:
    return Settings()
