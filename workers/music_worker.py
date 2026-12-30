"""Worker da conversão headless de leadsheets para MusicXML."""

from __future__ import annotations

from artifact_store import ArtifactStore
from improvisor_client import ImproVisorClient
import logging

from midi_service import MidiService
from pdf_service import PdfService
from job import Job
from job_artifact import JobArtifact
from job_event_bus import JobEventBus
from job_registry import JobRegistry
from queue_manager import QueueManager
from workers.base_worker import BaseWorker


logger = logging.getLogger(__name__)


class MusicWorker(BaseWorker):
    """Processa exclusivamente a fila ``mkimusica``."""

    _FILA = "mkimusica"
    _OUTPUT_MEDIA_TYPE = "application/vnd.recordare.musicxml+xml"

    def __init__(
        self,
        queue_manager: QueueManager,
        improvisor_client: ImproVisorClient,
        artifact_store: ArtifactStore,
        fila: str = _FILA,
        event_bus: JobEventBus | None = None,
        job_registry: JobRegistry | None = None,
    ) -> None:
        if fila != self._FILA:
            raise ValueError("MusicWorker aceita apenas a fila mkimusica.")
        super().__init__(
            queue_manager, fila, event_bus=event_bus, job_registry=job_registry
        )
        self.improvisor_client = improvisor_client
        self.artifact_store = artifact_store

    async def process_job(self, job: Job) -> str:
        if job.skill == "leadsheet_para_musicxml":
            operation = self.improvisor_client.convert
            output_filename = "resultado.musicxml"
            success_message = "Leadsheet convertido para MusicXML."
        elif job.skill == "improvisation":
            operation = self.improvisor_client.generate_improvisation
            output_filename = "improvisacao.musicxml"
            success_message = "Improvisacao gerada com sucesso."
        elif job.skill == "guide_tones":
            operation = self.improvisor_client.generate_guidetones
            output_filename = "guide_tones.musicxml"
            success_message = "Guide tones gerados com sucesso."
        else:
            raise ValueError("Skill musical não suportada.")

        input_artifact = next(
            (
                artifact
                for artifact in job.artifacts
                if artifact.role == "input"
                and artifact.relative_path.lower().endswith(".ls")
            ),
            None,
        )
        if input_artifact is None:
            raise ValueError("Job musical sem artefato .ls de entrada.")

        input_path = self.artifact_store.resolve(input_artifact.relative_path)
        output_relative, output_path = self.artifact_store.job_path(
            job.id, "output.xml"
        )

        instrument = job.dados.get("instrument", "concert")

        if job.skill == "guide_tones" and job.dados.get("dual") is True:
            if instrument not in ("concert", "tenor", "alto"):
                raise ValueError("Instrumento musical nao suportado.")

            await self.improvisor_client.generate_dual_guidetones(
                input_path, output_path, instrument=instrument
            )

            output_filename = (
                f"guide_tones_duplo_{instrument}.musicxml"
            )
            success_message = (
                "Guide tones em duas vozes gerados com sucesso."
            )

        elif job.skill == "improvisation":
            if instrument not in ("concert", "tenor", "alto"):
                raise ValueError("Instrumento musical nao suportado.")

            await operation(
                input_path, output_path, instrument=instrument
            )

            output_filename = f"improvisacao_{instrument}.musicxml"

        elif job.skill == "guide_tones" and instrument != "concert":
            if instrument not in ("tenor", "alto"):
                raise ValueError("Instrumento musical nao suportado.")

            await operation(
                input_path, output_path, instrument=instrument
            )

            output_filename = f"guide_tones_{instrument}.musicxml"
            success_message = (
                f"Guide tones para sax {instrument} gerados com sucesso."
            )
        else:
            await operation(input_path, output_path)

        job.artifacts.append(
            JobArtifact(
                role="output",
                relative_path=output_relative,
                filename=output_filename,
                media_type=self._OUTPUT_MEDIA_TYPE,
            )
        )
        if job.skill in ("guide_tones", "improvisation"):
            try:
                midi_outputs = MidiService.generate(
                    output_path,
                    output_path.parent,
                )

                midi_artifacts = []

                for midi_path in midi_outputs.values():
                    relative, expected_path = self.artifact_store.job_path(
                        job.id, midi_path.name
                    )

                    if midi_path.resolve() != expected_path.resolve():
                        raise ValueError("Caminho MIDI inesperado.")

                    midi_artifacts.append(
                        JobArtifact(
                            role="output",
                            relative_path=relative,
                            filename=midi_path.name,
                            media_type="audio/midi",
                        )
                    )

                job.artifacts.extend(midi_artifacts)

                success_message += (
                    f" {len(midi_artifacts)} arquivo(s) MIDI gerado(s)."
                )

            except Exception:
                logger.exception(
                    "Falha na geracao MIDI do Job %s", job.id
                )
                success_message += (
                    " Partitura disponivel, mas a geracao MIDI falhou."
                )

        if job.skill in ("guide_tones", "improvisation"):
            try:
                pdf_filename = (
                    output_filename.rsplit(".", 1)[0] + ".pdf"
                )

                pdf_relative, pdf_path = (
                    self.artifact_store.job_path(
                        job.id, pdf_filename
                    )
                )

                await PdfService.generate(
                    output_path, pdf_path
                )

                job.artifacts.append(
                    JobArtifact(
                        role="output",
                        relative_path=pdf_relative,
                        filename=pdf_filename,
                        media_type="application/pdf",
                    )
                )

                success_message += " Partitura PDF gerada."

            except Exception:
                logger.exception(
                    "Falha na geracao PDF do Job %s", job.id
                )
                success_message += (
                    " MusicXML disponivel, mas o PDF falhou."
                )

        return success_message
