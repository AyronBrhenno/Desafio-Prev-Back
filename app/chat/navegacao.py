"""Reconhece pedidos de navegação e extrai dados declarados para o formulário."""

from __future__ import annotations

import re
import unicodedata
from datetime import date

from app.chat import perfil
from app.rules import catalogo
from app.security import injecao

COMANDO = re.compile(
    r"^(?:por favor[, ]+)?(?:(?:eu )?(?:quero|gostaria de) |(?:voce )?pode(?:ria)? |(?:me )?(?:ajude|ajuda) a )?"
    r"(?:me )?"
    r"(?:abrir|abra|abre|acessar|acesse|ver|veja|mostre|mostrar|"
    r"(?:leve|levar|direcione|direcionar)(?: para)?|ir (?:para|em)|"
    r"solicitar|pedir|registrar|criar|preencher|preencha|acompanhar|fazer|dar entrada n[oa])\b"
)
PROTOCOLO = re.compile(r"\bMTP-\d{4}-\d{6}\b", re.IGNORECASE)
SERVICOS = {
    "MTP02": r"simul\w*",
    "MTP04": r"analise documental|conferir (?:a )?documentacao|(?:analisar|conferir) (?:(?:os|meus) )?documentos",
    "MTP01": r"aposentadoria",
    "MTP03": r"averba\w*|averbar|ctc",
    "MTP05": r"consulta de protocolo",
}
PAGINAS = (
    (r"minhas solicitacoes|meus (?:pedidos|protocolos)|(?:minha|meu) (?:solicitacao|pedido|protocolo)"
     r"|solicitacoes|pedidos|protocolos", "/minhas-solicitacoes", "Minhas solicitações"),
    (r"(?:catalogo de |lista de )?servicos", "/servicos", "Serviços"),
    (r"(?:meu )?perfil|minha conta", "/perfil", "Meu perfil"),
    (r"(?:minhas )?notificacoes", "/notificacoes", "Notificações"),
    (r"ajuda|perguntas frequentes", "/ajuda", "Ajuda"),
    (r"(?:politica de )?privacidade", "/privacidade", "Privacidade"),
    (r"acessibilidade", "/acessibilidade", "Acessibilidade"),
    (r"assistente|chat(?:bot)?|tchapia", "/assistente", "Assistente"),
    (r"inicio|pagina inicial|tela inicial|home", "/", "Início"),
    (r"login|entrar", "/entrar", "Entrar"),
    (r"cadastro|criar conta", "/cadastro", "Cadastro"),
    (r"recuperar senha", "/recuperar-senha", "Recuperar senha"),
)


def servico_mencionado(texto: str) -> str | None:
    t = catalogo.normalizar(texto)
    codigo = re.search(r"\bmtp0[1-5]\b", t)
    if codigo:
        return codigo.group().upper()
    # Simulação e análise podem mencionar outro serviço como objeto, por exemplo
    # "simulação da aposentadoria" ou "análise documental de averbação".
    return next((c for c, p in SERVICOS.items() if re.search(rf"\b(?:{p})\b", t)), None)


def destino(texto: str, ultimo_servico: str | None) -> tuple[str, str, str | None] | None:
    t = catalogo.normalizar(texto)
    comando = COMANDO.match(t)
    if not comando:
        return None
    alvo = re.sub(r"^(?:pra|para) mim\s+", "", t[comando.end():].strip())
    if re.match(r"(?:(?:o|a|os|as) )?(?:como|onde|qual|quais|quando|"
                r"requisitos|regras|criterios|documentos necessarios)\b", alvo):
        return None
    if PROTOCOLO.search(alvo):
        return "/minhas-solicitacoes", "Minhas solicitações", "MTP05"
    nova = bool(re.search(r"\b(?:nova solicitacao|novo pedido|formulario)\b", alvo)
                or re.fullmatch(r"(?:uma? )?(?:solicitacao|pedido)", alvo.strip(" .?!")))
    servico = servico_mencionado(alvo)
    # A página de solicitações tem precedência sobre menções a um serviço que
    # qualificam a consulta, como "abra minhas solicitações de averbação".
    if not nova and re.match(
        r"(?:(?:a|o|as|os) )?(?:(?:pagina|tela|andamento|status) d[aeo]s? )?"
        r"(?:minhas? solicitac(?:ao|oes)|meus? (?:pedidos?|protocolos?)|solicitacoes|pedidos)\b", alvo,
    ):
        return "/minhas-solicitacoes", "Minhas solicitações", None
    if servico == "MTP05":
        return "/minhas-solicitacoes", "Minhas solicitações", servico
    if nova or servico:
        codigo = servico or ultimo_servico
        cfg = catalogo.servico(codigo) if codigo else None
        if cfg and re.search(r"\b(?:detalhes|informacoes) (?:d[aeo]|sobre)\b", alvo):
            return f"/servicos/{codigo}", cfg["nome"], None
        if cfg and cfg.get("gera_protocolo", True) and cfg.get("disponibilidade") != "indisponivel":
            return f"/solicitacoes/nova?servico={codigo}", f"Formulário de {cfg['nome']}", codigo
        return "/solicitacoes/nova", "Nova solicitação", None
    alvo = re.sub(r"^(?:(?:a|o|as|os) )?(?:(?:pagina|tela|secao) (?:de |d[ao]s? )?)?", "", alvo)
    alvo = re.sub(r"[, ]*por favor[.?!]*$", "", alvo).strip(" .?!")
    for padrao, rota, rotulo in PAGINAS:
        if re.fullmatch(padrao, alvo):
            return rota, rotulo, None
    return None


MESES = ("janeiro", "fevereiro", "marco", "abril", "maio", "junho", "julho", "agosto", "setembro",
         "outubro", "novembro", "dezembro")
DATA = rf"(\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}/\d{{1,2}}/\d{{4}}|\d{{1,2}} de (?:{'|'.join(MESES)}) de \d{{4}})"
DATAS = {
    "data_nascimento": r"nasci(?: em)?|data de nascimento",
    "data_ingresso_servico_publico": r"data de ingresso no servico publico|(?:ingressei|entrei) no servico publico(?: em)?",
    "data_ingresso_cargo_efetivo": r"data de ingresso no cargo(?: efetivo(?: atual)?)?|(?:ingressei|entrei) no cargo(?: efetivo(?: atual)?)?(?: em)?",
    "periodo_inicio": r"inicio do periodo(?: a averbar)?|periodo inicio",
    "periodo_fim": r"fim do periodo(?: a averbar)?|periodo fim",
}


def data_declarada(valor: str) -> str | None:
    try:
        if "/" in valor:
            dia, mes, ano = map(int, valor.split("/"))
            d = date(ano, mes, dia)
        elif " de " in valor:
            dia, mes, ano = valor.split(" de ")
            d = date(int(ano), MESES.index(mes) + 1, int(dia))
        else:
            d = date.fromisoformat(valor)
        return d.isoformat() if d <= date.today() else None
    except ValueError:
        return None


def extrair(texto: str) -> dict[str, str]:
    if injecao.suspeito(texto):
        return {}
    original = unicodedata.normalize("NFC", texto).strip()
    t = catalogo.normalizar(original)
    if re.match(r"^(?:como|qual|quais|quem|onde|quando)\b", t):
        return {}
    fatos = perfil.extrair(original)
    dados = {k: str(v) for k, v in fatos.items() if k not in {"categoria", "sexo", "ano_ingresso"}}
    if re.search(r"\b(?:sou|meu sexo|minha categoria|sexo|categoria)\b", t) or t in {
        "homem", "mulher", "feminino", "masculino", "professor(a)", "servidor(a) em geral", "policial/militar",
    }:
        if "sexo" in fatos:
            dados["sexo"] = fatos["sexo"]
        if "categoria" in fatos:
            dados["categoria_servidor"] = fatos["categoria"]
    if "ano_ingresso" in fatos and re.search(r"\b(?:ingress\w*|entrei|posse|servidor[a]? desde)\b", t):
        dados["ano_ingresso"] = str(fatos["ano_ingresso"])
    tempo_cargo = re.search(r"\b(\d{1,2}(?:[.,]\d+)?) anos? no cargo\b", t)
    if tempo_cargo:
        dados["tempo_cargo_anos"] = tempo_cargo[1].replace(",", ".")
    categoria = re.search(r"\bcategoria\s*[:=]\s*(geral|professor|policial|agentes nocivos|pessoa com deficiencia)\b", t)
    if categoria:
        dados["categoria_servidor"] = categoria[1].replace(" ", "_")

    for campo, rotulo in DATAS.items():
        achado = re.search(rf"\b(?:{rotulo})\s*[:=]?\s*{DATA}\b", t)
        if achado and (valor := data_declarada(achado[1])):
            dados[campo] = valor
    periodo = re.search(rf"\b(?:averb\w*|periodo)\b[^.\n]*?\bde\s+{DATA}\s+(?:a|ate)\s+{DATA}", t)
    if periodo:
        for campo, valor in zip(("periodo_inicio", "periodo_fim"), periodo.groups(), strict=True):
            if data := data_declarada(valor):
                dados[campo] = data

    for campo, padrao in {
        "email_contato": r"\b(?:e-?mail(?: (?:para|de) contato)?\s*(?:e\s+|[:=])?\s*)?([\w.+-]+@[\w.-]+\.[a-z]{2,})\b",
        "telefone_contato": r"\b(?:telefone|celular|whatsapp)(?: (?:para|de) contato)?\s*(?:e\s+|[:=])?\s*(\+?[\d(][\d(). -]{8,18}\d)",
        "orgao_origem": r"\b(?:orgao(?: de origem)?|lotacao|(?:sou lotad[oa]|trabalho) n[ao])\s*(?:e\s+|[:=])?\s*([^,;.\n!?]+)",
        "regime_origem": r"\b(?:regime(?: de origem)?|orgao emissor da ctc|ctc (?:e )?(?:emitida pel[oa]|d[oea]))\s*(?:e\s+|[:=])?\s*([^,;.\n!?]+)",
        "descricao": r"\b(?:descricao(?: do pedido)?|motivo do pedido)\s*[:=]\s*([^\n]+)",
    }.items():
        achado = re.search(padrao, t)
        if achado:
            dados[campo] = original[achado.start(1):achado.end(1)].strip()[:2000 if campo == "descricao" else 200]
    if len(re.sub(r"\D", "", dados.get("telefone_contato", ""))) not in range(10, 14):
        dados.pop("telefone_contato", None)
    tipo = re.search(r"\b(?:tipo(?: de aposentadoria)?\s*[:=]\s*|aposentadoria (?:por |da )?)"
                     r"(voluntaria|compulsoria|incapacidade permanente|pessoa com deficiencia|nao sei)\b", t)
    if tipo:
        dados["tipo_aposentadoria"] = tipo[1].replace(" ", "_")
    magisterio = re.search(r"\b(?:funcao de )?magisterio\s*[:=]\s*(sim|nao)\b", t)
    if magisterio:
        dados["funcao_magisterio"] = magisterio[1]
    referencia = re.search(r"\b(?:analise documental|documentos|documentacao|servico de referencia)"
                           r"\s*(?:de |do |da |para |[:=]\s*)?(?:a |o )?(aposentadoria|averbacao|mtp0[13])\b", t)
    if referencia:
        dados["servico_referencia"] = "MTP01" if referencia[1] in ("aposentadoria", "mtp01") else "MTP03"
    return dados


def rascunho(codigo: str, dados: dict, descricao: str = "") -> dict:
    campos = {}
    for campo in catalogo.servico(codigo)["campos"]:
        nome = campo["nome"]
        valor = dados.get(nome)
        if valor and (not campo.get("opcoes") or valor in campo["opcoes"]):
            campos[nome] = valor
    if codigo in perfil.FOCOS_APOSENTADORIA:
        detalhes = [
            f"Tenho {dados['idade']} anos de idade." if dados.get("idade") else "",
            f"Ingressei no serviço público em {dados['ano_ingresso']}."
            if dados.get("ano_ingresso") and not campos.get("data_ingresso_servico_publico") else "",
        ]
        descricao = " ".join(filter(None, [descricao, *detalhes])).strip()
    return {"servico": codigo, "campos": campos, "descricao": descricao}
