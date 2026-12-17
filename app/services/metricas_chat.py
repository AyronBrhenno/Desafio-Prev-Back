"""Contadores e tempos do turno do chat, sem guardar perguntas ou respostas."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from time import perf_counter

from app.ai import llm

_turno: ContextVar[dict | None] = ContextVar("metricas_chat", default=None)


@contextmanager
def capturar():
    dados = {"etapas": []}
    token = _turno.set(dados)
    inicio = perf_counter()
    try:
        yield dados
    finally:
        dados["duracao_turno_ms"] = round((perf_counter() - inicio) * 1000, 2)
        _turno.reset(token)


def registrar(etapa, inicio, modelo=None, tokens_entrada=None, tokens_saida=None):
    dados = _turno.get()
    if dados is not None:
        dados["etapas"].append({
            "etapa": etapa, "duracao_ms": round((perf_counter() - inicio) * 1000, 2),
            "modelo": modelo, "tokens_entrada": tokens_entrada, "tokens_saida": tokens_saida,
            "custo_estimado_usd": llm.estimar_custo(modelo, tokens_entrada, tokens_saida),
        })


def medir(etapa):
    def instrumentar(funcao):
        @wraps(funcao)
        def executar(*args, **kwargs):
            dados = _turno.get()
            if dados is None:
                return funcao(*args, **kwargs)
            inicio = perf_counter()
            resultado = funcao(*args, **kwargs)
            if etapa == "busca_rag":
                registrar(etapa, inicio)
                if not resultado.suficiente:
                    dados["motivo_fontes"] = "busca_sem_evidencia"
                elif dados.get("motivo_fontes") == "busca_sem_evidencia":
                    dados.pop("motivo_fontes")
            else:
                if resultado.modo in {"llm_rag", "llm_rag_n8n"}:
                    registrar(etapa, inicio, resultado.modelo, resultado.tokens_entrada, resultado.tokens_saida)
                else:
                    registrar("geracao_extrativa" if resultado.modo == "extrativo" else "validacao_evidencia", inicio)
                if resultado.avisos:
                    dados["motivo_fontes"] = "falha_provedor"
                elif not resultado.suficiente and resultado.modo != "sem_evidencia":
                    dados["motivo_fontes"] = {
                        "conflito entre fontes": "conflito_fontes",
                        "referências inválidas": "citacoes_invalidas",
                        "modelo indicou evidência insuficiente": "modelo_sem_evidencia",
                        "nenhuma fonte citada": "modelo_sem_citacoes",
                    }.get(resultado.motivo, "resposta_sem_fonte")
            return resultado
        return executar
    return instrumentar
