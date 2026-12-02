import hashlib

import httpx
import pytest

from kie_integrity import (
    assinatura_local,
    verificar_integridade,
)

URL = "https://tempfile.redpandaai.co/teste.jpg"
CONTEUDO = b"arquivo-de-teste"


def test_assinatura_local(tmp_path):
    arquivo = tmp_path / "teste.jpg"
    arquivo.write_bytes(CONTEUDO)

    assert assinatura_local(arquivo) == (
        len(CONTEUDO),
        hashlib.sha256(CONTEUDO).hexdigest(),
    )


def test_arquivo_vazio(tmp_path):
    arquivo = tmp_path / "vazio.jpg"
    arquivo.touch()

    with pytest.raises(RuntimeError, match="arquivo vazio"):
        assinatura_local(arquivo)


@pytest.mark.asyncio
@pytest.mark.parametrize("url", [
    "http://tempfile.redpandaai.co/teste.jpg",
    "https://example.test/teste.jpg",
    "https://localhost/teste.jpg",
    "https://tempfile.redpandaai.co:8080/teste.jpg",
    "https://user:senha@tempfile.redpandaai.co/teste.jpg",
])
async def test_url_insegura(url):
    with pytest.raises(RuntimeError, match="URL insegura"):
        await verificar_integridade(url, 10, "teste")


@pytest.mark.asyncio
@pytest.mark.parametrize("status,conteudo,erro", [
    (200, CONTEUDO, None),
    (200, b"x" * len(CONTEUDO), "divergente"),
    (200, CONTEUDO[:-1], "divergente"),
    (200, CONTEUDO + b"x", "excedido"),
    (200, b"", "divergente"),
    (404, b"", "falha na verificacao"),
    (500, b"", "falha na verificacao"),
    (302, b"", "falha na verificacao"),
])
async def test_integridade_remota(
    monkeypatch, status, conteudo, erro
):
    def responder(request):
        assert request.method == "GET"
        assert "authorization" not in request.headers

        return httpx.Response(
            status,
            content=conteudo,
            headers={"Location": "https://example.test"},
        )

    cliente_original = httpx.AsyncClient

    def criar_cliente(**kwargs):
        assert kwargs["follow_redirects"] is False
        assert kwargs["trust_env"] is False

        return cliente_original(
            transport=httpx.MockTransport(responder),
            **kwargs,
        )

    monkeypatch.setattr(
        "kie_integrity.httpx.AsyncClient",
        criar_cliente,
    )

    assinatura = hashlib.sha256(CONTEUDO).hexdigest()

    if erro:
        with pytest.raises(RuntimeError, match=erro):
            await verificar_integridade(
                URL, len(CONTEUDO), assinatura
            )
    else:
        await verificar_integridade(
            URL, len(CONTEUDO), assinatura
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("tipo_erro", [
    httpx.ReadTimeout,
    httpx.ConnectTimeout,
    httpx.ConnectError,
])
async def test_falha_conexao(monkeypatch, tipo_erro):
    def responder(request):
        raise tipo_erro(
            "Falha simulada",
            request=request,
        )

    cliente_original = httpx.AsyncClient

    def criar_cliente(**kwargs):
        return cliente_original(
            transport=httpx.MockTransport(responder),
            **kwargs,
        )

    monkeypatch.setattr(
        "kie_integrity.httpx.AsyncClient",
        criar_cliente,
    )

    with pytest.raises(
        RuntimeError,
        match="falha na verificacao remota",
    ):
        await verificar_integridade(
            URL,
            len(CONTEUDO),
            hashlib.sha256(CONTEUDO).hexdigest(),
        )


@pytest.mark.asyncio
async def test_timeout_total(monkeypatch):
    import asyncio

    async def responder(request):
        await asyncio.sleep(10)
        return httpx.Response(200, content=CONTEUDO)

    cliente_original = httpx.AsyncClient
    timeout_original = asyncio.timeout

    def criar_cliente(**kwargs):
        return cliente_original(
            transport=httpx.MockTransport(responder),
            **kwargs,
        )

    def timeout_curto(segundos):
        assert segundos == 120
        return timeout_original(0.01)

    monkeypatch.setattr(
        "kie_integrity.httpx.AsyncClient",
        criar_cliente,
    )

    monkeypatch.setattr(
        "kie_integrity.asyncio.timeout",
        timeout_curto,
    )

    with pytest.raises(
        RuntimeError,
        match="falha na verificacao remota",
    ):
        await verificar_integridade(
            URL,
            len(CONTEUDO),
            hashlib.sha256(CONTEUDO).hexdigest(),
        )
