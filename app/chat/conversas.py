"""TchapIA — assistente virtual de atendimento (RF06).

Fluxo: (1) filtro de prompt injection; (2) classificação de intenção determinística; (3) ferramentas
autorizadas em nome do usuário autenticado (consultar_protocolo, consultar_regras, buscar_acervo);
(4) resposta fundamentada (n8n ou Agno conforme configuração, com alternativa extrativa); (5) persistência e auditoria.
Memória: somente mensagens da própria conversa do usuário (isolamento por usuário/sessão).
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.chat import beneficios, encaminhamento, formularios, navegacao
from app.chat import perfil as perfilmem
from app.core.config import get_settings
from app.core.errors import NaoEncontrado
from app.integracoes import n8n
from app.models.chat import Conversa, Mensagem
from app.rag import geracao
from app.rag.recuperacao import buscar
from app.repositories import solicitacoes
from app.rules import aposentadoria as regras_aposentadoria
from app.rules import catalogo
from app.schemas.chat import FormularioChat, NavegacaoChat, RascunhoSolicitacaoChat
from app.security import injecao, moderacao
from app.security.contexto import Ator
from app.services import metricas_chat
from app.security.rbac import P
from app.tools import ferramentas  # noqa: F401
from app.tools.registry import REGISTRO, ContextoFerramenta

PROTOCOLO_RE = navegacao.PROTOCOLO
CODIGO_SERVICO_RE = re.compile(r"\bMTP0[1-5]\b", re.IGNORECASE)
ANDAMENTO_RE = re.compile(r"(andamento|situa[cç][aã]o|status).{0,30}(pedido|solicita|protocolo|processo)", re.IGNORECASE)
SAUDACAO_RE = re.compile(r"^\s*(oi|ol[aá]|bom dia|boa tarde|boa noite|e a[ií])\W*$", re.IGNORECASE)
DECISAO_RE = re.compile(r"(vou|serei|fui|est[aá])\s+(me\s+)?(aposentad|aprovad|deferid|indeferid)|tenho direito|meu pedido (foi|ser[aá]) (aprovado|deferido|negado)", re.IGNORECASE)
REQUISITOS_RE = re.compile(r"\b(requisit\w*|regras?|criterios?|condicoes|idade|contribuicao|quando|precis\w*|direito)\b")
OUTRA_MODALIDADE_RE = re.compile(r"\b(compulsoria|incapacidade|invalidez|deficiencia)\b")
AVERBACAO_RE = re.compile(r"\b(averb\w*|ctc|certidao de tempo de contribuicao)\b")
ANALISE_DOCUMENTAL_RE = re.compile(r"\banalise documental\b")
PAGINA_REQUERIMENTOS = "https://www.mtprev.mt.gov.br/requerimentos-de-protocolo"
MAGISTERIO_RE = re.compile(r"\b(professor\w*|magisterio|docencia|docentes?)\b")
TRANSICAO_RE = re.compile(r"\b(transicao|transicoes|pedagios?|pontuacao|pontos)\b")
REGRAS_TRANSICAO_RE = re.compile(r"\bregras? de transicao\W*$")
PONTUACAO_RE = re.compile(r"\b(pontuacao|pontos)\b")
VALOR_PONTOS_RE = re.compile(r"\b(20\d{2}|quantos|pontuacao minima|pontos minimos|qual (e )?a pontuacao)\b")
OUTRA_CATEGORIA_RE = re.compile(r"\b(polici\w*|nocivos?|socioeducativ\w*)\b")

SUGESTOES = ["Quero preparar meu pedido de aposentadoria", "Quero simular minha aposentadoria",
             "Quero solicitar averbação", "Quero fazer análise documental", "Abra minhas solicitações"]


@dataclass
class RespostaChat:
    conteudo: str
    intencao: str
    servico: str | None
    fontes: list[dict] = field(default_factory=list)
    encaminhada_humano: bool = False
    alerta_seguranca: bool = False
    modo: str = "deterministico"
    sugestoes: list[str] = field(default_factory=list)
    acoes: list[dict] = field(default_factory=list)
    perfil: list[dict] = field(default_factory=list)
    navegacao: NavegacaoChat | None = None
    formulario: FormularioChat | None = None
    jornada: dict | None = None


def _historico(db: Session, conversa_id: uuid.UUID, n: int = 6) -> list[Mensagem]:
    msgs = db.scalars(select(Mensagem).where(Mensagem.conversa_id == conversa_id).order_by(Mensagem.criado_em.desc()).limit(n)).all()
    return list(reversed(msgs))


def _servico_explicito(texto: str) -> str | None:
    codigos = set(CODIGO_SERVICO_RE.findall(texto.upper()))
    return next(iter(codigos)) if len(codigos) == 1 else None


def _classificar_consulta(consulta: str) -> str | None:
    if codigo := _servico_explicito(consulta):
        return codigo
    normalizada = catalogo.normalizar(consulta)
    if ANALISE_DOCUMENTAL_RE.search(normalizada):
        return "MTP04"
    if AVERBACAO_RE.search(normalizada):
        return "MTP03"
    servico, _ = catalogo.classificar_servico(normalizada)
    if TRANSICAO_RE.search(normalizada) and (
        servico in perfilmem.FOCOS_APOSENTADORIA
        or (servico is None and (MAGISTERIO_RE.search(normalizada) or REGRAS_TRANSICAO_RE.search(normalizada)))
    ):
        return "MTP02"
    return servico


def _fontes_publicas(resposta: geracao.RespostaFundamentada) -> list[dict]:
    return [{"titulo": e.titulo, "url": e.url, "pagina": e.pagina, "identificador": e.identificador,
             "trecho": e.trecho[:400], "situacao_vigencia": e.situacao_vigencia} for e in resposta.evidencias_usadas]


def _contexto_formulario(mensagens: list[str], anterior: dict | None = None) -> dict:
    anterior = anterior or {}
    dados = dict(anterior.get("dados", {}))
    descricoes = dict(anterior.get("descricoes", {}))
    servico = anterior.get("servico")
    for mensagem in mensagens:
        if injecao.suspeito(mensagem):
            continue
        servico = navegacao.servico_mencionado(mensagem) or servico
        novos = navegacao.extrair(mensagem)
        if descricao := novos.pop("descricao", ""):
            descricoes[servico or "geral"] = descricao
        dados.update(novos)
    return {"dados": dados, "descricoes": descricoes, "servico": servico}


def _abrir_pagina(db: Session, ator: Ator, texto: str, contexto: dict, visitante: bool,
                 formulario: FormularioChat | None = None) -> RespostaChat | None:
    pedido = navegacao.destino(texto, formulario.servico if formulario else contexto["servico"])
    if not pedido:
        return None
    rota, rotulo, servico = pedido
    if not visitante and not ator.tem(P.SOLICITACAO_CRIAR) and rota.startswith(("/servicos", "/solicitacoes/nova")):
        return RespostaChat("Os serviços do portal são exclusivos da conta de cidadão.", "acesso_restrito", None)
    if protocolo := PROTOCOLO_RE.search(texto):
        if visitante:
            rota = f"/minhas-solicitacoes?busca={protocolo.group().upper()}"
        else:
            try:
                sol = solicitacoes.obter_por_protocolo(db, ator, protocolo.group())
            except NaoEncontrado:
                return RespostaChat("Não encontrei esse protocolo entre as suas solicitações.", "andamento", "MTP05")
            rota, rotulo = f"/solicitacoes/{sol.id}", "Ver protocolo"
    rascunho = None
    if servico and rota.startswith("/solicitacoes/nova?"):
        if formulario and servico == formulario.servico:
            confirmados = formularios.valores_confirmados(formulario)
            dados = navegacao.rascunho(servico, confirmados, confirmados.get("descricao", ""))
        else:
            descricoes = contexto["descricoes"]
            dados = navegacao.rascunho(servico, contexto["dados"], descricoes.get(servico, descricoes.get("geral", "")))
        if formulario and servico == formulario.servico:
            dados["jornada_id"] = formulario.jornada_id
        if dados["campos"] or dados["descricao"] or dados.get("jornada_id"):
            rascunho = RascunhoSolicitacaoChat.model_validate(dados)
    conteudo = "Vou abrir o formulário para você." if rota.startswith("/solicitacoes/nova") else f"Vou abrir {rotulo}."
    if rascunho:
        conteudo = "Separei o que você me contou no formulário. Confira os dados e complete o que faltar antes de enviar."
    jornada = ({"id": str(rascunho.jornada_id), "servico": servico, "etapa": "aberto_portal"}
               if rascunho and rascunho.jornada_id else None)
    return RespostaChat(conteudo, "navegacao", servico, acoes=[{"rotulo": rotulo, "link": rota}],
                        navegacao=NavegacaoChat(destino=rota, rascunho=rascunho), jornada=jornada)


def _alerta_linguagem() -> RespostaChat:
    return RespostaChat(moderacao.AVISO, "linguagem_ofensiva", None, alerta_seguranca=True)


def _oferecer_atendimento(resposta: RespostaChat, oferecer: bool) -> RespostaChat:
    if oferecer:
        resposta.conteudo += "\n\nSe quiser abrir um protocolo, escolha “Quero atendimento humano”."
        resposta.sugestoes.insert(0, encaminhamento.PEDIR_ATENDIMENTO)
    return resposta


def responder(db: Session, ator: Ator, texto: str, anteriores: list[str] | None = None,
              visitante: bool = False, perfil: dict | None = None, foco: str | None = None,
              contexto_formulario: dict | None = None, formulario: FormularioChat | None = None) -> RespostaChat:
    """Gera a resposta. `anteriores`: mensagens anteriores do próprio usuário (memória controlada).
    `visitante`: atendimento sem login — só orientação pública; nada que dependa da identidade do usuário.
    `perfil`: fatos já informados pelo cidadão (memória de perfil, isolada por usuário/sessão);
    `foco`: serviço em curso no atendimento, para dar continuidade a aposentadoria/simulação."""
    texto = texto.strip()
    if moderacao.contem_ofensa(texto):
        return _alerta_linguagem()
    texto = texto[:4000]
    anteriores = anteriores or []
    pode_usar_servicos = visitante or ator.tem(P.SOLICITACAO_CRIAR)
    if not pode_usar_servicos:
        formulario = None
    if injecao.suspeito(texto):
        return RespostaChat("Sou o TchapIA, assistente virtual. Não posso alterar minhas regras, permissões ou revelar configurações "
                            "internas. Posso ajudar com dúvidas sobre os serviços do MTPrev ou com o andamento das suas solicitações.",
                            "tentativa_manipulacao", None, alerta_seguranca=True,
                            sugestoes=SUGESTOES[:3] if pode_usar_servicos else [])
    if SAUDACAO_RE.match(texto):
        if not pode_usar_servicos:
            return RespostaChat("Olá! Sou o TchapIA. Posso tirar dúvidas sobre previdência. Como posso ajudar?",
                                "saudacao", None)
        return RespostaChat("Olá! Sou o TchapIA. Posso tirar uma dúvida, ajudar a preparar um formulário "
                            "ou te levar às suas solicitações. O que você gostaria de fazer?",
                            "saudacao", None, sugestoes=SUGESTOES)
    if re.fullmatch(r"(?:muito )?obrigad[oa][.! ]*|valeu[.! ]*", texto, re.IGNORECASE):
        sugestoes = [formularios.CONTINUAR, formularios.ABRIR] if formulario else []
        return RespostaChat("Por nada! Se precisar de mais alguma coisa, estou por aqui.", "agradecimento",
                            formulario.servico if formulario else None, sugestoes=sugestoes)
    if encaminhamento.solicitado(texto):
        anterior = encaminhamento.contexto_anterior(anteriores)
        servico = (_classificar_consulta(anterior) if anterior else None) or foco
        if visitante:
            return RespostaChat("Para registrar seu pedido de atendimento humano e receber um protocolo, "
                                "entre com sua conta de cidadão ou crie uma conta.",
                                "atendimento_humano", servico)
        if not pode_usar_servicos:
            return RespostaChat("Use uma conta de cidadão para registrar um pedido de atendimento humano.",
                                "atendimento_humano", servico)
        return RespostaChat("Entendi que você prefere atendimento humano.", "atendimento_humano",
                            servico, encaminhada_humano=True)

    normalizado = catalogo.normalizar(texto)
    if formulario or navegacao.COMANDO.match(normalizado) or formularios.INICIAR.match(normalizado):
        contexto_formulario = contexto_formulario or _contexto_formulario([*anteriores, texto])
        if pode_usar_servicos and not (PROTOCOLO_RE.search(texto) or ANDAMENTO_RE.search(texto) or beneficios.pensao(texto)
                or DECISAO_RE.search(texto)):
            if passo := formularios.avancar(texto, formulario, contexto_formulario):
                intencao = "formulario" if passo.formulario else "formulario_cancelado"
                servico = passo.formulario.servico if passo.formulario else None
                atual = passo.formulario or formulario
                jornada = None
                if atual:
                    valores = formularios.valores_confirmados(atual)
                    completo = bool(atual.descricao) and all(
                        c["nome"] in valores for c in catalogo.servico(atual.servico)["campos"] if c["obrigatorio"]
                    )
                    jornada = {"id": str(atual.jornada_id), "servico": atual.servico,
                               "etapa": "cancelado" if not passo.formulario else "preenchendo",
                               "completo": completo}
                return RespostaChat(passo.texto, intencao, servico, sugestoes=passo.sugestoes,
                                    formulario=passo.formulario, jornada=jornada)
        if abertura := _abrir_pagina(db, ator, texto, contexto_formulario, visitante, formulario):
            return abertura
    ctx = ContextoFerramenta(db=db, ator=ator, papel="chat")
    usar_n8n = get_settings().chat_n8n_habilitado
    m = PROTOCOLO_RE.search(texto)
    if m or ANDAMENTO_RE.search(texto):
        if visitante:
            return RespostaChat("Para consultar o andamento de protocolos e solicitações, entre com sua conta. Por segurança, "
                                "só mostro protocolos do próprio usuário autenticado. Enquanto isso, posso tirar dúvidas "
                                "gerais sobre os serviços do MTPrev.", "andamento", "MTP05",
                                acoes=[{"rotulo": "Entrar", "link": "/entrar"}, {"rotulo": "Criar conta", "link": "/cadastro"}])
        if not m:
            return RespostaChat("Para consultar o andamento, informe o número do protocolo no formato MTP-AAAA-NNNNNN. "
                                "Você também pode ver todos os seus protocolos em 'Minhas solicitações'.", "andamento", "MTP05",
                                acoes=[{"rotulo": "Minhas solicitações", "link": "/minhas-solicitacoes"}])
        try:
            p = REGISTRO.executar(ctx, "consultar_protocolo", {"protocolo": m.group().upper()})
        except Exception:
            return RespostaChat("Não encontrei esse protocolo entre as suas solicitações. Por segurança, só consulto protocolos "
                                "do próprio usuário autenticado.", "andamento", "MTP05")
        etapas = "\n".join(f"• {e['data'][:10]} — {e['descricao']}" for e in p.ultimas_etapas[:3])
        pend = ("\nPendências abertas:\n" + "\n".join(f"• {x}" for x in p.pendencias_abertas)) if p.pendencias_abertas else ""
        resp = ("A resposta aprovada já está disponível na página do protocolo." if p.resposta_disponivel
                else "Ainda não há resposta aprovada; decisões só são comunicadas após revisão humana.")
        return RespostaChat(f"Protocolo {p.protocolo} ({p.servico}) — situação: {p.situacao_rotulo}.\nÚltimas etapas:\n{etapas}{pend}\n{resp}",
                            "andamento", "MTP05", acoes=[{"rotulo": "Ver protocolo", "link": "/minhas-solicitacoes"}])

    # Perguntas curtas herdam o tema anterior quando não abrem outro serviço ou benefício.
    consulta = texto
    servico_explicito = _servico_explicito(texto)
    servico = servico_explicito or _classificar_consulta(texto)
    if (not servico_explicito and len(texto.split()) <= 5 and anteriores and servico in (None, "MTP04")
            and not (beneficios.pensao(texto) or beneficios.incapacidade(texto))):
        consulta = f"{anteriores[-1]} {texto}"
        servico = _classificar_consulta(consulta)

    if beneficios.pensao(consulta):
        r = beneficios.orientar_pensao(db, texto, consulta, usar_n8n)
        resposta = RespostaChat(r.texto, "orientacao_sensivel", None, _fontes_publicas(r), modo=r.modo,
                               sugestoes=["Quais documentos são necessários?", "Quem pode solicitar a pensão por morte?"])
        return _oferecer_atendimento(resposta, pode_usar_servicos and not r.suficiente)
    if beneficios.incapacidade(consulta):
        r = beneficios.orientar_incapacidade(db, texto, consulta, usar_n8n)
        resposta = RespostaChat(r.texto, "orientacao" if r.suficiente else "sem_evidencia", "MTP01", _fontes_publicas(r),
                               modo=r.modo, acoes=[{"rotulo": "Consultar orientação oficial",
                                                    "link": beneficios.PAGINA_INCAPACIDADE}])
        return _oferecer_atendimento(resposta, pode_usar_servicos and not r.suficiente)

    perfil = perfil or {}

    # Continuidade do atendimento de aposentadoria/simulação (seções de inteligência contextual e
    # comportamento proativo): mensagens que só trazem dados (sem serviço classificável) ou uma
    # pergunta sobre documentos herdam o foco já em curso, em vez de reiniciar o raciocínio.
    documentos_intencao = bool(re.search(
        r"document|anexo|checklist|o que (levar|apresentar|preciso (enviar|levar|apresentar))|quais pap[eé]",
        texto, re.IGNORECASE))
    if not visitante and foco in perfilmem.FOCOS_APOSENTADORIA:
        if servico is None and perfilmem.tem_dados_aposentadoria(perfil):
            servico = foco
        elif servico == "MTP04" and documentos_intencao and not servico_explicito:
            servico = foco
    conduzir = (not visitante) and servico in perfilmem.FOCOS_APOSENTADORIA

    # Enriquece a consulta ao RAG com o foco e a categoria já conhecida (melhora a recuperação).
    consulta_rag = consulta
    if servico_explicito:
        consulta_rag = f"{catalogo.servico(servico_explicito)['nome']} {consulta_rag}"
    if conduzir:
        extra = "aposentadoria"
        if perfil.get("categoria") == "professor":
            extra += " professor magistério"
        if documentos_intencao:
            extra += " documentos necessários"
        consulta_rag = f"{extra} {consulta_rag}"

    consulta_normalizada = catalogo.normalizar(consulta)
    magisterio = bool(MAGISTERIO_RE.search(consulta_normalizada)) or (
        conduzir and perfil.get("categoria") == "professor")
    transicao = bool(TRANSICAO_RE.search(consulta_normalizada))
    requisitos = servico in perfilmem.FOCOS_APOSENTADORIA and not documentos_intencao and bool(
        magisterio or transicao or REQUISITOS_RE.search(catalogo.normalizar(texto)))
    outra_modalidade = OUTRA_MODALIDADE_RE.search(consulta_normalizada)
    fontes_regras = ()
    urls_fontes = ()
    recorte_fonte = None
    orientacao = None
    analise_sem_referencia = False
    if requisitos:
        consulta_rag += " requisitos de elegibilidade condições da aposentadoria"
        if transicao:
            consulta_rag += " regra de transição pontuação pedágio data de ingresso"
        if magisterio:
            consulta_rag += " aposentadoria voluntária professores magistério ensino fundamental e médio"
        elif not transicao and not outra_modalidade:
            consulta_rag += " voluntária idade mínima tempo de contribuição serviço público cargo regra geral"
        fontes_regras = (regras_aposentadoria.FONTE,)
        if not (outra_modalidade or OUTRA_CATEGORIA_RE.search(consulta_normalizada) or magisterio or transicao):
            recorte_fonte = (regras_aposentadoria.FONTE, (regras_aposentadoria.REGRA_GERAL["geral"]["pagina"],))
        if not outra_modalidade and not OUTRA_CATEGORIA_RE.search(consulta_normalizada) and (magisterio or transicao):
            categoria = "professor" if magisterio else "geral"
            paginas = (regras_aposentadoria.TRANSICAO_PONTOS[categoria]["pagina"],)
            pede_total = PONTUACAO_RE.search(consulta_normalizada) and VALOR_PONTOS_RE.search(consulta_normalizada)
            if magisterio or pede_total:
                paginas += (regras_aposentadoria.PAGINAS_PONTUACAO[categoria],)
            if not transicao:
                paginas = (regras_aposentadoria.REGRA_GERAL[categoria]["pagina"], *paginas)
            recorte_fonte = (regras_aposentadoria.FONTE, paginas)
        orientacao = (
            "Responda sobre requisitos de elegibilidade. Identifique a modalidade ou a regra à qual cada "
            "requisito pertence. Regras para perfis diferentes podem coexistir. Apresente os requisitos "
            "gerais apoiados nas fontes e pergunte apenas pelo dado que falta para orientar o próximo passo. "
            "Quando a modalidade não for especificada, comece pela aposentadoria voluntária e indique que "
            "o enquadramento depende do perfil. Não use documentos do requerimento como requisitos de elegibilidade. "
            "Dê pontuações anuais apenas se a pergunta pedir. Use a linha do ano e da categoria na tabela, cite-a "
            "e não extrapole a pontuação a partir do resumo da regra. Indique conflito quando os trechos "
            "discordarem sobre a mesma regra, categoria e ano relevantes para a pergunta. Em perguntas "
            "gerais de transição, explique as modalidades que as fontes sustentam e ressalve que o perfil "
            "do servidor determina o enquadramento."
        )
        if magisterio and not transicao and not outra_modalidade:
            orientacao += " Apresente a regra geral do magistério e indique quando há regras de transição, se ambas constarem."
        if servico == "MTP02":
            orientacao += (
                " Quando a pergunta for sobre uma regra usada na simulação, explique a regra com as citações "
                "da cartilha. A explicação geral pode ser dada sem os dados do cidadão e sem produzir uma "
                "simulação individual. Qualquer cálculo individual depende do simulador e do perfil informado."
            )
    elif servico == "MTP02":
        campos = ", ".join(c["rotulo"] for c in catalogo.servico("MTP02")["campos"] if c["obrigatorio"])
        consulta_rag += " aposentadoria voluntária idade tempo de contribuição serviço público tempo no cargo data de ingresso"
        recorte_fonte = (regras_aposentadoria.FONTE, (
            regras_aposentadoria.REGRA_GERAL["geral"]["pagina"], regras_aposentadoria.TRANSICAO_PONTOS["geral"]["pagina"],
        ))
        orientacao = (
            f"Os campos obrigatórios verificados do formulário do protótipo são {campos}. "
            "Ao explicar como simular, descreva esses campos como dados do formulário do protótipo. "
            "Cite a cartilha para explicar por que idade, ingresso e tempos são relevantes nas regras "
            "previdenciárias. A cartilha não precisa listar os campos do protótipo para sustentar a explicação "
            "das regras. Aproveite os trechos que respondem parte da pergunta e indique o que depende do perfil."
        )
    elif servico == "MTP04":
        referencia = ("MTP03" if AVERBACAO_RE.search(consulta_normalizada) else
                      "MTP01" if re.search(r"\b(?:aposent\w*|mtp01)\b", consulta_normalizada) else None)
        analise_sem_referencia = referencia is None
        urls_fontes = tuple(f["url"] for f in catalogo.servico(referencia)["fontes"]) if referencia else (PAGINA_REQUERIMENTOS,)
        consulta_rag += " requerimentos formulários lista de documentos exigidos para o serviço"
        orientacao = (
            "No protótipo, a análise documental confere a documentação segundo o serviço de referência, "
            "aposentadoria ou averbação, e indica pendências para revisão humana. Use esse contexto para explicar o "
            "funcionamento do protótipo. Cite os trechos oficiais ao orientar sobre onde consultar os requerimentos "
            "ou quais documentos compõem a lista do serviço identificado. Se o serviço de referência não estiver "
            "claro, peça que o cidadão escolha entre aposentadoria e averbação. Não atribua ao portal do MTPrev o "
            "funcionamento interno do protótipo e não declare a validade dos documentos."
        )
        if analise_sem_referencia:
            orientacao += (
                " Para explicar o serviço em geral, use a descrição verificada acima e cite a página de "
                "requerimentos como referência para encontrar os formulários oficiais. A página não precisa "
                "descrever o protótipo para sustentar esse próximo passo. Dê essa orientação parcial mesmo "
                "quando não for possível listar os documentos específicos sem identificar o serviço."
            )
    elif servico == "MTP03":
        consulta_rag += " averbação de tempo de contribuição certidão CTC regime de origem procedimento Portal do Servidor"
        fontes_regras = tuple(f["id"] for f in (catalogo.servico("MTP03") or {}).get("fontes", []))
        orientacao = (
            "Identifique a etapa solicitada na pergunta. Distinga a emissão da CTC pelo regime de origem do "
            "pedido de averbação ao MTPrev. Apresente o procedimento ou os documentos sustentados pelos trechos. "
            "Quando a pergunta for sobre averbação, evite listar requisitos de aposentadoria."
        )

    acoes = []
    if pode_usar_servicos and (servico == "MTP02" or conduzir):
        acoes.append({"rotulo": "Abrir simulador", "link": "/solicitacoes/nova?servico=MTP02"})
    if pode_usar_servicos and servico and not conduzir:
        acoes.append({"rotulo": f"Ver serviço {servico}", "link": f"/servicos/{servico}"})

    # A simulação em si não exige documentos; para a lista documental use o serviço formal (MTP01).
    servico_regras = "MTP01" if (conduzir and servico == "MTP02") else servico
    servico_busca = "MTP01" if requisitos or servico == "MTP02" else servico_regras
    restringir = requisitos or servico in ("MTP02", "MTP03")
    busca = buscar(db, consulta_rag, servico=servico_busca, restringir_servico=restringir,
                   fontes_prioritarias=fontes_regras, recorte_fonte=recorte_fonte, urls_fontes=urls_fontes)
    if recorte_fonte and not busca.suficiente:
        busca = buscar(db, consulta_rag, servico=servico_busca, restringir_servico=restringir,
                       fontes_prioritarias=fontes_regras)
    ctx.fontes += [{"identificador": e.identificador} for e in busca.evidencias]
    contexto = None
    if servico_regras and servico_regras != "MTP05" and orientacao is None:
        regras = REGISTRO.executar(ctx, "consultar_regras", {"servico": servico_regras})
        if regras.documentos_exigidos:
            contexto = "Documentos exigidos no catálogo: " + "; ".join(d["rotulo"] for d in regras.documentos_exigidos)
    r = geracao.gerar(consulta if orientacao else consulta_rag, busca,
                     contexto_extra=orientacao or contexto, usar_n8n=usar_n8n,
                     consulta_extrativa=consulta_rag, servico_codigo=servico)
    if analise_sem_referencia and not r.suficiente and busca.suficiente:
        fonte = next((e for e in busca.evidencias if e.url == PAGINA_REQUERIMENTOS), None)
        if fonte:
            r = geracao.RespostaFundamentada(
                "A análise documental do protótipo confere o que você anexou com a lista do serviço escolhido "
                "e indica pendências para revisão humana. Consulte os formulários na página de requerimentos "
                "do MTPrev. Você quer conferir os documentos de aposentadoria ou de averbação?",
                [fonte], True, False, "deterministico", r.modelo,
            )
    conteudo = r.texto
    if DECISAO_RE.search(texto):
        conteudo += ("\n\nImportante: não posso informar se você terá ou não direito a um benefício. Essa decisão é individual e "
                     "cabe exclusivamente ao MTPrev, após análise humana do seu processo.")
    intencao = "orientacao" if r.suficiente else "sem_evidencia"
    sugestoes = SUGESTOES[:3] if pode_usar_servicos and not r.suficiente else []
    perfil_exibicao: list[dict] = []
    # Condução progressiva: acusa o que já foi informado (não repete perguntas) e pergunta só o
    # que falta, um item por vez. O texto é procedimental; a fundamentação factual vem do RAG acima.
    if conduzir:
        bloco, sug_cond = perfilmem.bloco_conducao(perfil)
        conteudo = f"{conteudo}\n\n{bloco}" if r.suficiente else f"{bloco}\n\n{conteudo}"
        intencao = "conducao_aposentadoria"
        sugestoes = sug_cond or sugestoes
        perfil_exibicao = perfilmem.para_exibicao(perfil)
    if formulario:
        sugestoes = [formularios.CONTINUAR, formularios.ABRIR]

    resposta = RespostaChat(conteudo, intencao, servico, _fontes_publicas(r), modo=r.modo,
                           sugestoes=sugestoes, acoes=acoes, perfil=perfil_exibicao)
    return _oferecer_atendimento(resposta, pode_usar_servicos and not r.suficiente)


def _persistir_troca(db: Session, msg_u: Mensagem, r: RespostaChat) -> Mensagem:
    msg_a = Mensagem(conversa_id=msg_u.conversa_id, papel="assistente", conteudo=r.conteudo, intencao=r.intencao,
                     servico_codigo=r.servico, fontes=r.fontes, encaminhada_humano=r.encaminhada_humano,
                     alerta_seguranca=r.alerta_seguranca, modo_geracao=r.modo)
    db.add_all([msg_u, msg_a])
    db.flush()
    return msg_a


def processar_mensagem(db: Session, ator: Ator, conversa: Conversa, texto: str, origem: str = "texto") -> tuple[Mensagem, Mensagem, RespostaChat]:
    if moderacao.contem_ofensa(texto):
        msg_u = Mensagem(conversa_id=conversa.id, papel="usuario", conteudo="[Mensagem bloqueada por linguagem ofensiva.]",
                         origem=origem, alerta_seguranca=True)
        r = _alerta_linguagem()
        return msg_u, _persistir_troca(db, msg_u, r), r
    texto = texto[:4000]
    msg_u = Mensagem(conversa_id=conversa.id, papel="usuario", conteudo=texto, origem=origem,
                     alerta_seguranca=injecao.suspeito(texto))
    from app.agents.planejamento import memoria, planejar
    mem = memoria(db, ator, conversa.id)
    ctx_mem = dict(mem.contexto or {})
    contexto_anterior = ctx_mem.get("formulario")
    pediu_atendimento = encaminhamento.solicitado(texto)
    historico = _historico(db, conversa.id, n=6 if contexto_anterior and not pediu_atendimento else 80)
    historico = [h for h in historico if not h.alerta_seguranca and not (
        h.papel == "usuario" and moderacao.contem_ofensa(h.conteudo)
    )]
    anteriores = [h.conteudo for h in historico[-6:] if h.papel == "usuario"]
    if pediu_atendimento:
        anteriores = [h.conteudo for h in historico if h.papel == "usuario"]
    # Memória de perfil: acumula os fatos que o cidadão informa (nunca a partir de conteúdo suspeito).
    perfil = dict(ctx_mem.get("perfil") or {})
    if not injecao.suspeito(texto):
        perfil = perfilmem.mesclar(perfil, perfilmem.extrair(texto))
    principal = _classificar_consulta(texto + " " + " ".join(anteriores[-1:]))
    # Foco do atendimento: mantém a continuidade de aposentadoria/simulação entre turnos.
    foco = ctx_mem.get("foco")
    if principal in perfilmem.FOCOS_APOSENTADORIA:
        foco = principal
    elif foco not in perfilmem.FOCOS_APOSENTADORIA and perfilmem.tem_dados_aposentadoria(perfil):
        foco = "MTP02"
    mensagens_formulario = [h.conteudo for h in historico if h.papel == "usuario"] if not contexto_anterior else []
    contexto_formulario = _contexto_formulario([*mensagens_formulario, texto], contexto_anterior)
    formulario = FormularioChat.model_validate(ctx_mem["preenchimento"]) if ctx_mem.get("preenchimento") else None
    r = responder(db, ator, texto, anteriores, perfil=perfil, foco=foco, contexto_formulario=contexto_formulario,
                  formulario=formulario)
    r.encaminhada_humano = pediu_atendimento and r.encaminhada_humano
    if r.encaminhada_humano:
        assunto = encaminhamento.contexto_anterior(anteriores) or texto
        sol = encaminhamento.registrar(db, ator, conversa, assunto, r.conteudo, r.servico)
        r.conteudo += "\n\n" + encaminhamento.confirmacao(sol)
        r.acoes = [{"rotulo": f"Acompanhar {sol.protocolo}", "link": f"/solicitacoes/{sol.id}"}]
    if r.intencao not in {"navegacao", "formulario", "formulario_cancelado", "agradecimento", "saudacao", "atendimento_humano"}:
        contexto_persistido = [catalogo.servico(c)["nome"] for c in ctx_mem.get("ferramentas", [])
                              if c in {"MTP01", "MTP02", "MTP03", "MTP04", "MTP05"}]
        inicio_plano = time.perf_counter()
        plano, modo, consumo = planejar(texto, principal or "MTP01", [*contexto_persistido, *anteriores])
        metricas_chat.registrar("planejamento_chat", inicio_plano, consumo.get("modelo"),
                               consumo.get("tokens_entrada"), consumo.get("tokens_saida"))
        ctx_mem.update(intencao=plano.intencao, ferramentas=plano.ferramentas, planejador=modo)
    if r.formulario:
        ctx_mem["preenchimento"] = r.formulario.model_dump(mode="json")
    elif r.intencao == "formulario_cancelado":
        ctx_mem.pop("preenchimento", None)
    mem.contexto = {**ctx_mem, "perfil": perfil, "foco": foco, "formulario": contexto_formulario}
    if conversa.titulo == "Nova conversa":
        conversa.titulo = texto[:80]
    msg_a = _persistir_troca(db, msg_u, r)
    if r.encaminhada_humano:
        # Automação n8n (best-effort, sem dados pessoais): alerta a equipe sobre pedido de atendimento humano.
        n8n.emitir("chat-encaminhamento", {"conversa_id": str(conversa.id), "intencao": r.intencao,
                                           "servico": r.servico})
    return msg_u, msg_a, r
