"""Carga inicial idempotente: perfis, permissões, serviços (catálogo), parâmetros e usuários fictícios.

Uso:
  python -m scripts.seed                 # estrutura + usuários de demonstração (fora de produção)
  python -m scripts.seed --acervo        # + importa o acervo curado a partir de dados/
  python -m scripts.seed --demo          # + solicitações fictícias processadas pelo agente (para o dashboard)

Todos os dados pessoais são FICTÍCIOS (domínio reservado .example, RFC 2606). Em produção, usuários de
demonstração só são criados com SEED_USUARIOS_DEMO=true.
"""

from __future__ import annotations

import argparse
import json
import logging
import os

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import sessao
from app.models.operacional import ParametroAplicacao, Servico, Solicitacao
from app.models.usuarios import Perfil, Permissao, Usuario
from app.rules import catalogo
from app.security import senhas
from app.security.contexto import Ator
from app.security.rbac import DESCRICOES_PERFIS, MATRIZ, P
from app.security.rbac import Perfil as PerfilEnum

log = logging.getLogger("mtprev.seed")

DOMINIO = "demo.mtprev.example"
USUARIOS_DEMO = [
    ("Diego Exemplo (fictício)", f"diego@{DOMINIO}", ["CIDADAO"]),
    ("Gil Gestor (fictício)", f"gestor@{DOMINIO}", ["GESTOR"]),
]

PARAMETROS = {
    "processamento.max_tentativas": ({"valor": 3}, "Tentativas automáticas por tarefa antes de ERRO_PROCESSAMENTO."),
    "chat.retencao_dias": ({"valor": get_settings().retencao_conversas_dias}, "Retenção das conversas do assistente (dias)."),
    "rag.top_k": ({"valor": get_settings().rag_top_k}, "Trechos recuperados por consulta."),
    "rag.cobertura_minima": ({"valor": 0.4}, "Cobertura mínima de termos para considerar a evidência suficiente."),
    "revisao.aprovacao_humana": ({"valor": True}, "Cada versão exige aprovação explícita do gestor antes da publicação (controle por código)."),
    "aviso.prototipo": ({"valor": "Protótipo acadêmico não oficial. Não substitui o atendimento do MTPrev."},
                        "Aviso exibido no portal."),
}


def estrutura() -> dict:
    with sessao() as db:
        perms = {}
        for p in P:
            obj = db.scalar(select(Permissao).where(Permissao.codigo == p.value))
            if obj is None:
                obj = Permissao(codigo=p.value, descricao=p.name.replace("_", " ").capitalize())
                db.add(obj)
            perms[p] = obj
        db.flush()
        for perfil in PerfilEnum:
            obj = db.scalar(select(Perfil).where(Perfil.codigo == perfil.value))
            if obj is None:
                obj = Perfil(codigo=perfil.value, nome=DESCRICOES_PERFIS[perfil])
                db.add(obj)
            obj.permissoes = [perms[x] for x in sorted(MATRIZ[perfil], key=str)]
        for s in catalogo.servicos():
            obj = db.scalar(select(Servico).where(Servico.codigo == s["codigo"]))
            campos = {k: s[k] for k in ("nome", "descricao", "categoria", "publico_alvo", "campos", "documentos_exigidos",
                                         "regras", "fontes", "palavras_chave", "limitacoes", "versao", "disponibilidade")}
            if obj is None:
                db.add(Servico(codigo=s["codigo"], **campos))
            else:  # o catálogo versionado é a fonte da verdade; a disponibilidade configurada pelo admin é preservada
                campos.pop("disponibilidade")
                for k, v in campos.items():
                    setattr(obj, k, v)
        for chave, (valor, desc) in PARAMETROS.items():
            if db.get(ParametroAplicacao, chave) is None:
                db.add(ParametroAplicacao(chave=chave, valor=valor, descricao=desc))
    return {"permissoes": len(P), "perfis": len(PerfilEnum), "servicos": len(catalogo.servicos())}


def usuarios_demo(senha: str) -> list[str]:
    criados = []
    with sessao() as db:
        perfis = {p.codigo: p for p in db.scalars(select(Perfil))}
        for nome, email, cods in USUARIOS_DEMO:
            if db.scalar(select(Usuario.id).where(Usuario.email == email)):
                continue
            db.add(Usuario(nome=nome, email=email, senha_hash=senhas.gerar_hash(senha), perfis=[perfis[c] for c in cods],
                           preferencias={"aceite_termos": True, "demonstracao": True}))
            criados.append(email)
    return criados


# ------------------------------------------------------------------ dados de demonstração (fictícios)
def _valor(campo: dict, i: int):
    t = campo["tipo"]
    if t == "opcao":
        return campo["opcoes"][i % len(campo["opcoes"])]
    return {"email": f"contato{i}@{DOMINIO}", "telefone": "65 90000-0000", "data": f"19{60 + i % 9}-0{1 + i % 9}-1{i % 9}",
            "numero": 20 + i % 15}.get(t, f"Valor fictício {i}")


def _doc(tipo: str) -> tuple[str, bytes]:
    rot = catalogo.rotulo_tipo(tipo)
    kws = " ".join(catalogo.tipos_documentais().get(tipo, {}).get("palavras", []))
    texto = (f"{rot.upper()}\nDOCUMENTO FICTÍCIO PARA DEMONSTRAÇÃO — sem validade.\n{kws}\n"
             f"Nome: Maria Fictícia da Silva\nData: 10/03/2025\n")
    return f"{tipo}.txt", texto.encode("utf-8")


ROTEIRO = [  # (serviço, completo?, decisão final) — apenas serviços que geram protocolo (MTP01–MTP04)
    ("MTP01", True, "aprovar"), ("MTP01", False, None), ("MTP02", True, "aprovar"), ("MTP02", True, None),
    ("MTP03", True, "aprovar"), ("MTP03", False, None), ("MTP03", True, "reprovar"), ("MTP04", True, "aprovar"),
    ("MTP04", True, "solicitar_correcao"), ("MTP01", True, None), ("MTP03", True, "aprovar"), ("MTP04", False, None),
]


def demo() -> dict:
    from app.services import revisao_individual as rev
    from app.services import solicitacoes as svc
    from app.workers import fila

    with sessao() as db:
        us = {u.email: u for u in db.scalars(select(Usuario).where(Usuario.email.like(f"%@{DOMINIO}")))}
    cidadaos = [us[f"diego@{DOMINIO}"]]
    revisor = us[f"gestor@{DOMINIO}"]
    res = {"criadas": 0, "decisoes": 0, "situacoes": {}}
    for i, (cod, completo, decisao) in enumerate(ROTEIRO):
        cfg = catalogo.servico(cod)
        c = cidadaos[i % len(cidadaos)]
        ator = Ator.de(c.id, ["CIDADAO"], nome=c.nome)
        dados = {f["nome"]: _valor(f, i) for f in cfg["campos"]}
        if cod == "MTP04":  # Análise documental: confere contra a lista do serviço de referência
            dados["servico_referencia"] = "MTP03"
        docs = catalogo.documentos_exigidos(cod, dados)
        arquivos = [_doc(d["tipo"]) for d in docs if d.get("responsavel") != "orgao_origem"]
        if not completo:
            arquivos = arquivos[: max(0, len(arquivos) - 2)]
        with sessao() as db:  # idempotente: a chave demo-<i> devolve a solicitação existente
            sol, _, criada = svc.criar(db, ator, cod, f"Solicitação fictícia de demonstração ({cfg['nome']}).", dados,
                                       arquivos, f"demo-{i}")
            tarefa = fila.enfileirar(db, "processar_solicitacao", sol.id, sol.id) if criada else None
            sid, tid = sol.id, (tarefa.id if tarefa else None)
        if tid:
            try:
                fila.executar(tid)
            except Exception as e:  # falhas ficam registradas na trilha; o seed segue
                log.warning("processamento demo %s falhou: %s", cod, e)
            res["criadas"] += 1
        if decisao:
            with sessao() as db:
                m = rev.minuta_vigente(db, sid)
                s = db.get(Solicitacao, sid)
                if m and s and s.situacao == "AGUARDANDO_REVISAO":
                    rev.decidir(db, Ator.de(revisor.id, ["GESTOR"], nome=revisor.nome), sid, decisao,
                                "Decisão registrada no roteiro de demonstração (dados fictícios).", m.versao, m.hash_conteudo)
                    res["decisoes"] += 1
    with sessao() as db:
        for s in db.scalars(select(Solicitacao).where(Solicitacao.chave_idempotencia.like("demo-%"))):
            res["situacoes"][s.situacao] = res["situacoes"].get(s.situacao, 0) + 1
    return res


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--acervo", action="store_true", help="importa o acervo curado de dados/")
    ap.add_argument("--demo", action="store_true", help="cria solicitações fictícias processadas")
    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    s = get_settings()
    saida: dict = {"estrutura": estrutura()}
    if s.ambiente != "producao" or os.getenv("SEED_USUARIOS_DEMO", "").lower() == "true":
        senha = os.getenv("SEED_SENHA_DEMO", "Demo@MTPrev2026")
        saida["usuarios_criados"] = usuarios_demo(senha)
    if a.acervo or os.getenv("SEED_ACERVO", "").lower() == "true":
        from scripts.importar_acervo import importar

        saida["acervo"] = importar("curado")
    if a.demo or os.getenv("SEED_DEMO", "").lower() == "true":
        saida["demo"] = demo()
    print(json.dumps(saida, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
