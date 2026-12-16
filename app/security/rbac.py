"""Perfis e permissões (RBAC). A matriz é a fonte única de verdade; o banco é semeado a partir dela.

O protótipo acadêmico tem apenas Cidadão e Gestor (painel). O gestor reúne as operações
internas, mas toda publicação continua exigindo uma decisão humana explícita sobre a versão atual.
"""

from __future__ import annotations

from enum import StrEnum


class Perfil(StrEnum):
    CIDADAO = "CIDADAO"
    GESTOR = "GESTOR"


class P(StrEnum):
    SOLICITACAO_CRIAR = "solicitacao:criar"
    SOLICITACAO_LER_PROPRIA = "solicitacao:ler_propria"
    SOLICITACAO_LER_ATRIBUIDA = "solicitacao:ler_atribuida"
    SOLICITACAO_LER_TODAS = "solicitacao:ler_todas"
    SOLICITACAO_COMPLEMENTAR = "solicitacao:complementar"
    SOLICITACAO_ATRIBUIR = "solicitacao:atribuir"
    SOLICITACAO_REPROCESSAR = "solicitacao:reprocessar"
    DADOS_CORRIGIR = "dados:corrigir"
    MINUTA_EDITAR = "minuta:editar"
    MINUTA_LER = "minuta:ler"
    REVISAO_INDIVIDUAL_DECIDIR = "revisao_individual:decidir"
    CHAT_USAR = "chat:usar"
    DASHBOARD_VER = "dashboard:ver"
    RELATORIO_SOLICITAR = "relatorio:solicitar"
    RELATORIO_LER = "relatorio:ler"
    RELATORIO_REVISAR = "relatorio:revisar"
    USUARIO_GERENCIAR = "usuario:gerenciar"
    SERVICO_CONFIGURAR = "servico:configurar"
    ACERVO_GERENCIAR = "acervo:gerenciar"
    ACERVO_LER = "acervo:ler"
    IA_ADMINISTRAR = "ia:administrar"
    AUDITORIA_LER = "auditoria:ler"
    PROCESSAMENTO_MONITORAR = "processamento:monitorar"
    PARAMETROS_CONFIGURAR = "parametros:configurar"


MATRIZ: dict[Perfil, set[P]] = {
    Perfil.CIDADAO: {P.SOLICITACAO_CRIAR, P.SOLICITACAO_LER_PROPRIA, P.SOLICITACAO_COMPLEMENTAR, P.CHAT_USAR},
    Perfil.GESTOR: set(P) - {P.SOLICITACAO_CRIAR},
}

DESCRICOES_PERFIS = {
    Perfil.CIDADAO: "Cidadão (servidor, aposentado, pensionista, dependente ou responsável legal)",
    Perfil.GESTOR: "Gestor (painel)",
}


def permissoes_de(perfis: list[str] | set[str]) -> set[str]:
    resultado: set[str] = set()
    for p in perfis:
        try:
            resultado |= {str(x) for x in MATRIZ[Perfil(p)]}
        except ValueError:
            continue
    return resultado
