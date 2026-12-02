"""Verificacao de integridade dos uploads KIE."""

import asyncio
import hashlib
from pathlib import Path
from urllib.parse import urlsplit

import httpx


def assinatura_local(arquivo: Path) -> tuple[int, str]:
    sha = hashlib.sha256()
    total = 0

    with arquivo.open("rb") as origem:
        while bloco := origem.read(65536):
            total += len(bloco)
            sha.update(bloco)

    if total == 0:
        raise RuntimeError("KIE integridade: arquivo vazio.")

    return total, sha.hexdigest()


async def verificar_integridade(
    url: str,
    tamanho: int,
    assinatura: str,
) -> None:
    try:
        p = urlsplit(url)
        segura = (
            p.scheme == "https"
            and p.hostname == "tempfile.redpandaai.co"
            and p.username is None
            and p.password is None
            and p.port in (None, 443)
        )
    except ValueError:
        segura = False

    if not segura:
        raise RuntimeError("KIE integridade: URL insegura.")

    if tamanho <= 0:
        raise RuntimeError("KIE integridade: tamanho invalido.")

    sha = hashlib.sha256()
    total = 0

    try:
        async with asyncio.timeout(120):
            async with httpx.AsyncClient(
                timeout=30,
                follow_redirects=False,
                trust_env=False,
            ) as client:
                async with client.stream("GET", url) as r:
                    r.raise_for_status()

                    async for bloco in r.aiter_bytes(65536):
                        total += len(bloco)

                        if total > tamanho:
                            raise RuntimeError(
                                "KIE integridade: tamanho excedido."
                            )

                        sha.update(bloco)

    except (httpx.HTTPError, TimeoutError):
        raise RuntimeError(
            "KIE integridade: falha na verificacao remota."
        ) from None

    if total != tamanho or sha.hexdigest() != assinatura:
        raise RuntimeError(
            "KIE integridade: arquivo remoto divergente."
        )
