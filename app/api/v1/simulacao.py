"""Simulação previdenciária."""

from __future__ import annotations

from fastapi import APIRouter

from app.rules.aposentadoria import EntradaSimulacao, simular

router = APIRouter(prefix="/simulacao", tags=["Simulação previdenciária"])


@router.post("/aposentadoria", summary="Simulação orientativa (motor determinístico; sem IA)")
def simular_aposentadoria(entrada: EntradaSimulacao):
    return simular(entrada).to_dict()
