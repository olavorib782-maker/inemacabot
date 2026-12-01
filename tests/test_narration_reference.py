import pytest

from job_service import parse_narration_reference

ID = "71906d42-1fb3-4619-b9cd-de99c29c0bf1"


def test_referencia_autorizada():
    legenda = f"Narração: {ID}\nAutorizar vídeo: sim\nDireção: Sorriso natural."
    assert parse_narration_reference(legenda) == (
        ID, True, "Direção: Sorriso natural."
    )


def test_legenda_antiga():
    legenda = "Fala: Bom dia!\nVoz: feminina"
    assert parse_narration_reference(legenda) == (
        None, False, legenda
    )


@pytest.mark.parametrize("autorizacao", [
    "", "não", "nao", "talvez", "false"
])
def test_sem_autorizacao(autorizacao):
    legenda = f"Narração: {ID}\nAutorizar vídeo: {autorizacao}"
    assert parse_narration_reference(legenda)[1] is False


def test_autorizacao_ausente():
    assert parse_narration_reference(
        f"Narração: {ID}"
    ) == (ID, False, "")


@pytest.mark.parametrize("legenda", [
    "Narração: invalido",
    "Narração:",
    "Autorizar vídeo: sim",
    f"Narração: {ID}\nNarracao: {ID}",
    f"Narração: {ID}\nAutorizar vídeo: sim\nAutorizar video: nao",
])
def test_referencia_invalida(legenda):
    with pytest.raises(ValueError):
        parse_narration_reference(legenda)


from types import SimpleNamespace
from unittest.mock import AsyncMock

from job_service import JobService, NarrationReferenceError


@pytest.mark.asyncio
@pytest.mark.parametrize("autorizado, legenda", [
    (False, ""),
    (False, "Direção: Sorriso natural."),
    (True, "Fala: Bom dia."),
    (True, "Voz: feminina"),
    (True, "Fala:"),
    (True, "Voz:"),
])
async def test_validacao_reutilizacao_rejeitada(
    monkeypatch, autorizado, legenda
):
    recuperar = AsyncMock()
    monkeypatch.setattr(
        "narration_reuse.recuperar_narracao", recuperar
    )

    service = SimpleNamespace(
        artifact_store=object(),
        job_registry=object(),
    )

    with pytest.raises(NarrationReferenceError):
        await JobService._validar_reutilizacao(
            service, 123, ID, autorizado, legenda
        )

    recuperar.assert_not_awaited()


@pytest.mark.asyncio
async def test_validacao_reutilizacao_autorizada(monkeypatch):
    recuperar = AsyncMock()
    monkeypatch.setattr(
        "narration_reuse.recuperar_narracao", recuperar
    )

    service = SimpleNamespace(
        artifact_store=object(),
        job_registry=object(),
    )

    await JobService._validar_reutilizacao(
        service, 123, ID, True, "Direção: Sorriso natural."
    )

    recuperar.assert_awaited_once_with(
        ID, 123, service.job_registry, service.artifact_store
    )


@pytest.mark.asyncio
async def test_validacao_sem_armazenamento():
    service = SimpleNamespace(
        artifact_store=None,
        job_registry=object(),
    )

    with pytest.raises(NarrationReferenceError):
        await JobService._validar_reutilizacao(
            service, 123, ID, True, ""
        )


@pytest.mark.asyncio
async def test_validacao_audio_indisponivel(monkeypatch):
    recuperar = AsyncMock(
        side_effect=ValueError("Audio invalido")
    )

    monkeypatch.setattr(
        "narration_reuse.recuperar_narracao", recuperar
    )

    service = SimpleNamespace(
        artifact_store=object(),
        job_registry=object(),
    )

    with pytest.raises(NarrationReferenceError):
        await JobService._validar_reutilizacao(
            service, 123, ID, True, ""
        )

    recuperar.assert_awaited_once()


@pytest.mark.asyncio
async def test_validacao_texto_avulso():
    service = SimpleNamespace(
        artifact_store=object(),
        job_registry=object(),
    )

    with pytest.raises(NarrationReferenceError):
        await JobService._validar_reutilizacao(
            service, 123, ID, True, "Bom dia!"
        )


from artifact_store import ArtifactStore
from job_registry import JobRegistry
from queue_manager import QueueManager
from router import Router


@pytest.fixture
def ambiente_enfileiramento(tmp_path, monkeypatch):
    store = ArtifactStore(tmp_path)
    registry = JobRegistry()
    manager = QueueManager()

    service = JobService(
        Router(),
        manager,
        registry,
        artifact_store=store,
    )

    recuperar = AsyncMock()

    monkeypatch.setattr(
        "narration_reuse.recuperar_narracao", recuperar
    )

    return service, manager, registry, recuperar


@pytest.mark.asyncio
async def test_enfileira_narracao_autorizada(
    ambiente_enfileiramento
):
    service, manager, registry, recuperar = (
        ambiente_enfileiramento
    )

    legenda = (
        f"Narracao: {ID}\n"
        "Direcao : Sorriso natural.\n"
        "Movimentos suaves.\n"
        "Autorizar video: sim"
    )

    job = await service.submit_video_photo(
        123, "job-video-1",
        "job-video-1/input.jpg", legenda
    )

    assert job.dados == {
        "narracao_job_id": ID,
        "video_autorizado": True,
        "direcao": "Sorriso natural. Movimentos suaves.",
    }

    assert job.fila == "mkivideos"
    assert registry.get(job.id) is job
    assert manager.size("mkivideos") == 1
    assert await manager.get("mkivideos") is job
    recuperar.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("complemento", [
    "",
    "Autorizar video: nao",
    "Autorizar video: sim\nFala : Nova fala",
    "Autorizar video: sim\nVoz : feminina",
    "Autorizar video: sim\nBom dia\nDirecao: Sorriso",
])
async def test_nao_enfileira_narracao_invalida(
    ambiente_enfileiramento, complemento
):
    service, manager, registry, recuperar = (
        ambiente_enfileiramento
    )

    legenda = f"Narracao: {ID}\n{complemento}"

    with pytest.raises(NarrationReferenceError):
        await service.submit_video_photo(
            123, "job-video-2",
            "job-video-2/input.jpg", legenda
        )

    assert manager.size("mkivideos") == 0
    assert registry.get("job-video-2") is None
    recuperar.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("motor, esperado", [
    ("kling", "kling_avatar"),
    ("infinitetalk", "infinite_talk"),
])
async def test_enfileira_motor_escolhido(
    ambiente_enfileiramento, motor, esperado
):
    service, manager, registry, recuperar = (
        ambiente_enfileiramento
    )

    legenda = (
        f"Narracao: {ID}\n"
        f"Motor: {motor}\n"
        "Direcao: Sorriso natural.\n"
        "Autorizar video: sim"
    )

    job = await service.submit_video_photo(
        123, "job-motor-1",
        "job-motor-1/input.jpg", legenda
    )

    assert job.dados == {
        "narracao_job_id": ID,
        "video_autorizado": True,
        "motor_fala": esperado,
        "direcao": "Sorriso natural.",
    }

    assert registry.get(job.id) is job
    assert manager.size("mkivideos") == 1
    assert await manager.get("mkivideos") is job
    recuperar.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("complemento", [
    "Motor: desconhecido\nAutorizar video: sim",
    "Motor: kling\nMotor: infinitetalk\nAutorizar video: sim",
    "Motor: infinitetalk",
    "Motor: infinitetalk\nAutorizar video: nao",
    "Motor: infinitetalk\nAutorizar video: sim\nFala: Nova fala",
])
async def test_bloqueia_motor_solicitacao_invalida(
    ambiente_enfileiramento, complemento
):
    service, manager, registry, recuperar = (
        ambiente_enfileiramento
    )

    legenda = f"Narracao: {ID}\n{complemento}"

    with pytest.raises(NarrationReferenceError):
        await service.submit_video_photo(
            123, "job-motor-2",
            "job-motor-2/input.jpg", legenda
        )

    assert manager.size("mkivideos") == 0
    assert registry.get("job-motor-2") is None
    recuperar.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("legenda", [
    "Motor: kling",
    "Motor: infinitetalk",
    "Motor: desconhecido",
    "Motor:",
    "Motor: infinitetalk\nFala: Bom dia!",
])
async def test_bloqueia_motor_sem_referencia(
    ambiente_enfileiramento, legenda
):
    service, manager, registry, recuperar = (
        ambiente_enfileiramento
    )

    with pytest.raises(NarrationReferenceError):
        await service.submit_video_photo(
            123, "job-motor-sem-ref",
            "job-motor-sem-ref/input.jpg", legenda
        )

    assert manager.size("mkivideos") == 0
    assert registry.get("job-motor-sem-ref") is None
    recuperar.assert_not_awaited()
