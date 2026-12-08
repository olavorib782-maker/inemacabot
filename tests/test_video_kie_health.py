
import pytest
from unittest.mock import AsyncMock, MagicMock

from kie_health import KieHealth
from paid_task_guard import PaidTaskGuard, PaidTaskError
from queue_manager import QueueManager
from workers.video_worker import VideoWorker

MODELO = "kling/ai-avatar-standard"


@pytest.mark.asyncio
@pytest.mark.parametrize("cenario", [
    "success",
    "fail",
    "modelo_divergente",
    "task_divergente",
    "codigo_invalido",
    "timeout",
])
async def test_monitoramento(tmp_path, monkeypatch, cenario):
    banco = tmp_path / "paid_tasks.db"
    worker = VideoWorker(
        QueueManager(), paid_tasks_db_path=banco
    )

    guard = PaidTaskGuard(banco)
    health = KieHealth(banco)

    guard.reservar_com_circuito("job-1", MODELO)
    guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    data = {
        "taskId": "task-1",
        "model": MODELO,
        "state": "success",
        "response": {
            "resultUrls": ["https://example.com/video.mp4"]
        },
    }

    payload = {"code": 200, "data": data}

    if cenario == "fail":
        data.update(state="fail", failCode="500")
    elif cenario == "modelo_divergente":
        data["model"] = "outro"
    elif cenario == "task_divergente":
        data["taskId"] = "outra-task"
    elif cenario == "codigo_invalido":
        payload["code"] = 500
    elif cenario == "timeout":
        data["state"] = "generating"

    resposta = MagicMock()
    resposta.json.return_value = payload

    client = AsyncMock()
    client.get.return_value = resposta
    client.__aenter__.return_value = client

    monkeypatch.setattr(
        worker, "_get_kie_api_key", lambda: "teste"
    )
    monkeypatch.setattr(
        "workers.video_worker.httpx.AsyncClient",
        lambda **kwargs: client,
    )

    if cenario == "success":
        resultado = await worker._wait_kie_task_result(
            "task-1", modelo=MODELO
        )
        assert resultado == "https://example.com/video.mp4"
        assert health.historico(MODELO)[0]["state"] == "success"

    elif cenario == "fail":
        with pytest.raises(RuntimeError):
            await worker._wait_kie_task_result(
                "task-1", modelo=MODELO
            )

        assert health.falhas_consecutivas(MODELO) == 1

    else:
        erro = TimeoutError if cenario == "timeout" else RuntimeError

        with pytest.raises(erro):
            await worker._wait_kie_task_result(
                "task-1", timeout_s=0, modelo=MODELO
            )

        assert health.historico(MODELO) == []


@pytest.mark.asyncio
async def test_worker_respeita_circuito_aberto(tmp_path):
    banco = tmp_path / "paid_tasks.db"
    worker = VideoWorker(
        QueueManager(), paid_tasks_db_path=banco
    )

    health = KieHealth(banco)

    for i in range(2):
        health.registrar_resultado(
            f"falha-{i}", MODELO, "fail", "500"
        )

    criar = AsyncMock()

    with pytest.raises(PaidTaskError):
        await worker._obter_task_id_protegido(
            "job-bloqueado", MODELO, criar
        )

    criar.assert_not_awaited()

    assert PaidTaskGuard(banco).consultar(
        "job-bloqueado"
    ) is None
