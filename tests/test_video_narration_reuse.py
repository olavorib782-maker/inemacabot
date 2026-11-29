from unittest.mock import AsyncMock

import pytest

from artifact_store import ArtifactStore
from job import Job
from job_artifact import JobArtifact
from job_registry import JobRegistry
from queue_manager import QueueManager
from workers.video_worker import VideoWorker


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    store = ArtifactStore(tmp_path)
    registry = JobRegistry()

    worker = VideoWorker(
        QueueManager(),
        artifact_store=store,
        job_registry=registry,
        paid_tasks_db_path=tmp_path / "paid_tasks.db",
    )

    job = Job(
        chat_id=123,
        fila="mkivideos",
        tipo="video",
        skill="foto_para_video",
        titulo="Teste de narracao",
        descricao="Reutilizacao de audio",
        dados={
            "narracao_job_id": "71906d42-1fb3-4619-b9cd-de99c29c0bf1",
            "video_autorizado": True,
            "direcao": "Sorriso natural.",
        },
    )

    relativo, imagem = store.job_path(job.id, "input.jpg")
    imagem.write_bytes(b"imagem simulada")

    job.artifacts.append(
        JobArtifact(
            role="input",
            relative_path=relativo,
            filename="input.jpg",
            media_type="image/jpeg",
        )
    )

    audio = tmp_path / "narracao-original.mp3"
    audio.write_bytes(b"audio original simulado")

    recuperar = AsyncMock(return_value=audio)

    monkeypatch.setattr(
        "narration_reuse.recuperar_narracao", recuperar
    )

    for metodo in (
        "_generate_tts_voice",
        "_generate_kie_kling_avatar",
        "_generate_kie_infinitalk",
        "_generate_agnes_shot",
        "_mix_voice_and_music",
    ):
        monkeypatch.setattr(worker, metodo, AsyncMock())

    return worker, job, store, audio, recuperar


@pytest.mark.asyncio
@pytest.mark.parametrize("motor, metodo", [
    ("kling_avatar", "_generate_kie_kling_avatar"),
    ("infinite_talk", "_generate_kie_infinitalk"),
])
async def test_reutiliza_narracao(ambiente, motor, metodo):
    worker, job, store, audio, recuperar = ambiente
    job.dados["motor_fala"] = motor

    await worker.process_job(job)

    _, copia = store.job_path(job.id, "voz.mp3")

    assert copia.read_bytes() == audio.read_bytes()

    recuperar.assert_awaited_once_with(
        job.dados["narracao_job_id"],
        job.chat_id,
        worker.job_registry,
        store,
    )

    getattr(worker, metodo).assert_awaited_once()

    chamada = getattr(worker, metodo).await_args
    assert chamada.args[1] == copia
    assert chamada.kwargs["job_id"] == job.id
    assert chamada.kwargs["direcao"] == "Sorriso natural."

    worker._generate_tts_voice.assert_not_awaited()
    worker._generate_agnes_shot.assert_not_awaited()
    worker._mix_voice_and_music.assert_awaited_once()

    outro = (
        "_generate_kie_infinitalk"
        if motor == "kling_avatar"
        else "_generate_kie_kling_avatar"
    )

    getattr(worker, outro).assert_not_awaited()

    assert any(
        a.role == "output" and a.filename == "video-final.mp4"
        for a in job.artifacts
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("alteracao", [
    {"video_autorizado": False},
    {"video_autorizado": "sim"},
    {"narracao_job_id": ""},
    {"narracao_job_id": None},
    {"narracao_job_id": 123},
    {"fala": "Nova narracao"},
    {"voz": "feminina"},
    {"motor_fala": "lipsync"},
])
async def test_bloqueia_video_invalido(ambiente, alteracao):
    worker, job, store, audio, recuperar = ambiente

    job.dados.update(alteracao)

    with pytest.raises(ValueError):
        await worker.process_job(job)

    recuperar.assert_not_awaited()
    worker._generate_tts_voice.assert_not_awaited()
    worker._generate_kie_kling_avatar.assert_not_awaited()
    worker._generate_kie_infinitalk.assert_not_awaited()
    worker._generate_agnes_shot.assert_not_awaited()
    worker._mix_voice_and_music.assert_not_awaited()


@pytest.mark.asyncio
async def test_bloqueia_audio_indisponivel(ambiente):
    worker, job, store, audio, recuperar = ambiente

    recuperar.side_effect = ValueError("Audio indisponivel")

    with pytest.raises(ValueError):
        await worker.process_job(job)

    recuperar.assert_awaited_once()
    worker._generate_tts_voice.assert_not_awaited()
    worker._generate_kie_kling_avatar.assert_not_awaited()
    worker._generate_kie_infinitalk.assert_not_awaited()
    worker._generate_agnes_shot.assert_not_awaited()
    worker._mix_voice_and_music.assert_not_awaited()


@pytest.mark.asyncio
async def test_bloqueia_sem_protecao_financeira(ambiente):
    from paid_task_guard import PaidTaskError

    worker, job, store, audio, recuperar = ambiente
    worker.paid_tasks_db_path = None

    with pytest.raises(PaidTaskError):
        await worker.process_job(job)

    recuperar.assert_not_awaited()
    worker._generate_tts_voice.assert_not_awaited()
    worker._generate_kie_kling_avatar.assert_not_awaited()
    worker._generate_kie_infinitalk.assert_not_awaited()
    worker._generate_agnes_shot.assert_not_awaited()
    worker._mix_voice_and_music.assert_not_awaited()
