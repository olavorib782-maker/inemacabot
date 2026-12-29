"""Serviço para transformar mensagens reconhecidas em trabalhos enfileirados."""

from __future__ import annotations

import re

import logging
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

from artifact_store import ArtifactStore
from job import Job
from job import JobStatus
from job_artifact import JobArtifact
from job_registry import JobRegistry
from leadsheet_builder import LeadsheetBuilder
from queue_manager import QueueManager
from router import Router


logger = logging.getLogger(__name__)
_GUIDE_TONES_MARKER = "guide tones para"
_GUIDE_TONES_DUAL_MARKER = "guide tones duplo para"
_MAX_GUIDE_TONES_MESSAGE_LENGTH = 2000
_MAX_GUIDE_TONES_PROGRESSION_LENGTH = 1024


class GuideTonesRequestError(ValueError):
    """Indica uma solicitação textual de guide tones malformada."""


def _guide_tones_marker(message: str) -> str:
    if _GUIDE_TONES_DUAL_MARKER in message.casefold():
        return _GUIDE_TONES_DUAL_MARKER
    return _GUIDE_TONES_MARKER


def extract_guide_tones_instrument(message: str) -> str:
    marker = _guide_tones_marker(message)
    marker_index = message.casefold().find(marker)

    if marker_index < 0:
        raise GuideTonesRequestError("Marcador de guide tones ausente.")

    progression = message[
        marker_index + len(marker):
    ].strip()

    prefix = progression.casefold()

    for label, instrument in (
        ("sax tenor:", "tenor"),
        ("sax alto:", "alto"),
    ):
        if prefix.startswith(label):
            return instrument

    if prefix.startswith("sax "):
        raise GuideTonesRequestError(
            "Use sax tenor: ou sax alto: antes da progressao."
        )

    return "concert"


def extract_guide_tones_chords(message: str) -> list[str]:
    """Extrai barras separadas por ``|`` sem interpretar harmonia."""
    if len(message) > _MAX_GUIDE_TONES_MESSAGE_LENGTH:
        raise GuideTonesRequestError("A solicitação de guide tones é muito longa.")

    marker = _guide_tones_marker(message)
    marker_index = message.casefold().find(marker)
    if marker_index < 0:
        raise GuideTonesRequestError("Marcador de guide tones ausente.")

    progression = message[marker_index + len(marker) :].strip()
    instrument = extract_guide_tones_instrument(message)

    if instrument != "concert":
        progression = progression.split(":", 1)[1].strip()

    if not progression:
        raise GuideTonesRequestError("A progressão harmônica está ausente.")
    if len(progression) > _MAX_GUIDE_TONES_PROGRESSION_LENGTH:
        raise GuideTonesRequestError("A progressão harmônica é muito longa.")

    bars = progression.split("|")
    if bars[-1].strip() == "":
        bars.pop()
    if not bars or any(not bar.strip() for bar in bars):
        raise GuideTonesRequestError("A progressão contém um compasso vazio.")

    return [bar.strip() for bar in bars]


def parse_video_caption(text: str) -> tuple[str, str, str]:
    """Separa a legenda do Telegram em fala, direção visual e voz."""

    text = text.strip()

    if not text:
        return "", "", ""

    linhas = [
        linha.strip()
        for linha in text.splitlines()
        if linha.strip()
    ]

    tem_campos = any(
        linha.casefold().startswith(
            ("fala:", "direcao:", "direção:", "voz:")
        )
        for linha in linhas
    )

    # Compatibilidade com o comportamento antigo:
    # texto comum continua sendo tratado como fala.
    if not tem_campos:
        return text, "", ""

    fala: list[str] = []
    direcao: list[str] = []
    voz: list[str] = []
    campo_atual: str | None = None

    for linha in linhas:
        normalizada = linha.casefold()

        if normalizada.startswith("fala:"):
            campo_atual = "fala"
            conteudo = linha.split(":", 1)[1].strip()
            if conteudo:
                fala.append(conteudo)
            continue

        if normalizada.startswith(("direcao:", "direção:")):
            campo_atual = "direcao"
            conteudo = linha.split(":", 1)[1].strip()
            if conteudo:
                direcao.append(conteudo)
            continue

        if normalizada.startswith("voz:"):
            campo_atual = "voz"
            conteudo = linha.split(":", 1)[1].strip()
            if conteudo:
                voz.append(conteudo)
            continue

        # Permite continuar o campo na linha seguinte.
        if campo_atual == "fala":
            fala.append(linha)
        elif campo_atual == "direcao":
            direcao.append(linha)
        elif campo_atual == "voz":
            voz.append(linha)

    return (
        " ".join(fala).strip(),
        " ".join(direcao).strip(),
        " ".join(voz).strip(),
    )


class NarrationReferenceError(ValueError):
    """Solicitacao invalida de reutilizacao de narracao."""


def parse_narration_reference(
    text: str,
) -> tuple[str | None, bool, str]:
    """Extrai referencia de narracao e autorizacao."""
    from uuid import UUID

    campos = {}
    restantes = []

    for linha in text.splitlines():
        chave, separador, valor = linha.partition(":")
        chave = chave.strip().casefold()

        if separador and chave in (
            "narracao", "narração",
            "autorizar video", "autorizar vídeo",
        ):
            campo = (
                "narracao"
                if chave in ("narracao", "narração")
                else "autorizacao"
            )

            if campo in campos:
                raise NarrationReferenceError("Campo duplicado na legenda.")

            campos[campo] = valor.strip()
        else:
            restantes.append(linha)

    if not campos:
        return None, False, text

    referencia = campos.get("narracao")

    if not referencia:
        raise NarrationReferenceError("Informe o ID da narracao.")

    try:
        referencia = str(UUID(referencia))
    except ValueError:
        raise NarrationReferenceError("ID de narracao invalido.") from None

    autorizado = (
        campos.get("autorizacao", "").casefold() == "sim"
    )

    return referencia, autorizado, "\n".join(restantes)


def parse_video_motor(text: str) -> tuple[str | None, str]:
    """Extrai e valida o motor de video da legenda."""
    motores = {
        "kling": "kling_avatar",
        "kling_avatar": "kling_avatar",
        "infinitetalk": "infinite_talk",
        "infinite_talk": "infinite_talk",
    }

    motor = None
    restantes = []

    for linha in text.splitlines():
        chave, separador, valor = linha.partition(":")

        if separador and chave.strip().casefold() == "motor":
            if motor is not None:
                raise NarrationReferenceError(
                    "Campo Motor duplicado."
                )

            motor = motores.get(valor.strip().casefold())

            if motor is None:
                raise NarrationReferenceError(
                    "Motor invalido. Use kling ou infinitetalk."
                )
        else:
            restantes.append(linha)

    return motor, "\n".join(restantes)


class JobService:
    """Cria e enfileira trabalhos a partir das decisões do roteador."""

    def __init__(
        self,
        router: Router,
        queue_manager: QueueManager,
        job_registry: JobRegistry,
        leadsheet_builder: LeadsheetBuilder | None = None,
        artifact_store: ArtifactStore | None = None,
    ) -> None:
        self.router = router
        self.queue_manager = queue_manager
        self.job_registry = job_registry
        self.leadsheet_builder = leadsheet_builder
        self.artifact_store = artifact_store

    async def submit(self, chat_id: int, message: str) -> Job | None:
        """Enfileira um trabalho reconhecido ou retorna ``None`` para conversa normal."""
        decision = self.router.route(message)
        if not decision.is_job:
            return None
        if decision.skill == "improvisation":
            normalized = re.sub(
                r"improvisa(?:ç|c)(?:ã|a)o para",
                "guide tones para",
                message,
                count=1,
                flags=re.IGNORECASE,
            )

            normalized = re.sub(
                r"(guide tones para)\s+concerto\s*:",
                r"\1",
                normalized,
                count=1,
                flags=re.IGNORECASE,
            )

            chords = extract_guide_tones_chords(normalized)
            instrument = extract_guide_tones_instrument(normalized)

            return await self.submit_guide_tones(
                chat_id, chords,
                instrument=instrument,
                skill="improvisation",
            )

        if decision.skill == "guide_tones":
            chords = extract_guide_tones_chords(message)
            instrument = extract_guide_tones_instrument(message)

            if _guide_tones_marker(message) == _GUIDE_TONES_DUAL_MARKER:
                return await self.submit_guide_tones(
                    chat_id, chords, instrument=instrument, dual=True
                )

            if instrument == "concert":
                return await self.submit_guide_tones(chat_id, chords)

            return await self.submit_guide_tones(
                chat_id, chords, instrument=instrument
            )

        job = Job(
            chat_id=chat_id,
            fila=decision.fila,
            tipo=decision.tipo,
            skill=decision.skill,
            titulo=message,
            descricao=message,
            dados={
                "gerar_audio": True,
                "motor_voz": "elevenlabs",
                "premium_autorizado": True,
            } if (
                decision.skill == "texto_avatar"
                and message.casefold().startswith(
                    ("texto avatar com voz brian ",
                     "crie um texto avatar com voz brian ")
                )
            ) else {
                "gerar_audio": True,
                "motor_voz": "kokoro",
                "voz": "pm_alex",
                "pitch": -1.0 if message.casefold().startswith(
                    ("texto avatar com voz alex grave i ",
                     "crie um texto avatar com voz alex grave i ",
                     "texto avatar com voz alex grave 1 ",
                     "crie um texto avatar com voz alex grave 1 ")
                ) else 0.0,
                "velocidade": 0.80 if message.casefold().startswith(
                    ("texto avatar com voz alex grave i ",
                     "crie um texto avatar com voz alex grave i ",
                     "texto avatar com voz alex grave 1 ",
                     "crie um texto avatar com voz alex grave 1 ")
                ) else 0.85,
            } if (
                decision.skill == "texto_avatar"
                and message.casefold().startswith(
                    ("texto avatar com voz alex,",
                     "crie um texto avatar com voz alex,",
                     "texto avatar com voz alex ",
                     "crie um texto avatar com voz alex ",
                     "texto avatar com kokoro ",
                     "crie um texto avatar com kokoro ")
                )
            ) else {
                "gerar_audio": True,
            } if (
                decision.skill == "texto_avatar"
                and message.casefold().startswith(
                    ("texto avatar com áudio",
                     "texto avatar com audio",
                     "crie um texto avatar com áudio",
                     "crie um texto avatar com audio")
                )
            ) else {},
        )
        self.job_registry.add(job)
        await self.queue_manager.put(job)
        return job

    async def _validar_reutilizacao(
        self,
        chat_id: int,
        referencia: str,
        autorizado: bool,
        legenda: str,
    ) -> None:
        from narration_reuse import recuperar_narracao

        if autorizado is not True:
            raise NarrationReferenceError(
                "Producao de video nao autorizada. "
                "Informe Autorizar video: sim."
            )

        direcao_iniciada = False

        for linha in legenda.splitlines():
            linha = linha.strip()

            if not linha:
                continue

            chave, separador, _ = linha.partition(":")
            chave = chave.strip().casefold()

            if separador and chave in {"fala", "voz"}:
                raise NarrationReferenceError(
                    "Nao combine narracao existente com Fala ou Voz."
                )

            if separador and chave in {"direcao", "direção"}:
                direcao_iniciada = True
                continue

            if not direcao_iniciada:
                raise NarrationReferenceError(
                    "Use Direcao: para instrucoes visuais."
                )

        if self.artifact_store is None:
            raise NarrationReferenceError(
                "Armazenamento de narracoes indisponivel."
            )

        try:
            await recuperar_narracao(
                referencia,
                chat_id,
                self.job_registry,
                self.artifact_store,
            )
        except ValueError as error:
            raise NarrationReferenceError(
                "Narracao indisponivel ou invalida."
            ) from error

    async def submit_video_photo(
        self,
        chat_id: int,
        job_id: str,
        relative_path: str,
        prompt: str,
    ) -> Job:
        """Persiste e enfileira um Job de vídeo a partir de uma foto enviada."""

        referencia, autorizado, legenda = (
            parse_narration_reference(prompt)
        )

        dados: dict[str, str | bool] = {}

        motor, legenda = parse_video_motor(legenda)

        if motor is not None and referencia is None:
            raise NarrationReferenceError(
                "A selecao de Motor exige uma narracao aprovada."
            )

        if referencia is not None:
            if motor is not None:
                dados["motor_fala"] = motor

            await self._validar_reutilizacao(
                chat_id,
                referencia,
                autorizado,
                legenda,
            )

            dados["narracao_job_id"] = referencia
            dados["video_autorizado"] = autorizado

            partes_direcao = []

            for linha in legenda.splitlines():
                chave, separador, valor = linha.partition(":")

                if separador and chave.strip().casefold() in {
                    "direcao", "direção"
                }:
                    partes_direcao.append(valor.strip())
                else:
                    partes_direcao.append(linha.strip())

            direcao = " ".join(
                parte for parte in partes_direcao if parte
            )

            fala = ""
            voz = ""

        else:
            fala, direcao, voz = parse_video_caption(prompt)

        if fala:
            dados["fala"] = fala

            vozes = {
                "feminina": "pt-BR-FranciscaNeural",
                "feminino": "pt-BR-FranciscaNeural",
                "francisca": "pt-BR-FranciscaNeural",
                "masculina": "pt-BR-AntonioNeural",
                "masculino": "pt-BR-AntonioNeural",
                "antonio": "pt-BR-AntonioNeural",
                "antônio": "pt-BR-AntonioNeural",
            }

            dados["voz"] = vozes.get(
                voz.casefold(),
                "pt-BR-AntonioNeural",
            )

        if direcao:
            dados["direcao"] = direcao

        job = Job(
            id=job_id,
            chat_id=chat_id,
            fila="mkivideos",
            tipo="video",
            skill="foto_para_video",
            titulo="Gerar vídeo a partir de foto",
            descricao=prompt or "Foto recebida pelo Telegram",
            dados=dados,
            artifacts=[
                JobArtifact(
                    role="input",
                    relative_path=relative_path,
                    filename="input.jpg",
                    media_type="image/jpeg",
                )
            ],
        )
        self.job_registry.add(job)
        await self.queue_manager.put(job)
        return job

    async def submit_music_document(
        self,
        chat_id: int,
        job_id: str,
        friendly_filename: str,
        relative_path: str,
    ) -> Job:
        """Persiste e enfileira um `.ls` já salvo na raiz controlada."""
        job = Job(
            id=job_id,
            chat_id=chat_id,
            fila="mkimusica",
            tipo="musica",
            skill="leadsheet_para_musicxml",
            titulo=f"Converter {friendly_filename} para MusicXML",
            descricao="Conversão de leadsheet para MusicXML.",
            artifacts=[
                JobArtifact(
                    role="input",
                    relative_path=relative_path,
                    filename=friendly_filename,
                    media_type="application/x-improvisor-leadsheet",
                )
            ],
        )
        self.job_registry.add(job)
        await self.queue_manager.put(job)
        return job

    async def submit_guide_tones(
        self, chat_id: int, chords: Sequence[str],
        instrument: str = "concert",
        dual: bool = False,
        skill: str = "guide_tones",
    ) -> Job:
        """Cria, persiste e enfileira um Job a partir de acordes estruturados."""
        if self.leadsheet_builder is None or self.artifact_store is None:
            raise RuntimeError("Dependências de guide tones não configuradas.")

        if instrument not in ("concert", "tenor", "alto"):
            raise GuideTonesRequestError("Instrumento nao suportado.")

        if skill not in ("guide_tones", "improvisation"):
            raise ValueError("Skill musical nao suportada.")

        content = self.leadsheet_builder.render_guidetones(chords)

        if skill == "improvisation":
            content = content.replace(
                "(title Guide Tones)",
                "(title Improvisacao)",
                1,
            )
        job = Job(
            chat_id=chat_id,
            fila="mkimusica",
            tipo="musica",
            skill=skill,
            titulo=(
                "Gerar improvisacao"
                if skill == "improvisation"
                else "Gerar guide tones"
            ),
            descricao=(
                "Geracao de improvisacao harmonizada."
                if skill == "improvisation"
                else "Geração de guide tones a partir de uma progressão harmônica."
            ),
            dados={
                **({"instrument": instrument}
                   if instrument != "concert" else {}),
                **({"dual": True} if dual else {}),
            },
        )
        relative_path, input_path = self.artifact_store.job_path(job.id, "input.ls")

        try:
            input_path.write_text(content, encoding="utf-8")
        except OSError:
            self._remove_artifact(input_path)
            raise

        job.artifacts.append(
            JobArtifact(
                role="input",
                relative_path=relative_path,
                filename=f"{skill}.ls",
                media_type="application/x-improvisor-leadsheet",
            )
        )

        try:
            self.job_registry.add(job)
        except BaseException:
            self._remove_artifact(input_path)
            raise

        try:
            await self.queue_manager.put(job)
        except BaseException:
            job.status = JobStatus.ERRO
            job.atualizada_em = datetime.now(timezone.utc)
            try:
                self.job_registry.update(job)
            except Exception:
                logger.exception(
                    "Falha ao persistir erro de enqueue do Job de guide tones %s.",
                    job.id,
                )
            raise

        return job

    @staticmethod
    def _remove_artifact(path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.exception("Falha ao remover artifact incompleto de guide tones.")
