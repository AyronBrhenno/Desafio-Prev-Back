"""Rate limiting por janela fixa iniciada na 1ª tentativa: Redis quando disponível; memória local como contingência."""

from __future__ import annotations

import logging
import threading
import time

import redis

from app.core.config import get_settings
from app.core.errors import LimiteExcedido

log = logging.getLogger("mtprev.ratelimit")
_lock = threading.Lock()
_memoria: dict[str, tuple[int, float]] = {}
_cliente: redis.Redis | None = None


def _redis() -> redis.Redis | None:
    global _cliente
    if _cliente is None:
        try:
            c = redis.Redis.from_url(get_settings().redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)
            c.ping()
            _cliente = c
        except Exception:
            return None
    return _cliente


def verificar(chave: str, limite: int, janela_s: int = 60) -> None:
    if get_settings().ambiente == "teste" and not chave.startswith("teste:"):
        return
    # A janela começa na primeira tentativa (e não na virada do minuto do relógio), para que um
    # pico na fronteira entre dois minutos não permita o dobro do limite.
    bucket = f"rl:{chave}:{janela_s}"
    r = _redis()
    if r is not None:
        try:
            n = r.incr(bucket)
            if n == 1 or r.ttl(bucket) < 0:
                r.expire(bucket, janela_s)
            if n > limite:
                raise LimiteExcedido("Muitas tentativas. Aguarde um minuto e tente novamente.")
            return
        except LimiteExcedido:
            raise
        except Exception:
            log.warning("redis indisponível para rate limit; usando memória local")
    with _lock:
        agora = time.time()
        for k in [k for k, (_, e) in _memoria.items() if e <= agora]:
            _memoria.pop(k, None)
        n, exp = _memoria.get(bucket, (0, agora + janela_s))
        n += 1
        _memoria[bucket] = (n, exp)
    if n > limite:
        raise LimiteExcedido("Muitas tentativas. Aguarde um minuto e tente novamente.")
