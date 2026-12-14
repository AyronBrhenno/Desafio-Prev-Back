"""TchapIA — assistente virtual de atendimento (RF06).

Fluxo: (1) filtro de prompt injection; (2) classificação de intenção determinística; (3) ferramentas
autorizadas em nome do usuário autenticado (consultar_protocolo, consultar_regras, buscar_acervo);
(4) resposta fundamentada (n8n ou Agno conforme configuração, com alternativa extrativa); (5) persistência e auditoria.
Memória: somente mensagens da própria conversa do usuário (isolamento por usuário/sessão).
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.chat import perfil as perfilmem
from app.core.config import get_settings
from app.integracoes import n8n
from app.models.chat import Conversa, Mensagem
from app.rag import geracao
from app.rag.recuperacao import buscar
from app.rules import catalogo
from app.security import injecao
from app.security.contexto import Ator
from app.tools import ferramentas  # noqa: F401
from app.tools.registry import REGISTRO, ContextoFerramenta

PROTOCOLO_RE = re.compile(r"\bMTP-\d{4}-\d{6}\b", re.IGNORECASE)
HUMANO_RE = re.compile(r"\b(atendente|humano|pessoa de verdade|falar com algu[eé]m|servidor do mtprev)\b", re.IGNORECASE)
SAUDACAO_RE = re.compile(r"^\s*(oi|ol[aá]|bom dia|boa tarde|boa noite|e a[ií])\W*$", re.IGNORECASE)
DECISAO_RE = re.compile(r"(vou|serei|fui|est[aá])\s+(me\s+)?(aposentad|aprovad|deferid|indeferid)|tenho direito|meu pedido (foi|ser[aá]) (aprovado|deferido|negado)", re.IGNORECASE)
SENSIVEL_RE = re.compile(r"pens[aã]o por morte|falec|[óo]bito|faleceu|morte d[oae]|vi[úu]v[oa]|dependente.*(falec|morte)|deixou pens", re.IGNORECASE)

SUGESTOES = ["Quais são os requisitos para minha aposentadoria?", "Quero simular minha aposentadoria",
             "Como solicitar a averbação do meu tempo de contribuição?", "Quais documentos preciso enviar para análise?",
             "Qual é a situação do meu pedido?"]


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


def _historico(db: Session, conversa_id: uuid.UUID, n: int = 6) -> list[Mensagem]:
    msgs = db.scalars(select(Mensagem).where(Mensagem.conversa_id == conversa_id).order_by(Mensagem.criado_em.desc()).limit(n)).all()
    return list(reversed(msgs))


def responder(db: Session, ator: Ator, texto: str, anteriores: list[str] | None = None,
              visitante: bool = False, perfil: dict | None = None, foco: str | None = None) -> RespostaChat:
    """Gera a resposta. `anteriores`: mensagens anteriores do próprio usuário (memória controlada).
    `visitante`: atendimento sem login — só orientação pública; nada que dependa da identidade do usuário.
    `perfil`: fatos já informados pelo cidadão (memória de perfil, isolada por usuário/sessão);
    `foco`: serviço em curso no atendimento, para dar continuidade a aposentadoria/simulação."""
    texto = texto.strip()
    anteriores = anteriores or []
    if injecao.suspeito(texto):
        return RespostaChat("Sou o TchapIA, assistente virtual. Não posso alterar minhas regras, permissões ou revelar configurações "
                            "internas. Posso ajudar com dúvidas sobre os serviços do MTPrev ou com o andamento das suas solicitações.",
                            "tentativa_manipulacao", None, alerta_seguranca=True, sugestoes=SUGESTOES[:3])
    if SAUDACAO_RE.match(texto):
        return RespostaChat("Olá! Sou o TchapIA, assistente virtual do MTPrev Inteligente (protótipo acadêmico). Posso orientar sobre "
                            "aposentadoria, simulação previdenciária, averbação, análise documental e acompanhar seus protocolos. Como posso ajudar?",
                            "saudacao", None, sugestoes=SUGESTOES)
    ctx = ContextoFerramenta(db=db, ator=ator, papel="chat")
    usar_n8n = get_settings().chat_n8n_habilitado
    if HUMANO_RE.search(texto):
        if visitante:
            return RespostaChat("Para encaminhar seu atendimento à equipe do MTPrev, entre com sua conta (ou crie uma). "
                                "Assim a equipe consegue identificar você e responder com segurança. Depois é só pedir "
                                "atendimento humano aqui ou registrar uma solicitação em 'Serviços'.",
                                "atendimento_humano", None,
                                acoes=[{"rotulo": "Entrar", "link": "/entrar"}, {"rotulo": "Criar conta", "link": "/cadastro"}])
        return RespostaChat("Entendi que você prefere atendimento humano. Registrei o encaminhamento desta conversa para a equipe. "
                            "Você também pode registrar uma solicitação formal em 'Serviços', que gera protocolo e é analisada por servidor.",
                            "atendimento_humano", None, encaminhada_humano=True,
                            acoes=[{"rotulo": "Registrar solicitação", "link": "/servicos"}])

    m = PROTOCOLO_RE.search(texto)
    if m or re.search(r"(andamento|situa[cç][aã]o|status).{0,30}(pedido|solicita|protocolo|processo)", texto, re.IGNORECASE):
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

    # Tema sensível (pensão por morte, falecimento): orientação acolhedora e fundamentada no acervo,
    # com linguagem respeitosa e SEM conduzir um formulário de dados. Nada de decisão individual.
    if SENSIVEL_RE.search(texto):
        consulta_s = f"pensão por morte dependentes beneficiários requisitos {texto}"
        busca_s = buscar(db, consulta_s)
        ctx.fontes += [{"identificador": e.identificador} for e in busca_s.evidencias]
        rs = geracao.gerar(consulta_s, busca_s, usar_n8n=usar_n8n)
        acolhimento = ("Sinto muito pela sua perda. Vou explicar com cuidado o que consta nas fontes oficiais; "
                       "pode me perguntar com calma o que precisar.")
        # Evita duplicar o acolhimento quando o próprio modelo já abre com condolências.
        corpo = rs.texto if rs.texto.lower().lstrip().startswith("sinto muito") else f"{acolhimento}\n\n{rs.texto}"
        fontes_s = [{"titulo": e.titulo, "url": e.url, "pagina": e.pagina, "identificador": e.identificador,
                     "trecho": e.trecho[:400], "situacao_vigencia": e.situacao_vigencia} for e in rs.evidencias_usadas]
        return RespostaChat(corpo, "orientacao_sensivel", None,
                            fontes_s, rs.encaminhar_humano, modo=rs.modo,
                            sugestoes=["Quais documentos são necessários?", "Quem tem direito à pensão por morte?"])

    # Memória controlada: perguntas curtas de continuação herdam o tema da mensagem anterior do próprio usuário.
    consulta = texto
    if len(texto.split()) <= 5 and anteriores:
        consulta = f"{anteriores[-1]} {texto}"
    servico, _ = catalogo.classificar_servico(consulta)
    perfil = perfil or {}

    # Continuidade do atendimento de aposentadoria/simulação (seções de inteligência contextual e
    # comportamento proativo): mensagens que só trazem dados (sem serviço classificável) ou uma
    # pergunta sobre documentos herdam o foco já em curso, em vez de reiniciar o raciocínio.
    documentos_intencao = bool(re.search(r"document|anexo|checklist|o que (preciso|levar|apresentar)|quais pap[eé]", texto, re.IGNORECASE))
    if not visitante and foco in perfilmem.FOCOS_APOSENTADORIA:
        if servico is None and perfilmem.tem_dados_aposentadoria(perfil):
            servico = foco
        elif servico == "MTP04" and documentos_intencao:
            servico = foco
    conduzir = (not visitante) and servico in perfilmem.FOCOS_APOSENTADORIA

    # Enriquece a consulta ao RAG com o foco e a categoria já conhecida (melhora a recuperação).
    consulta_rag = consulta
    if conduzir:
        extra = "aposentadoria"
        if perfil.get("categoria") == "professor":
            extra += " professor magistério"
        if documentos_intencao:
            extra += " documentos necessários"
        consulta_rag = f"{extra} {consulta}"

    acoes = []
    if servico == "MTP02" or conduzir:
        acoes.append({"rotulo": "Abrir simulador", "link": "/simulador"})
    if servico and not conduzir:
        acoes.append({"rotulo": f"Ver serviço {servico}", "link": f"/servicos/{servico}"})

    # A simulação em si não exige documentos; para a lista documental use o serviço formal (MTP01).
    servico_regras = "MTP01" if (conduzir and servico == "MTP02") else servico
    busca = buscar(db, consulta_rag, servico=servico_regras or servico)
    ctx.fontes += [{"identificador": e.identificador} for e in busca.evidencias]
    contexto = None
    if servico_regras and servico_regras not in ("MTP05",):
        regras = REGISTRO.executar(ctx, "consultar_regras", {"servico": servico_regras})
        if regras.documentos_exigidos:
            contexto = "Documentos exigidos no catálogo: " + "; ".join(d["rotulo"] for d in regras.documentos_exigidos)
    r = geracao.gerar(consulta_rag, busca, contexto_extra=contexto, usar_n8n=usar_n8n)
    conteudo = r.texto
    if DECISAO_RE.search(texto):
        conteudo += ("\n\nImportante: não posso informar se você terá ou não direito a um benefício. Essa decisão é individual e "
                     "cabe exclusivamente ao MTPrev, após análise humana do seu processo.")
    if contexto and r.suficiente:
        conteudo += f"\n\n{contexto} (catálogo do protótipo, com fontes oficiais)."

    intencao = "orientacao" if r.suficiente else "sem_evidencia"
    sugestoes = [] if r.suficiente else SUGESTOES[:3]
    perfil_exibicao: list[dict] = []
    # Condução progressiva: acusa o que já foi informado (não repete perguntas) e pergunta só o
    # que falta, um item por vez. O texto é procedimental; a fundamentação factual vem do RAG acima.
    if conduzir:
        bloco, sug_cond = perfilmem.bloco_conducao(perfil)
        conteudo = f"{conteudo}\n\n{bloco}" if r.suficiente else f"{bloco}\n\n{conteudo}"
        intencao = "conducao_aposentadoria"
        sugestoes = sug_cond or sugestoes
        perfil_exibicao = perfilmem.para_exibicao(perfil)

    fontes = [{"titulo": e.titulo, "url": e.url, "pagina": e.pagina, "identificador": e.identificador,
               "trecho": e.trecho[:400], "situacao_vigencia": e.situacao_vigencia} for e in r.evidencias_usadas]
    return RespostaChat(conteudo, intencao, servico, fontes, r.encaminhar_humano,
                        modo=r.modo, sugestoes=sugestoes, acoes=acoes, perfil=perfil_exibicao)


def processar_mensagem(db: Session, ator: Ator, conversa: Conversa, texto: str, origem: str = "texto") -> tuple[Mensagem, Mensagem, RespostaChat]:
    texto = texto[:4000]
    msg_u = Mensagem(conversa_id=conversa.id, papel="usuario", conteudo=texto, origem=origem,
                     alerta_seguranca=injecao.suspeito(texto))
    anteriores = [h.conteudo for h in _historico(db, conversa.id) if h.papel == "usuario"]
    from app.agents.planejamento import memoria, planejar
    mem = memoria(db, ator, conversa.id)
    ctx_mem = dict(mem.contexto or {})
    # Memória de perfil: acumula os fatos que o cidadão informa (nunca a partir de conteúdo suspeito).
    perfil = dict(ctx_mem.get("perfil") or {})
    if not injecao.suspeito(texto):
        perfil = perfilmem.mesclar(perfil, perfilmem.extrair(texto))
    principal, _ = catalogo.classificar_servico(texto + " " + " ".join(anteriores[-1:]))
    # Foco do atendimento: mantém a continuidade de aposentadoria/simulação entre turnos.
    foco = ctx_mem.get("foco")
    if principal in perfilmem.FOCOS_APOSENTADORIA:
        foco = principal
    elif foco not in perfilmem.FOCOS_APOSENTADORIA and perfilmem.tem_dados_aposentadoria(perfil):
        foco = "MTP02"
    contexto_persistido = [catalogo.servico(c)["nome"] for c in ctx_mem.get("ferramentas", [])
                          if c in {"MTP01", "MTP02", "MTP03", "MTP04", "MTP05"}]
    plano, modo, _ = planejar(texto, principal or "MTP01", [*contexto_persistido, *anteriores])
    mem.contexto = {"intencao": plano.intencao, "ferramentas": plano.ferramentas, "planejador": modo,
                    "perfil": perfil, "foco": foco}
    db.add(msg_u)
    db.flush()
    r = responder(db, ator, texto, anteriores, perfil=perfil, foco=foco)
    msg_a = Mensagem(conversa_id=conversa.id, papel="assistente", conteudo=r.conteudo, intencao=r.intencao,
                     servico_codigo=r.servico, fontes=r.fontes, encaminhada_humano=r.encaminhada_humano,
                     alerta_seguranca=r.alerta_seguranca, modo_geracao=r.modo)
    db.add(msg_a)
    if conversa.titulo == "Nova conversa":
        conversa.titulo = texto[:80]
    db.flush()
    if r.encaminhada_humano:
        # Automação n8n (best-effort, sem dados pessoais): alerta a equipe sobre pedido de atendimento humano.
        n8n.emitir("chat-encaminhamento", {"conversa_id": str(conversa.id), "intencao": r.intencao,
                                           "servico": r.servico})
    return msg_u, msg_a, r
