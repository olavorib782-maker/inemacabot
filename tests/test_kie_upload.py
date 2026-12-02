from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from queue_manager import QueueManager
from workers.video_worker import VideoWorker


@pytest.fixture
def ambiente(monkeypatch):
    worker = VideoWorker(QueueManager())

    monkeypatch.setattr(
        worker, "_get_kie_api_key", lambda: "chave-teste"
    )

    resposta = MagicMock()
    resposta.json.return_value = {
        "success": True,
        "code": 200,
        "data": {
            "downloadUrl": "https://example.test/arquivo"
        }
    }

    cliente = AsyncMock()
    cliente.post.return_value = resposta

    contexto = MagicMock()
    contexto.__aenter__ = AsyncMock(return_value=cliente)
    contexto.__aexit__ = AsyncMock(return_value=False)

    monkeypatch.setattr(
        "workers.video_worker.httpx.AsyncClient",
        lambda **kwargs: contexto,
    )

    monkeypatch.setattr(
        "workers.video_worker.verificar_integridade",
        AsyncMock(),
    )

    return worker, cliente


@pytest.mark.asyncio
@pytest.mark.parametrize("nome,mime", [
    ("input.jpg", "image/jpeg"),
    ("voz.mp3", "audio/mpeg"),
    ("video.mp4", "video/mp4"),
    ("input.png", "image/png"),
])
async def test_upload_mime(ambiente, tmp_path, nome, mime):
    worker, cliente = ambiente
    arquivo = tmp_path / nome
    arquivo.write_bytes(b"teste")

    url = await worker._upload_kie_file(arquivo)

    dados = cliente.post.call_args.kwargs

    assert dados["files"]["file"][2] == mime
    assert dados["data"]["fileName"] == nome
    assert url == "https://example.test/arquivo"


@pytest.mark.asyncio
async def test_upload_isolado(ambiente, tmp_path):
    worker, cliente = ambiente
    arquivo = tmp_path / "input.jpg"
    arquivo.write_bytes(b"teste")

    await worker._upload_kie_file(arquivo)
    await worker._upload_kie_file(arquivo)

    caminhos = [
        c.kwargs["data"]["uploadPath"]
        for c in cliente.post.call_args_list
    ]

    assert len(caminhos) == 2
    assert caminhos[0] != caminhos[1]
    assert all(
        c.startswith("inemacabot/lipsync/")
        for c in caminhos
    )


@pytest.mark.asyncio
async def test_upload_inexistente(ambiente, tmp_path):
    worker, cliente = ambiente

    with pytest.raises(ValueError):
        await worker._upload_kie_file(
            tmp_path / "inexistente.jpg"
        )

    cliente.post.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [
    None,
    [],
    {},
    {"success": False, "code": 200},
    {"success": True, "code": 500},
    {"success": True, "code": 200, "data": None},
    {"success": True, "code": 200, "data": {}},
    {
        "success": True,
        "code": 200,
        "data": {
            "success": False,
            "downloadUrl": "https://example.test/file"
        }
    },
    *[
        {
            "success": True,
            "code": 200,
            "data": {"downloadUrl": url}
        }
        for url in (
            None,
            "",
            123,
            "http://example.test/file",
            "https://",
            "https://user:senha@example.test/file"
        )
    ],
])
async def test_upload_resposta_invalida(
    ambiente, tmp_path, payload
):
    worker, cliente = ambiente
    arquivo = tmp_path / "input.jpg"
    arquivo.write_bytes(b"teste")

    cliente.post.return_value.json.return_value = payload

    with pytest.raises(RuntimeError, match="KIE upload"):
        await worker._upload_kie_file(arquivo)


@pytest.mark.asyncio
async def test_upload_json_invalido(ambiente, tmp_path):
    worker, cliente = ambiente
    arquivo = tmp_path / "input.jpg"
    arquivo.write_bytes(b"teste")

    cliente.post.return_value.json.side_effect = ValueError(
        "JSON invalido"
    )

    with pytest.raises(RuntimeError, match="JSON invalida"):
        await worker._upload_kie_file(arquivo)


@pytest.mark.asyncio
@pytest.mark.parametrize("extensao", [
    ".jpg", ".jpeg", ".mp3", ".png", ".mp4",
])
async def test_upload_verifica_integridade(
    ambiente, tmp_path, extensao
):
    import hashlib
    from workers import video_worker

    worker, cliente = ambiente
    arquivo = tmp_path / ("teste" + extensao)
    conteudo = b"arquivo-integridade-teste"
    arquivo.write_bytes(conteudo)

    url = await worker._upload_kie_file(arquivo)

    verificar = video_worker.verificar_integridade

    if extensao in (".jpg", ".jpeg", ".mp3"):
        verificar.assert_awaited_once_with(
            url,
            len(conteudo),
            hashlib.sha256(conteudo).hexdigest(),
        )
    else:
        verificar.assert_not_awaited()


@pytest.mark.asyncio
async def test_upload_rejeita_integridade(
    ambiente, tmp_path
):
    from workers import video_worker

    worker, cliente = ambiente
    arquivo = tmp_path / "teste.jpg"
    arquivo.write_bytes(b"imagem-teste")

    video_worker.verificar_integridade.side_effect = (
        RuntimeError("KIE integridade: arquivo divergente.")
    )

    with pytest.raises(RuntimeError, match="integridade"):
        await worker._upload_kie_file(arquivo)

    cliente.post.assert_awaited_once()
    video_worker.verificar_integridade.assert_awaited_once()
