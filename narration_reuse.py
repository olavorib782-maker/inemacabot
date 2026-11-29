"""Recuperacao segura de narracoes aprovadas."""

from pathlib import Path

from job import JobStatus
from job_registry import JobRegistry
from artifact_store import ArtifactStore
from audio_service import validar_audio_mp3


class NarrationReuseError(ValueError):
    """Narracao indisponivel para reutilizacao."""


async def recuperar_narracao(
    job_id: str,
    chat_id: int,
    registry: JobRegistry,
    artifact_store: ArtifactStore,
) -> Path:
    origem = registry.get(job_id)

    if origem is None or origem.chat_id != chat_id:
        raise NarrationReuseError(
            "Narracao nao encontrada."
        )

    if origem.status != JobStatus.CONCLUIDO:
        raise NarrationReuseError(
            "Trabalho de narracao nao concluido."
        )

    if origem.skill != "texto_avatar":
        raise NarrationReuseError(
            "Trabalho incompativel com narracao."
        )

    if origem.dados.get("narracao_aprovada") is not True:
        raise NarrationReuseError(
            "Narracao ainda nao aprovada."
        )

    audios = [
        artifact
        for artifact in origem.artifacts
        if artifact.role == "output"
        and artifact.media_type == "audio/mpeg"
    ]

    if len(audios) != 1:
        raise NarrationReuseError(
            "Arquivo de narracao ausente ou ambiguo."
        )

    caminho = artifact_store.resolve(
        audios[0].relative_path
    )

    if not caminho.is_file():
        raise NarrationReuseError(
            "Arquivo de narracao nao encontrado."
        )

    await validar_audio_mp3(caminho)

    return caminho
