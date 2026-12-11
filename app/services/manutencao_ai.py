"""Atualização controlada do acervo e operações administrativas da automação."""
from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from html.parser import HTMLParser
from urllib.parse import urlparse

import httpx
from sqlalchemy import select

from app.core.errors import ErroAplicacao, NaoEncontrado
from app.models.acervo import DocumentoAcervo
from app.models.inteligencia import MonitorInstitucional
from app.processors import extracao
from app.rag import indexador
from app.security import injecao, pii
from app.security.contexto import Ator
from app.services import auditoria, telemetria


class TextoInstitucional(HTMLParser):
    def __init__(self):
        super().__init__()
        self.partes: list[str] = []
        self.oculto = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self.oculto += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self.oculto = max(0, self.oculto - 1)

    def handle_data(self, data):
        if not self.oculto and data.strip():
            self.partes.append(data.strip())


def url_oficial(url: str) -> str:
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if p.scheme != "https" or p.username or p.password or p.port not in (None, 443) or not (
            host == "mtprev.mt.gov.br" or host.endswith(".mtprev.mt.gov.br")):
        raise ErroAplicacao("Monitore somente URLs HTTPS oficiais do MTPrev, sem credenciais ou portas alternativas.")
    return url


def monitorar(db, limite: int = 10) -> dict:
    total, alterados, falhas = 0, 0, 0
    itens = db.scalars(select(MonitorInstitucional).order_by(MonitorInstitucional.verificado_em.asc().nullsfirst()).limit(limite)).all()
    for m in itens:
        doc = db.get(DocumentoAcervo, m.documento_id)
        if doc is None or not doc.ativo:
            continue
        total += 1
        try:
            url = url_oficial(doc.url or "")
            partes, tamanho = [], 0
            with httpx.stream("GET", url, timeout=25, follow_redirects=False) as r:
                r.raise_for_status()
                for parte in r.iter_bytes():
                    tamanho += len(parte)
                    if tamanho > 15 * 1024 * 1024:
                        raise ErroAplicacao("Documento excede o limite de monitoramento.")
                    partes.append(parte)
            conteudo = b"".join(partes)
            h = hashlib.sha256(conteudo).hexdigest()
            if m.hash_conteudo != h:
                if "text/html" in r.headers.get("content-type", "") or doc.formato == "html":
                    parser = TextoInstitucional()
                    parser.feed(conteudo.decode("utf-8", errors="replace"))
                    conteudo = "\n".join(parser.partes).encode("utf-8")
                formato = "texto" if doc.formato in ("txt", "texto") else doc.formato
                if doc.formato == "html" or "text/html" in r.headers.get("content-type", ""):
                    formato = "texto"
                res = extracao.extrair(formato, conteudo, nome=doc.identificador)
                if not res.texto.strip():
                    raise ErroAplicacao("Documento sem texto legível; requer conferência humana.")
                paginas = sorted({t.pagina for t in res.trechos if t.pagina is not None})
                texto = ("\n\n".join(f"[página {p}]\n" + "\n".join(t.texto for t in res.trechos if t.pagina == p)
                                    for p in paginas) if paginas else res.texto)
                v, nova = indexador.registrar_versao(db, doc, texto, res.paginas)
                suspeito = injecao.suspeito(res.texto)
                pessoal = pii.contem_cpf(res.texto) or pii.lista_de_pessoas(res.texto)
                if nova:
                    doc.status_autorizacao = "pendente"
                    doc.contem_dados_pessoais = pessoal
                    alterados += 1
                m.hash_conteudo, m.estado = h, "bloqueado" if suspeito or pessoal else "aguardando_autorizacao" if nova else "sem_alteracao"
                telemetria.emitir("SECURITY_ALERT" if suspeito or pessoal else "INSTITUTIONAL_DOCUMENT_CHANGED",
                    {"documento_id": str(doc.id), "versao_id": str(v.id), "hash": v.hash, "estado": m.estado})
                auditoria.registrar(db, "acervo.monitorado", "documento_acervo", doc.id,
                    detalhes={"versao": v.numero, "nova": nova, "suspeito": suspeito, "dados_pessoais": pessoal})
            else:
                m.estado = "sem_alteracao"
            m.erro = None
        except Exception as e:
            m.estado, m.erro = "erro", type(e).__name__
            falhas += 1
        m.verificado_em = datetime.now(UTC)
    return {"verificados": total, "alterados": alterados, "falhas": falhas,
            "estado": "concluido", "publicacao_automatica": False}


def executar_operacao(db, job, ator: Ator) -> dict:
    from app.security.rbac import P
    tipo = job.ferramenta
    if tipo == "MONITORAR":
        ator.exigir(P.ACERVO_GERENCIAR)
        return monitorar(db)
    if tipo == "RAG_INDEXAR":
        ator.exigir(P.ACERVO_GERENCIAR)
        import uuid
        doc = db.get(DocumentoAcervo, uuid.UUID(job.entrada["documento_id"]))
        if doc is None:
            raise NaoEncontrado("Fonte não encontrada.")
        if doc.status_autorizacao != "autorizado" or doc.contem_dados_pessoais:
            raise ErroAplicacao("A fonte precisa de autorização humana antes de indexar.")
        v = next((v for v in doc.versoes if v.atual), None)
        if v is None:
            raise ErroAplicacao("Fonte sem versão atual.")
        return indexador.indexar_versao(db, v)
    if tipo == "RELATORIO":
        from app.services import dashboard, relatorios
        r = relatorios.criar(db, ator, dashboard.Filtros(), "Relatório MTPREV.AI — automação")
        return {"relatorio_id": str(r.id), "versao": r.versao, "estado": r.situacao, "revisao_humana_obrigatoria": True}
    if tipo == "AUDITAR":
        ator.exigir(P.AUDITORIA_LER)
        return auditoria.verificar_cadeia(db)
    if tipo == "RETOMAR":
        ator.exigir(P.PROCESSAMENTO_MONITORAR)
        from app.workers.fila import retomar
        return {"retomadas": retomar(), "estado": "retomada_solicitada"}
    if tipo in ("REVISAO", "NOTIFICAR"):
        ator.exigir(P.PROCESSAMENTO_MONITORAR)
        import uuid

        from app.models.operacional import Notificacao, Solicitacao
        from app.models.revisao import RespostaAprovada
        from app.services.notificacoes import notificar
        sol = db.get(Solicitacao, uuid.UUID(job.entrada["solicitacao_id"]))
        if sol is None:
            raise NaoEncontrado("Pedido não encontrado.")
        aprovada = db.scalar(select(RespostaAprovada).where(RespostaAprovada.solicitacao_id == sol.id,
            RespostaAprovada.invalidada_em.is_(None)))
        if not aprovada or sol.situacao != "RESPONDIDA":
            return {"estado": "aguardando_aprovacao_humana", "notificada": False}
        link = f"/solicitacoes/{sol.id}"
        if not db.scalar(select(Notificacao.id).where(Notificacao.usuario_id == sol.solicitante_id,
            Notificacao.link.in_([link, link + "/resposta"]))):
            notificar(db, sol.solicitante_id, "Resposta aprovada", "Sua resposta aprovada está disponível no portal.", link)
        return {"estado": "resposta_aprovada", "notificada": True}
    raise ErroAplicacao("Operação administrativa não autorizada.")
