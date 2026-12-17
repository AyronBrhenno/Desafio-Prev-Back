# MTPrev Digital — imagem do backend (API, worker e beat).
# Contexto de build: raiz do repositório.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Dependências fixadas lidas do pyproject.
COPY pyproject.toml ./
RUN python -c "import tomllib; p = tomllib.load(open('pyproject.toml', 'rb'))['project']; \
print('\n'.join(p['dependencies']))" > /tmp/requisitos.txt \
 && pip install -r /tmp/requisitos.txt \
 && rm /tmp/requisitos.txt

COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
COPY scripts/__init__.py scripts/importar_acervo.py scripts/reindexar_embeddings.py scripts/seed.py ./scripts/
COPY data/catalogo ./data/catalogo

# Usuário sem privilégios e volume de armazenamento de anexos.
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin mtprev \
 && mkdir -p /data/storage \
 && chown -R mtprev:mtprev /data
USER mtprev

LABEL org.opencontainers.image.title="MTPrev Digital Backend"

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
