from __future__ import annotations

import re
import uuid
from datetime import datetime

from pydantic import BaseModel, field_validator

from app.schemas.comum import Orm


class DocumentoOut(Orm):
    id: uuid.UUID
    nome_original: str
    formato: str
    tamanho_bytes: int
    status: str
    tipo_documental: str | None
    metodo_extracao: str | None
    paginas: int | None
    erro: str | None
    origem: str
    criado_em: datetime
    sha256: str
    pode_remover: bool = False


class PendenciaOut(Orm):
    id: uuid.UUID
    tipo: str
    descricao: str
    fonte: str | None
    situacao: str
    criado_em: datetime
    resolvida_em: datetime | None


class SolicitacaoResumo(BaseModel):
    id: uuid.UUID
    protocolo: str
    categoria: str
    servico_nome: str
    situacao: str
    situacao_rotulo: str
    criado_em: datetime
    atualizado_em: datetime
    responsavel_nome: str | None = None
    solicitante_nome: str | None = None
    pendencias_abertas: int = 0


class SolicitacaoDetalhe(SolicitacaoResumo):
    descricao: str
    dados_informados: dict
    documentos: list[DocumentoOut]
    pendencias: list[PendenciaOut]
    pode_complementar: bool
    resposta_disponivel: bool
    possivel_duplicata: bool = False
    categoria_sugerida: str | None = None


class HistoricoOut(Orm):
    id: uuid.UUID
    de_situacao: str | None
    para_situacao: str
    evento: str
    descricao: str
    ator: str
    criado_em: datetime


class AnexoResultado(BaseModel):
    nome: str
    status: str
    documento_id: str | None = None
    mensagem: str | None = None
    formato: str | None = None


class CriacaoOut(BaseModel):
    solicitacao: SolicitacaoDetalhe
    anexos: list[AnexoResultado]
    criada: bool


class RespostaPublicaOut(BaseModel):
    protocolo: str
    servico: str
    resposta: str
    pendencias: list[str]
    fontes: list[dict]
    versao: int
    aprovada_em: datetime
    aviso: str

    @field_validator("resposta")
    @classmethod
    def formatar_para_cidadao(cls, texto: str) -> str:
        texto = re.sub(r"(?m)^([ \t]*)\*[ \t]+", r"\1• ", texto).replace("*", "")
        texto = re.sub(
            r"(?im)^[ \t]*(?:#{1,6}[ \t]+)?"
            r"Análises coordenadas pelo MTPREV\.AI"
            r"(?:[ \t]*\(sujeitas à aprovação humana\))?[ \t]*:[ \t]*(?:\r?\n|$)",
            "",
            texto,
        )
        texto = re.sub(
            r"(?im)^[ \t]*(?:[-•][ \t]+)?MTP0[1-5][ \t]*:[^\r\n]*(?:\r?\n|$)",
            "",
            texto,
        )
        return re.sub(r"\r?\n(?:[ \t]*\r?\n){2,}", "\n\n", texto).strip()
