"""Operações determinísticas de processamento usadas pelas ferramentas do agente (RF02, RF03, RF10).

Todas são idempotentes: reexecutar após falha não duplica dados extraídos, pendências ou minutas.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.ai import llm
from app.core.config import get_settings
from app.domain.dicionario import (
    DadoVerificado,
    DicionarioResposta,
    FonteItem,
    PendenciaItem,
    ResultadoProposto,
    VerificacaoItem,
)
from app.models.operacional import (
    Complementacao,
    DadoExtraido,
    Pendencia,
    Solicitacao,
    SolicitacaoDocumento,
    Verificacao,
)
from app.models.revisao import MinutaIndividual
from app.processors import extracao
from app.processors.normalizacao import chave_canonica, normalizar_valor, validar_campo
from app.rag import geracao, recuperacao
from app.rules import catalogo
from app.security import injecao
from app.services import storage

log = logging.getLogger("mtprev.processamento")


# ---------------------------------------------------------------- extração
def extrair_documento(db: Session, documento_id: uuid.UUID) -> dict:
    doc = db.get(SolicitacaoDocumento, documento_id)
    if doc is None:
        raise ValueError("Documento inexistente.")
    if doc.status in ("processado", "rejeitado"):
        return {"documento_id": str(doc.id), "status": doc.status, "reaproveitado": True,
                "tipo_documental": doc.tipo_documental, "metodo": doc.metodo_extracao}
    doc.status = "processando"
    db.flush()
    conteudo = storage.ler(doc.caminho_storage)
    if hashlib.sha256(conteudo).hexdigest() != doc.sha256:
        doc.status, doc.erro = "erro", "Falha de integridade: hash do original não confere."
        return {"documento_id": str(doc.id), "status": "erro", "erro": doc.erro}
    res = extracao.extrair(doc.formato, conteudo, get_settings().ocr_idioma, doc.nome_original)
    db.execute(delete(DadoExtraido).where(DadoExtraido.documento_id == doc.id))  # reexecução limpa parciais
    for t in res.trechos:
        tipo = {"tabela": "tabela", "registro": "campo" if t.campo else "registro", "transcricao": "transcricao"}.get(t.tipo, "texto")
        campo = chave_canonica(t.campo) if (t.campo and tipo == "campo") else t.campo
        valor = t.texto.split(":", 1)[1].strip() if (tipo == "campo" and ":" in t.texto) else None
        db.add(DadoExtraido(solicitacao_id=doc.solicitacao_id, documento_id=doc.id, tipo=tipo, campo=campo,
                            valor=valor, valor_normalizado=normalizar_valor(campo, valor) if (campo and valor) else None,
                            pagina=t.pagina, linha=t.linha, trecho=t.texto[:4000], metodo=t.metodo))
    doc.metodo_extracao = res.metodo
    doc.paginas = res.paginas
    doc.tipo_documental = catalogo.classificar_tipo_documental(res.texto, doc.nome_original) if res.texto else None
    doc.processado_em = datetime.now(UTC)
    doc.erro = res.erro or ("; ".join(res.avisos)[:2000] if res.avisos else None)
    doc.status = "erro" if (res.erro and not res.trechos) else "processado"
    db.flush()
    return {"documento_id": str(doc.id), "status": doc.status, "metodo": res.metodo, "trechos": len(res.trechos),
            "tipo_documental": doc.tipo_documental, "avisos": res.avisos[:10], "erro": res.erro,
            "suspeita_injecao": injecao.suspeito(res.texto)}


# ---------------------------------------------------------------- validação
def consolidar_dados(db: Session, sol: Solicitacao) -> dict[str, DadoVerificado]:
    """Formulário + complementações + campos extraídos de arquivos estruturados (com origem). Nada é inferido."""
    cfg = catalogo.servico(sol.categoria) or {"campos": []}
    nomes = {c["nome"] for c in cfg["campos"]}
    for cod in (sol.dados_informados or {}).get("servicos_adicionais", []):
        nomes.update(c["nome"] for c in (catalogo.servico(cod) or {"campos": []})["campos"])
    dados: dict[str, DadoVerificado] = {}
    for k, v in (sol.dados_informados or {}).items():
        if k in nomes and v not in (None, ""):
            dados[k] = DadoVerificado(valor=v, origem="formulario")
    for comp in db.scalars(select(Complementacao).where(Complementacao.solicitacao_id == sol.id).order_by(Complementacao.criado_em)):
        for k, v in (comp.dados or {}).items():
            if k in nomes and v not in (None, ""):
                dados[k] = DadoVerificado(valor=v, origem="complementacao")
    extraidos = db.execute(select(DadoExtraido, SolicitacaoDocumento.nome_original).join(SolicitacaoDocumento)
                           .where(DadoExtraido.solicitacao_id == sol.id, DadoExtraido.tipo == "campo",
                                  DadoExtraido.campo.in_(nomes), SolicitacaoDocumento.status == "processado")).all()
    for de, nome_doc in extraidos:
        if de.campo not in dados or de.corrigido_por_id:
            dados[de.campo] = DadoVerificado(valor=de.valor_normalizado or de.valor,
                                             origem="correcao_gestor" if de.corrigido_por_id else "documento",
                                             documento=nome_doc, pagina=de.pagina, linha=de.linha, trecho=(de.trecho or "")[:300])
    return dados


def validar_dados(db: Session, sol: Solicitacao, execucao_id: uuid.UUID | None = None) -> dict:
    cfg = catalogo.servico(sol.categoria) or {"campos": [], "regras": []}
    dados = consolidar_dados(db, sol)
    db.execute(delete(Verificacao).where(Verificacao.solicitacao_id == sol.id))
    itens: list[VerificacaoItem] = []
    for c in cfg["campos"]:
        d = dados.get(c["nome"])
        msg = validar_campo(c["tipo"], d.valor if d else None, c.get("opcoes"))
        if msg == "ausente":
            if c.get("obrigatorio"):
                itens.append(VerificacaoItem(codigo=f"CAMPO_{c['nome'].upper()}", descricao=f"Campo obrigatório: {c['rotulo']}",
                                             resultado="nao_conforme", detalhe="Não informado.", fonte="catalogo"))
            continue
        itens.append(VerificacaoItem(codigo=f"CAMPO_{c['nome'].upper()}", descricao=f"Campo: {c['rotulo']}",
                                     resultado="nao_conforme" if msg else "conforme", detalhe=msg, fonte="catalogo"))
    # regras de consistência e de conteúdo documental
    ini, fim = dados.get("periodo_inicio"), dados.get("periodo_fim")
    if sol.categoria == "MTP03" and ini and fim and not any(validar_campo("data", d.valor) for d in (ini, fim)):
        a, b = normalizar_valor("periodo_inicio", str(ini.valor)), normalizar_valor("periodo_fim", str(fim.valor))
        itens.append(VerificacaoItem(codigo="R03-PERIODO", descricao="Fim do período posterior ao início",
                                     resultado="conforme" if a < b else "nao_conforme", detalhe=f"{a} → {b}", fonte="regra-de-consistencia"))
    textos_por_tipo: dict[str, str] = {}
    for doc in db.scalars(select(SolicitacaoDocumento).where(SolicitacaoDocumento.solicitacao_id == sol.id,
                                                              SolicitacaoDocumento.status == "processado")):
        texto = " ".join(t for t in db.scalars(select(DadoExtraido.trecho).where(DadoExtraido.documento_id == doc.id)) if t)
        textos_por_tipo[doc.tipo_documental or "?"] = textos_por_tipo.get(doc.tipo_documental or "?", "") + " " + texto
    for r in cfg.get("regras", []):
        termos = r.get("verificacao_texto")
        if not termos:
            continue
        alvo = catalogo.normalizar(textos_por_tipo.get("ctc", ""))
        if not alvo.strip():
            itens.append(VerificacaoItem(codigo=r["codigo"], descricao=r["descricao"], resultado="inconclusivo",
                                         detalhe="Documento correspondente não disponível para conferência.", fonte=r["fonte"]))
        else:
            ok = any(catalogo.normalizar(t) in alvo for t in termos)
            itens.append(VerificacaoItem(codigo=r["codigo"], descricao=r["descricao"],
                                         resultado="conforme" if ok else "inconclusivo",
                                         detalhe=None if ok else "Termo esperado não localizado no texto extraído — conferir manualmente.",
                                         fonte=r["fonte"]))
    if sol.categoria_sugerida and sol.categoria_sugerida != sol.categoria:
        itens.append(VerificacaoItem(codigo="CLASSIFICACAO", descricao="Coerência entre serviço escolhido e descrição",
                                     resultado="inconclusivo",
                                     detalhe=f"A descrição sugere {sol.categoria_sugerida}; serviço escolhido: {sol.categoria}.",
                                     fonte="classificador"))
    for i in itens:
        db.add(Verificacao(solicitacao_id=sol.id, execucao_id=execucao_id, codigo=i.codigo, descricao=i.descricao,
                           resultado=i.resultado, detalhe=i.detalhe, fonte=i.fonte))
    db.flush()
    return {"dados": {k: v.model_dump() for k, v in dados.items()}, "verificacoes": [i.model_dump() for i in itens],
            "nao_conformes": sum(1 for i in itens if i.resultado == "nao_conforme")}


def verificar_duplicidade(db: Session, sol: Solicitacao) -> dict:
    """Detecta documentos repetidos (mesmo SHA-256 em outras solicitações do mesmo cidadão) e pedidos em aberto do mesmo serviço."""
    shas = [d.sha256 for d in sol.documentos if d.status != "rejeitado"]
    docs_rep = []
    if shas:
        docs_rep = db.execute(select(SolicitacaoDocumento.nome_original, Solicitacao.protocolo).join(Solicitacao)
                              .where(SolicitacaoDocumento.sha256.in_(shas), Solicitacao.id != sol.id,
                                     Solicitacao.solicitante_id == sol.solicitante_id)).all()
    abertas = db.execute(select(Solicitacao.id, Solicitacao.protocolo).where(
        Solicitacao.solicitante_id == sol.solicitante_id, Solicitacao.categoria == sol.categoria, Solicitacao.id != sol.id,
        Solicitacao.situacao.notin_(["RESPONDIDA"]), Solicitacao.criado_em < sol.criado_em)).all()
    if abertas and not sol.possivel_duplicata_de:
        sol.possivel_duplicata_de = abertas[0][0]
    return {"documentos_repetidos": [{"arquivo": n, "protocolo": p} for n, p in docs_rep],
            "solicitacoes_abertas_mesmo_servico": [p for _, p in abertas]}


# ---------------------------------------------------------------- pendências
def pendencias_requisitos(codigo: str, valores: dict, tipos_presentes: set[str | None]) -> dict:
    """Aplica os mesmos requisitos à solicitação e às ferramentas especializadas."""
    atuais = {}
    for campo in catalogo.servico(codigo)["campos"]:
        erro = validar_campo(campo["tipo"], valores.get(campo["nome"]), campo.get("opcoes"))
        if erro and (campo["obrigatorio"] or erro != "ausente"):
            atuais[f"campo:{campo['nome']}"] = ("dado_ausente", f"Informe ou corrija: {campo['rotulo']}.", "catalogo", True)
    for req in catalogo.documentos_obrigatorios_faltantes(codigo, valores, tipos_presentes):
        atuais[f"doc:{req['tipo']}"] = ("documento_ausente", f"Documento não identificado: {catalogo.rotulo_tipo(req['tipo'])}.",
                                        req.get("fonte"), True)
    return atuais


def identificar_pendencias(db: Session, sol: Solicitacao) -> dict:
    """Reconcilia pendências (idempotente por chave): cria as novas, resolve as que deixaram de existir."""
    dados_simples = {k: v.valor for k, v in consolidar_dados(db, sol).items()}
    tipos_presentes = {d.tipo_documental for d in sol.documentos if d.status == "processado" and d.tipo_documental}
    atuais = pendencias_requisitos(sol.categoria, dados_simples, tipos_presentes)
    orgao = [catalogo.rotulo_tipo(req["tipo"]) for req in
             catalogo.documentos_obrigatorios_faltantes(sol.categoria, dados_simples, tipos_presentes)
             if req.get("responsavel") == "orgao_origem"]
    for d in sol.documentos:
        if d.status == "erro":
            atuais[f"ilegivel:{d.sha256[:16]}"] = ("arquivo_ilegivel", f"Não foi possível ler o arquivo '{d.nome_original[:80]}'. "
                                                   "Envie uma versão legível.", None, True)
    existentes = {p.chave: p for p in db.scalars(select(Pendencia).where(Pendencia.solicitacao_id == sol.id))}
    agora = datetime.now(UTC)
    for chave, p in existentes.items():
        if p.situacao == "aberta" and chave not in atuais and not chave.startswith(("arquivo_rejeitado:", "revisao:", "analista:")):
            p.situacao, p.resolvida_em = "resolvida", agora
    for chave, (tipo, desc, fonte, visivel) in atuais.items():
        p = existentes.get(chave)
        if p is None:
            db.add(Pendencia(solicitacao_id=sol.id, chave=chave, tipo=tipo, descricao=desc, fonte=fonte, visivel_cidadao=visivel))
        elif p.situacao != "aberta":
            p.situacao, p.resolvida_em = "aberta", None
    db.flush()
    abertas = db.scalars(select(Pendencia).where(Pendencia.solicitacao_id == sol.id, Pendencia.situacao == "aberta")).all()
    bloqueantes = [p for p in abertas if p.visivel_cidadao and p.tipo in ("dado_ausente", "documento_ausente", "arquivo_ilegivel")]
    return {"abertas": [{"tipo": p.tipo, "descricao": p.descricao, "fonte": p.fonte} for p in abertas],
            "bloqueantes": len(bloqueantes), "documentos_orgao_origem": orgao}


# ---------------------------------------------------------------- minuta (RF10)
def _consulta_rag(sol: Solicitacao, codigo: str, cfg: dict) -> str:
    base = {
        "MTP01": "como solicitar aposentadoria voluntária documentos obrigatórios órgão de origem",
        "MTP02": "regras de aposentadoria voluntária idade tempo de contribuição transição",
        "MTP03": "averbação de tempo de contribuição documentação certidão destinação remunerações",
        "MTP04": "documentos necessários conferência checklist instrução do pedido",
        "MTP05": "andamento situação do pedido protocolo acompanhamento",
    }.get(codigo, cfg.get("nome", ""))
    return f"{base}. {sol.descricao[:300]}"


def gerar_minuta(db: Session, sol: Solicitacao, execucao_id: uuid.UUID | None = None, *, evidencias: recuperacao.ResultadoBusca | None = None,
                 simulacao: dict | None = None, analises: list[dict] | None = None) -> dict:
    """Monta o dicionário RF10 e a minuta. Idempotente pelo hash das entradas (não duplica em retomadas)."""
    s = get_settings()
    cfg = catalogo.servico(sol.categoria) or {}
    dados = consolidar_dados(db, sol)
    valores = {k: v.valor for k, v in dados.items()}
    analise_documental = sol.categoria == "MTP04"
    servico_rag = catalogo.referencia_analise_documental(valores) if analise_documental else sol.categoria
    consulta = _consulta_rag(sol, servico_rag or sol.categoria, cfg)
    verifs = [VerificacaoItem(codigo=v.codigo, descricao=v.descricao, resultado=v.resultado, detalhe=v.detalhe, fonte=v.fonte)
              for v in db.scalars(select(Verificacao).where(Verificacao.solicitacao_id == sol.id).order_by(Verificacao.codigo))]
    pend = [PendenciaItem(tipo=p.tipo, descricao=p.descricao, fonte=p.fonte, visivel_cidadao=p.visivel_cidadao)
            for p in db.scalars(select(Pendencia).where(Pendencia.solicitacao_id == sol.id, Pendencia.situacao == "aberta"))]
    if evidencias is None or analise_documental:
        evidencias = recuperacao.buscar(db, consulta, servico=servico_rag,
                                       restringir_servico=sol.categoria in ("MTP02", "MTP04"))
    busca = evidencias
    fontes = [FonteItem(documento_id=e.documento_id, identificador=e.identificador, titulo=e.titulo, url=e.url, pagina=e.pagina,
                        trecho=e.trecho[:1200], situacao_vigencia=e.situacao_vigencia, pontuacao=e.pontuacao) for e in busca.evidencias]
    entrada_hash = hashlib.sha256(json.dumps({
        "dados": {k: v.model_dump() for k, v in dados.items()}, "verifs": [v.model_dump() for v in verifs],
        "pend": [p.model_dump() for p in pend], "fontes": [f.identificador + str(f.pagina) for f in fontes],
        "sim": simulacao, "analises": analises or [], "modelo": llm.nome_modelo(), "prompt": s.versao_prompt}, sort_keys=True, default=str).encode()).hexdigest()
    existente = db.scalar(select(MinutaIndividual).where(MinutaIndividual.solicitacao_id == sol.id,
                                                         MinutaIndividual.hash_entrada == entrada_hash,
                                                         MinutaIndividual.situacao == "aguardando_revisao"))
    if existente:
        return {"minuta_id": str(existente.id), "versao": existente.versao, "reaproveitada": True,
                "cobertura": existente.cobertura_evidencias}

    # Resultado proposto — decidido por regras, nunca pelo modelo.
    bloqueantes = [p for p in pend if p.visivel_cidadao]
    cobertura = "completa" if busca.suficiente and busca.cobertura_termos >= 0.6 else ("parcial" if busca.suficiente else "insuficiente")
    servico_nome = cfg.get("nome", sol.categoria)
    if bloqueantes:
        tipo, resumo = "pendencias_documentais", f"{len(bloqueantes)} pendência(s) identificada(s) para instrução do pedido."
    elif sol.categoria == "MTP02" and simulacao:
        tipo = "simulacao_orientativa" if simulacao.get("situacao") == "concluida" else "encaminhamento_analise_humana"
        resumo = _resumo_simulacao(simulacao)
    elif not busca.suficiente:
        tipo, resumo = "encaminhamento_analise_humana", "Evidência institucional insuficiente para orientação fundamentada; requer análise humana."
    else:
        if catalogo.documentos_exigidos(sol.categoria, valores):
            tipo, resumo = "documentacao_completa", "Documentação exigida identificada e orientação fundamentada nas fontes."
        else:
            tipo, resumo = "orientacao_fundamentada", "Orientação fundamentada nas fontes do serviço."
    contexto = resumo
    if sol.categoria == "MTP02":
        contexto += " A simulação previdenciária exige somente os dados do formulário. Não solicite documentos para a simulação."
    resp = geracao.gerar(consulta, busca, contexto_extra=contexto, formal=True)
    texto = _redigir_minuta(sol, servico_nome, tipo, resumo, pend, resp, simulacao)
    if analises:
        texto += "\n\nAnálises coordenadas pelo MTPREV.AI (sujeitas à aprovação humana):\n" + "\n".join(
            f"{a['servico']}: {a['resumo']}" for a in analises)
    numero = (db.scalar(select(func.max(MinutaIndividual.versao)).where(MinutaIndividual.solicitacao_id == sol.id)) or 0) + 1
    dic = DicionarioResposta(
        protocolo=sol.protocolo, categoria=sol.categoria, servico_nome=servico_nome, dados_extraidos=dados, verificacoes=verifs,
        fontes=fontes, pendencias=pend,
        resultado_proposto=ResultadoProposto(tipo=tipo, resumo=resumo, cobertura_evidencias=cobertura,
                                             detalhes={"simulacao": simulacao} if simulacao else
                                             {"cobertura_termos": busca.cobertura_termos, "motivo_evidencia": busca.motivo}),
        minuta_resposta=texto, versao=numero, gerado_em=datetime.now(UTC), modelo=resp.modelo, versao_prompt=s.versao_prompt,
        execucao_id=str(execucao_id) if execucao_id else None,
        limitacoes=[x for x in [cfg.get("limitacoes"), "Protótipo acadêmico sem integração com sistemas oficiais."] if x])
    if analises and dic.resultado_proposto:
        dic.resultado_proposto.detalhes = {**(dic.resultado_proposto.detalhes or {}), "analises": analises}
    for antiga in db.scalars(select(MinutaIndividual).where(MinutaIndividual.solicitacao_id == sol.id,
                                                            MinutaIndividual.situacao == "aguardando_revisao")):
        antiga.situacao = "substituida"
    m = MinutaIndividual(solicitacao_id=sol.id, versao=numero, dicionario=dic.model_dump(mode="json"), minuta_texto=texto,
                         resultado_proposto=tipo, hash_conteudo=dic.hash_conteudo(), hash_entrada=entrada_hash, autoria="agente",
                         modelo=resp.modelo, versao_prompt=s.versao_prompt, cobertura_evidencias=cobertura, execucao_id=execucao_id)
    db.add(m)
    db.flush()
    return {"minuta_id": str(m.id), "versao": numero, "resultado_proposto": tipo, "cobertura": cobertura,
            "fontes": len(fontes), "modo_geracao": resp.modo, "tokens_entrada": resp.tokens_entrada,
            "tokens_saida": resp.tokens_saida, "custo_estimado_usd": resp.custo_estimado_usd, "reaproveitada": False}


def _resumo_simulacao(sim: dict) -> str:
    if sim.get("situacao") != "concluida":
        return "A simulação não pôde ser concluída com as regras implementadas; requer análise humana."
    partes = []
    for r in sim["regras"]:
        st = "requisitos atendidos na data de referência" if r["atende"] else (
            "inconclusivo (conflito na fonte)" if r["atende"] is None else
            "requisitos não atendidos" + (f"; projeção estimada: {r['projecao_data']}" if r.get("projecao_data") else ""))
        partes.append(f"{r['nome']}: {st}")
    return "; ".join(partes) + "."


def _redigir_minuta(sol: Solicitacao, servico: str, tipo: str, resumo: str, pend: list[PendenciaItem],
                    resp: geracao.RespostaFundamentada, simulacao: dict | None) -> str:
    """Minuta factual montada pela aplicação. O trecho de orientação vem do RAG (LLM ou extrativo) com fontes validadas."""
    linhas = ["Prezado(a) solicitante,", "",
              f"Em atenção ao protocolo {sol.protocolo} ({servico}), informamos o resultado da análise preliminar:", "", resumo, ""]
    if simulacao and simulacao.get("situacao") == "concluida":
        for r in simulacao["regras"]:
            linhas.append(f"• {r['nome']} — {r['fundamento']}")
            for q in r["requisitos"]:
                marca = "atende" if q["atende"] else ("inconclusivo" if q["atende"] is None else "não atende")
                linhas.append(f"   - {q['nome']}: exigido {q['exigido']}; informado {q['informado']} ({marca}; Cartilha p. {q['pagina']})")
        linhas += ["", simulacao["aviso"], ""]
    visiveis = [p for p in pend if p.visivel_cidadao]
    if visiveis:
        linhas.append("Pendências para continuidade:")
        linhas += [f"• {p.descricao}" for p in visiveis]
        linhas.append("")
    if resp.suficiente:
        linhas += ["Orientações com base nas fontes institucionais:", resp.texto, ""]
    else:
        linhas += ["Não foram localizadas evidências institucionais suficientes para orientação conclusiva; "
                   "o pedido será analisado por servidor responsável.", ""]
    linhas += ["Esta resposta não constitui decisão de concessão de benefício. Protótipo acadêmico não oficial.",
               "Atenciosamente, equipe MTPrev Digital."]
    return "\n".join(linhas)


def entrada_simulacao(dados: dict[str, DadoVerificado]) -> dict:
    """Converte dados consolidados no contrato do simulador (a validação ocorre na ferramenta)."""
    v = {k: d.valor for k, d in dados.items()}

    def num(campo: str):
        try:
            return float(str(v.get(campo, "")).replace(",", "."))
        except ValueError:
            return None

    return {"sexo": v.get("sexo"),
            "data_nascimento": normalizar_valor("data_nascimento", str(v.get("data_nascimento", ""))),
            "data_ingresso_servico_publico": normalizar_valor("data_ingresso", str(v.get("data_ingresso_servico_publico", ""))),
            "tempo_contribuicao_anos": num("tempo_contribuicao_anos"), "tempo_servico_publico_anos": num("tempo_servico_publico_anos"),
            "tempo_cargo_anos": num("tempo_cargo_anos"), "categoria_servidor": v.get("categoria_servidor") or "geral"}
