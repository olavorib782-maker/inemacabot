import pytest
from unittest.mock import AsyncMock

from paid_task_guard import PaidTaskGuard, PaidTaskError
from queue_manager import QueueManager
from workers.video_worker import VideoWorker


MODELO = "kling/ai-avatar-standard"


@pytest.fixture
def worker(tmp_path):
    return VideoWorker(
        QueueManager(),
        paid_tasks_db_path=tmp_path / "paid_tasks.db",
    )


@pytest.mark.asyncio
async def test_primeira_tarefa(worker):
    criar = AsyncMock(return_value="task-123")

    resultado = await worker._obter_task_id_protegido(
        "job-1", MODELO, criar
    )

    assert resultado == "task-123"
    criar.assert_awaited_once()

    guard = PaidTaskGuard(worker.paid_tasks_db_path)
    registro = guard.consultar("job-1")

    assert registro["state"] == "submitted"
    assert registro["task_id"] == "task-123"


@pytest.mark.asyncio
async def test_recupera_sem_nova_cobranca(worker):
    criar = AsyncMock(return_value="task-123")

    for _ in range(2):
        resultado = await worker._obter_task_id_protegido(
            "job-1", MODELO, criar
        )
        assert resultado == "task-123"

    criar.assert_awaited_once()


@pytest.mark.asyncio
async def test_bloqueia_apos_falha(worker):
    criar = AsyncMock(side_effect=TimeoutError())

    with pytest.raises(TimeoutError):
        await worker._obter_task_id_protegido(
            "job-1", MODELO, criar
        )

    with pytest.raises(PaidTaskError):
        await worker._obter_task_id_protegido(
            "job-1", MODELO, criar
        )

    criar.assert_awaited_once()


@pytest.mark.asyncio
async def test_bloqueia_modelo_diferente(worker):
    criar = AsyncMock(return_value="task-123")

    await worker._obter_task_id_protegido(
        "job-1", MODELO, criar
    )

    with pytest.raises(PaidTaskError):
        await worker._obter_task_id_protegido(
            "job-1", "infinitalk/from-audio", criar
        )

    criar.assert_awaited_once()


@pytest.mark.asyncio
async def test_bloqueia_sem_banco(worker):
    worker.paid_tasks_db_path = None
    criar = AsyncMock()

    with pytest.raises(PaidTaskError):
        await worker._obter_task_id_protegido(
            "job-1", MODELO, criar
        )

    criar.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("motor", [
    "kling_avatar",
    "infinitalk",
])
async def test_motor_recupera_tarefa(worker, motor, tmp_path, monkeypatch):
    upload = AsyncMock(return_value="https://example.com/input")
    criar = AsyncMock(return_value="task-video-123")
    aguardar = AsyncMock(return_value="https://example.com/video.mp4")

    imagem = tmp_path / "input.jpg"
    audio = tmp_path / "voz.mp3"
    saida = tmp_path / "video.mp4"

    baixar = AsyncMock(return_value=saida)

    monkeypatch.setattr(worker, "_upload_kie_file", upload)
    monkeypatch.setattr(worker, "_create_kie_" + motor + "_task", criar)
    monkeypatch.setattr(worker, "_wait_kie_task_result", aguardar)
    monkeypatch.setattr(worker, "_download_kie_result", baixar)

    gerar = getattr(worker, "_generate_kie_" + motor)

    for _ in range(2):
        resultado = await gerar(
            imagem,
            audio,
            saida,
            job_id="job-video-123",
        )
        assert resultado == saida

    assert upload.await_count == 2
    criar.assert_awaited_once()

    assert aguardar.await_count == 2
    assert baixar.await_count == 2

    for chamada in aguardar.await_args_list:
        assert chamada.args[0] == "task-video-123"

    guard = PaidTaskGuard(worker.paid_tasks_db_path)
    registro = guard.consultar("job-video-123")

    assert registro["state"] == "submitted"
    assert registro["task_id"] == "task-video-123"


@pytest.mark.asyncio
@pytest.mark.parametrize("motor", [
    "kling_avatar",
    "infinitalk",
])
@pytest.mark.parametrize("arquivo_invalido", [
    "input.jpg",
    "voz.mp3",
])
async def test_motor_bloqueia_integridade(
    worker, motor, arquivo_invalido,
    tmp_path, monkeypatch
):
    imagem = tmp_path / "input.jpg"
    audio = tmp_path / "voz.mp3"
    saida = tmp_path / "video.mp4"

    imagem.write_bytes(b"imagem-teste")
    audio.write_bytes(b"audio-teste")

    async def upload_simulado(arquivo):
        if arquivo.name == arquivo_invalido:
            raise RuntimeError(
                "KIE integridade: arquivo remoto divergente."
            )
        return "https://example.com/" + arquivo.name

    upload = AsyncMock(side_effect=upload_simulado)
    criar = AsyncMock()
    aguardar = AsyncMock()
    baixar = AsyncMock()

    monkeypatch.setattr(worker, "_upload_kie_file", upload)
    monkeypatch.setattr(
        worker, "_create_kie_" + motor + "_task", criar
    )
    monkeypatch.setattr(
        worker, "_wait_kie_task_result", aguardar
    )
    monkeypatch.setattr(
        worker, "_download_kie_result", baixar
    )

    gerar = getattr(worker, "_generate_kie_" + motor)

    with pytest.raises(RuntimeError, match="integridade"):
        await gerar(
            imagem, audio, saida,
            job_id="job-integridade",
        )

    criar.assert_not_awaited()
    aguardar.assert_not_awaited()
    baixar.assert_not_awaited()

    guard = PaidTaskGuard(worker.paid_tasks_db_path)
    registro = guard.consultar("job-integridade")

    assert registro["state"] == "inconclusive"
    assert registro["task_id"] is None

    with pytest.raises(PaidTaskError):
        await gerar(
            imagem, audio, saida,
            job_id="job-integridade",
        )

    criar.assert_not_awaited()
    assert upload.await_count == 2
