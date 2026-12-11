"""Importa todos os modelos para registro no metadata (Alembic autogenerate)."""

from app.models.acervo import ChunkDocumento, DocumentoAcervo, Embedding, VersaoDocumento
from app.models.auditoria import EventoAuditoria, ExecucaoAgente, ExecucaoFerramenta
from app.models.chat import Conversa, Mensagem
from app.models.gestao import RelatorioGerencial, RevisaoRelatorio, SnapshotIndicadores
from app.models.inteligencia import (
    DemoExecucao,
    EventoAgente,
    JobWorkflow,
    MemoriaAgente,
    MonitorInstitucional,
)
from app.models.operacional import (
    Complementacao,
    DadoExtraido,
    HistoricoSolicitacao,
    Notificacao,
    ParametroAplicacao,
    Pendencia,
    ProtocoloSequencia,
    Servico,
    Solicitacao,
    SolicitacaoDocumento,
    TarefaProcessamento,
    Verificacao,
)
from app.models.revisao import MinutaIndividual, RespostaAprovada, RevisaoIndividual
from app.models.usuarios import Perfil, Permissao, RefreshToken, TokenRecuperacaoSenha, Usuario

__all__ = [
    "DemoExecucao", "EventoAgente", "JobWorkflow", "MemoriaAgente", "MonitorInstitucional",
    "ChunkDocumento", "Complementacao", "Conversa", "DadoExtraido", "DocumentoAcervo", "Embedding", "EventoAuditoria",
    "ExecucaoAgente", "ExecucaoFerramenta", "HistoricoSolicitacao", "Mensagem", "MinutaIndividual", "Notificacao",
    "ParametroAplicacao", "Pendencia", "Perfil", "Permissao", "ProtocoloSequencia", "RefreshToken", "RelatorioGerencial",
    "RespostaAprovada", "RevisaoIndividual", "RevisaoRelatorio", "Servico", "SnapshotIndicadores", "Solicitacao",
    "SolicitacaoDocumento", "TarefaProcessamento", "TokenRecuperacaoSenha", "Usuario", "Verificacao", "VersaoDocumento",
]
