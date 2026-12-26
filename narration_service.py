"""Preparação inteligente de narrações para produção audiovisual."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from kokoro_service import gerar_narracao_kokoro

from agent_runner import AgentRunner
from artifact_store import ArtifactStore
from audio_service import (
    gerar_voz,
    medir_duracao,
    validar_duracao,
)
from job import Job
from kie_client import KieClient
from paid_task_guard import PaidTaskGuard
from elevenlabs_service import (
    gerar_narracao_premium,
    VOZ_BRIAN,
)
from roteiro_validator import (
    contar_palavras,
    extrair_duracao,
    extrair_narracao,
    limite_palavras,
    validar_roteiro,
)


logger = logging.getLogger(__name__)


class NarrationError(RuntimeError):
    """Indica que a narração não pôde ser aprovada."""


@dataclass(frozen=True, slots=True)
class NarrationResult:
    resposta: str
    texto: str
    relative_path: str
    audio_path: Path
    duracao_real: float
    duracao_alvo: int
    tentativas: int
    motor: str = "edge_tts"
    aprovado: bool = True
    observacao: str = ""
    task_id: str | None = None
    original_path: Path | None = None
    studio_path: Path | None = None


class NarrationService:
    """Gera, mede e revisa locuções automaticamente."""

    def __init__(
        self,
        agent_runner: AgentRunner,
        artifact_store: ArtifactStore,
        max_revisoes: int = 2,
    ) -> None:
        if max_revisoes < 0:
            raise ValueError("Quantidade de revisões inválida.")

        self.agent_runner = agent_runner
        self.artifact_store = artifact_store
        self.max_revisoes = max_revisoes

    async def preparar(
        self,
        job: Job,
        resposta: str,
        voz: str = "pt-BR-AntonioNeural",
        motor: str = "edge_tts",
    ) -> NarrationResult:

        if motor not in ("edge_tts", "kokoro"):
            raise ValueError("Motor de narracao invalido.")

        alvo = extrair_duracao(job.descricao)

        if alvo is None or alvo <= 0:
            raise NarrationError(
                "Informe uma duração positiva para a narração."
            )

        relative_path, audio_path = self.artifact_store.job_path(
            job.id,
            "narracao.mp3",
        )

        _, temporario = self.artifact_store.job_path(
            job.id,
            "narracao-temporaria.mp3",
        )

        limite = limite_palavras(alvo)
        motivo = ""

        try:
            for tentativa in range(1, self.max_revisoes + 2):

                aprovado_texto, motivo = validar_roteiro(
                    job.descricao,
                    resposta,
                )

                texto = extrair_narracao(resposta)
                orientacao = ""

                if aprovado_texto and texto:

                    temporario.unlink(missing_ok=True)

                    original_path = None
                    studio_path = None

                    if motor == "kokoro":
                        with TemporaryDirectory(
                            prefix=".kokoro-revisao-",
                            dir=audio_path.parent,
                        ) as pasta:
                            resultado = await gerar_narracao_kokoro(
                                texto, Path(pasta),
                                pitch=job.dados.get("pitch", 0.0),
                                velocidade=job.dados.get(
                                    "velocidade", 0.85
                                ),
                            )
                            duracao = resultado["duracao_real"]
                            aprovado, acao = validar_duracao(duracao, alvo)

                            if aprovado:
                                original_path = audio_path.with_name(
                                    "narracao-kokoro-original.wav"
                                )
                                studio_path = audio_path.with_name(
                                    "narracao-kokoro-studio.wav"
                                )
                                resultado["original"].replace(original_path)
                                resultado["studio"].replace(studio_path)
                                resultado["mp3"].replace(temporario)
                    else:
                        await gerar_voz(
                            texto=texto,
                            output_path=temporario,
                            voz=voz,
                        )
                        duracao = await medir_duracao(temporario)
                        aprovado, acao = validar_duracao(duracao, alvo)

                    palavras = contar_palavras(texto)

                    logger.info(
                        "Job %s | Narracao %s/%s | "
                        "Palavras=%s | Audio=%.3fs | "
                        "Alvo=%ss | Resultado=%s",
                        job.id,
                        tentativa,
                        self.max_revisoes + 1,
                        palavras,
                        duracao,
                        alvo,
                        acao,
                    )

                    if aprovado:
                        temporario.replace(audio_path)

                        return NarrationResult(
                            resposta=resposta,
                            texto=texto,
                            relative_path=relative_path,
                            audio_path=audio_path,
                            duracao_real=duracao,
                            duracao_alvo=alvo,
                            tentativas=tentativa,
                            motor=motor,
                            original_path=original_path,
                            studio_path=studio_path,
                        )

                    motivo = (
                        f"Duração real: {duracao:.3f}s. "
                        f"Duração alvo: {alvo}s. "
                        f"Necessário {acao} a narração."
                    )

                    meta = round(
                        palavras / duracao * alvo * 0.85
                    )

                    if acao == "ampliar":
                        meta = max(palavras + 1, meta)
                    elif acao == "reduzir":
                        meta = min(palavras - 1, meta)

                    meta = max(1, min(limite, meta))

                    orientacao = (
                        f"A narracao anterior tinha "
                        f"{palavras} palavras.\n"
                        f"Velocidade real observada: "
                        f"{palavras / duracao * 60:.1f} "
                        "palavras por minuto.\n"
                        f"Nova meta: {meta} palavras.\n"
                        "Ajuste efetivamente o texto falado "
                        "para se aproximar dessa meta.\n"
                        "Nao altere apenas a duracao "
                        "estimada informada na resposta.\n"
                    )

                if tentativa > self.max_revisoes:
                    break

                instrucao = (
                    f"{job.descricao}\n\n"
                    "REVISÃO OBRIGATÓRIA DA NARRAÇÃO:\n"
                    f"{motivo}\n"
                    f"{orientacao}"
                    f"Limite máximo: {limite} palavras.\n"
                    f"Busque uma duração entre "
                    f"{alvo * 0.70:.2f} e {alvo} segundos.\n"
                    "Preserve os fatos fornecidos pelo usuário.\n"
                    "Não invente datas, nomes ou informações.\n"
                    "Mantenha a naturalidade da locução.\n"
                    "Entregue a resposta completa no formato "
                    "original da skill.\n\n"
                    f"RESPOSTA ANTERIOR:\n{resposta}"
                )

                job_revisao = replace(
                    job,
                    descricao=instrucao,
                )

                resposta = await self.agent_runner.run(
                    job_revisao
                )

            raise NarrationError(
                "Narração não aprovada após as tentativas "
                f"permitidas. Motivo: {motivo}"
            )

        finally:
            temporario.unlink(missing_ok=True)


    async def preparar_premium(
        self,
        job: Job,
        resposta: str,
        guard: PaidTaskGuard,
        cliente: KieClient,
        autorizado: bool = False,
        voz: str = VOZ_BRIAN,
    ) -> NarrationResult:
        """Prepara uma locucao premium sem repeticao paga."""

        if autorizado is not True:
            raise PermissionError(
                "Narracao premium nao autorizada."
            )

        alvo = extrair_duracao(job.descricao)

        if alvo is None or alvo <= 0:
            raise NarrationError(
                "Informe uma duracao positiva."
            )

        limite = limite_palavras(alvo)

        for tentativa in range(1, self.max_revisoes + 2):

            aprovado_texto, motivo = validar_roteiro(
                job.descricao, resposta
            )

            texto = extrair_narracao(resposta)

            if aprovado_texto and texto:
                break

            if tentativa > self.max_revisoes:
                raise NarrationError(
                    f"Texto premium nao aprovado: {motivo}"
                )

            instrucao = (
                f"{job.descricao}\n\n"
                "REVISAO OBRIGATORIA DA NARRACAO:\n"
                f"Motivo: {motivo}\n"
                f"Limite: {limite} palavras.\n"
                "Use portugues brasileiro natural.\n"
                "Nao invente fatos, nomes ou datas.\n"
                "Nao use tags ou instrucoes vocais.\n"
                "Preserve o formato original da skill.\n\n"
                f"RESPOSTA ANTERIOR:\n{resposta}"
            )

            resposta = await self.agent_runner.run(
                replace(job, descricao=instrucao)
            )

        relative_path, audio_path = (
            self.artifact_store.job_path(
                job.id, "narracao-premium.mp3"
            )
        )

        resultado = await gerar_narracao_premium(
            job_id=job.id,
            texto=texto,
            output_path=audio_path,
            guard=guard,
            cliente=cliente,
            autorizado=True,
            voz=voz,
        )

        duracao = resultado["duracao_real"]

        aprovado, acao = validar_duracao(
            duracao, alvo
        )

        observacao = ""

        if not aprovado:
            observacao = (
                f"Duracao fora do intervalo desejado: "
                f"{duracao:.2f}s para {alvo}s. "
                "Audio preservado. "
                "Nenhuma nova geracao paga realizada."
            )

        logger.info(
            "Job %s | ElevenLabs | Audio=%.3fs | "
            "Alvo=%ss | Resultado=%s",
            job.id,
            duracao,
            alvo,
            acao,
        )

        return NarrationResult(
            resposta=resposta,
            texto=texto,
            relative_path=relative_path,
            audio_path=audio_path,
            duracao_real=duracao,
            duracao_alvo=alvo,
            tentativas=tentativa,
            motor="elevenlabs",
            aprovado=aprovado,
            observacao=observacao,
            task_id=resultado["task_id"],
        )
