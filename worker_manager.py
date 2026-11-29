"""Controle do ciclo de vida dos workers especializados."""

from __future__ import annotations

import asyncio
from pathlib import Path

from agent_runner import AgentRunner
from artifact_store import ArtifactStore
from improvisor_client import ImproVisorClient
from job_event_bus import JobEventBus
from job_registry import JobRegistry
from queue_manager import QueueManager
from workers.base_worker import BaseWorker
from workers.music_worker import MusicWorker
from workers.service_worker import ServiceWorker
from workers.text_worker import TextWorker
from workers.video_worker import VideoWorker


class WorkerManager:
    """Inicia e interrompe os workers associados às filas do sistema."""

    def __init__(
        self,
        queue_manager: QueueManager,
        agent_runner: AgentRunner | None = None,
        event_bus: JobEventBus | None = None,
        job_registry: JobRegistry | None = None,
        improvisor_client: ImproVisorClient | None = None,
        artifact_store: ArtifactStore | None = None,
        paid_tasks_db_path: Path | None = None,
    ) -> None:
        self.queue_manager = queue_manager
        self.agent_runner = agent_runner
        self.event_bus = event_bus or JobEventBus()
        self.job_registry = job_registry
        if improvisor_client is None:
            raise ValueError("ImproVisorClient é obrigatório no WorkerManager.")
        self.improvisor_client = improvisor_client
        self.artifact_store = artifact_store or ArtifactStore("artifacts")
        self.paid_tasks_db_path = paid_tasks_db_path
        self.workers: dict[str, BaseWorker] = {}
        self.tasks: dict[str, asyncio.Task[None]] = {}

    async def start(self) -> None:
        """Cria e inicia um worker por fila, sem duplicar workers ativos."""
        if self.tasks:
            return

        self.workers = {
            "mkivideos": VideoWorker(
                self.queue_manager,
                agent_runner=self.agent_runner,
                artifact_store=self.artifact_store,
                event_bus=self.event_bus,
                job_registry=self.job_registry,
                paid_tasks_db_path=self.paid_tasks_db_path,
            ),
            "mkitextos": TextWorker(
                self.queue_manager,
                artifact_store=self.artifact_store,
                event_bus=self.event_bus,
                job_registry=self.job_registry,
                agent_runner=self.agent_runner,
                paid_tasks_db_path=self.paid_tasks_db_path,
            ),
            "mkiservicos": ServiceWorker(
                self.queue_manager,
                event_bus=self.event_bus,
                job_registry=self.job_registry,
            ),
            "mkimusica": MusicWorker(
                self.queue_manager,
                improvisor_client=self.improvisor_client,
                artifact_store=self.artifact_store,
                event_bus=self.event_bus,
                job_registry=self.job_registry,
            ),
        }

        self.tasks = {
            fila: asyncio.create_task(
                worker.run(),
                name=f"worker-{fila}",
            )
            for fila, worker in self.workers.items()
        }

    async def stop(self) -> None:
        """Cancela os workers ativos e aguarda o encerramento."""
        tasks = tuple(self.tasks.values())

        if not tasks:
            return

        for task in tasks:
            task.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)

        self.tasks = {}
        self.workers = {}
