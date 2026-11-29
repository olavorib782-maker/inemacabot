from unittest.mock import AsyncMock

import pytest

from artifact_store import ArtifactStore
from job import Job, JobStatus
from job_artifact import JobArtifact
from job_registry import JobRegistry
from narration_reuse import (
    NarrationReuseError,
    recuperar_narracao,
)


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    store = ArtifactStore(tmp_path)
    registry = JobRegistry()

    job = Job(
        chat_id=123,
        fila="mkitextos",
        tipo="texto",
        skill="texto_avatar",
        titulo="Teste Brian",
        descricao="Narracao de teste",
        status=JobStatus.CONCLUIDO,
        dados={"narracao_aprovada": True},
    )

    relativo, caminho = store.job_path(
        job.id, "narracao-premium.mp3"
    )
    caminho.write_bytes(b"audio simulado")

    job.artifacts.append(
        JobArtifact(
            role="output",
            relative_path=relativo,
            filename=caminho.name,
            media_type="audio/mpeg",
        )
    )

    registry.add(job)

    validar = AsyncMock(return_value=12.51)
    monkeypatch.setattr(
        "narration_reuse.validar_audio_mp3",
        validar,
    )

    return registry, store, job, caminho, validar


@pytest.mark.asyncio
async def test_recuperar_audio_aprovado(ambiente):
    registry, store, job, caminho, validar = ambiente

    resultado = await recuperar_narracao(
        job.id, 123, registry, store
    )

    assert resultado == caminho
    validar.assert_awaited_once_with(caminho)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "caso",
    [
        "inexistente",
        "outro_usuario",
        "incompleto",
        "reprovado",
        "skill_invalida",
        "sem_artefato",
        "ambiguo",
        "sem_arquivo",
    ],
)
async def test_rejeitar_narracao(ambiente, caso):
    registry, store, job, caminho, validar = ambiente
    job_id = job.id
    chat_id = 123

    if caso == "inexistente":
        job_id = "inexistente"
    elif caso == "outro_usuario":
        chat_id = 456
    elif caso == "incompleto":
        job.status = JobStatus.PROCESSANDO
    elif caso == "reprovado":
        job.dados["narracao_aprovada"] = False
    elif caso == "skill_invalida":
        job.skill = "roteiro"
    elif caso == "sem_artefato":
        job.artifacts.clear()
    elif caso == "ambiguo":
        job.artifacts.append(job.artifacts[0])
    elif caso == "sem_arquivo":
        caminho.unlink()

    with pytest.raises(NarrationReuseError):
        await recuperar_narracao(
            job_id, chat_id, registry, store
        )

    validar.assert_not_awaited()


@pytest.mark.asyncio
async def test_caminho_inseguro(ambiente):
    from artifact_store import ArtifactPathError

    registry, store, job, caminho, validar = ambiente

    job.artifacts[0] = JobArtifact(
        role="output",
        relative_path="../audio.mp3",
        filename="audio.mp3",
        media_type="audio/mpeg",
    )

    with pytest.raises(ArtifactPathError):
        await recuperar_narracao(
            job.id, 123, registry, store
        )

    validar.assert_not_awaited()


@pytest.mark.asyncio
async def test_audio_invalido(ambiente):
    registry, store, job, caminho, validar = ambiente

    validar.side_effect = ValueError("MP3 invalido")

    with pytest.raises(ValueError, match="MP3 invalido"):
        await recuperar_narracao(
            job.id, 123, registry, store
        )

    validar.assert_awaited_once_with(caminho)
