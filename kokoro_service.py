"""Integracao local e assincrona com Kokoro ONNX."""

from __future__ import annotations

import asyncio
import os
import signal
from pathlib import Path


KOKORO_BASE = Path.home() / "laboratorio-opensource/kokoro"
KOKORO_PYTHON = KOKORO_BASE / ".venv/bin/python"
KOKORO_LOCUTOR = KOKORO_BASE / "locutor.py"

TIMEOUT_GERACAO = 180
TIMEOUT_CONVERSAO = 60

VOZ_PADRAO = "pm_alex"
VELOCIDADE_PADRAO = 0.85
PITCH_PADRAO = 0.0


class KokoroError(RuntimeError):
    """Falha na producao local de audio."""


async def _executar(
    *comando: str,
    timeout: float,
) -> None:
    """Executa subprocesso com isolamento e limite de tempo."""

    permitidas = ("HOME", "LANG", "LC_ALL", "LC_CTYPE", "TZ")
    env = {k: os.environ[k] for k in permitidas if k in os.environ}
    env["PATH"] = "/usr/local/bin:/usr/bin:/bin"
    env["OMP_NUM_THREADS"] = "2"
    env["OPENBLAS_NUM_THREADS"] = "1"

    proc = await asyncio.create_subprocess_exec(
        *comando,
        env=env,
        start_new_session=True,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )

    try:
        await asyncio.wait_for(
            proc.wait(),
            timeout=timeout,
        )
    except (asyncio.TimeoutError, asyncio.CancelledError):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

        await proc.wait()
        raise

    if proc.returncode != 0:
        raise KokoroError(
            f"Processamento local falhou: codigo {proc.returncode}."
        )


from tempfile import TemporaryDirectory
from audio_service import validar_audio_mp3, medir_duracao

_LOCK_GERACAO = asyncio.Lock()


async def gerar_narracao_kokoro(
    texto: str,
    output_dir: Path,
    *,
    pitch: float = PITCH_PADRAO,
    velocidade: float = VELOCIDADE_PADRAO,
) -> dict:
    """Produz locucao local nos formatos WAV e MP3."""

    if not -3 <= pitch <= 3:
        raise ValueError("Pitch fora do limite permitido.")

    if not 0.65 <= velocidade <= 1.15:
        raise ValueError("Velocidade fora do limite permitido.")

    texto = texto.strip()

    if not texto or len(texto) > 2000 or chr(0) in texto:
        raise ValueError("Texto Kokoro invalido.")

    if not KOKORO_PYTHON.is_file():
        raise KokoroError("Ambiente Kokoro indisponivel.")

    if not KOKORO_LOCUTOR.is_file():
        raise KokoroError("Locutor Kokoro indisponivel.")

    output_dir = Path(output_dir).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    nomes = (
        "narracao.wav",
        "narracao_studio.wav",
        "narracao_studio.mp3",
    )

    async with _LOCK_GERACAO:
        if any((output_dir / n).exists() for n in nomes):
            raise KokoroError("Arquivos de saida ja existentes.")

        with TemporaryDirectory(
            prefix=".kokoro-",
            dir=output_dir,
        ) as pasta:
            base = Path(pasta)
            original, studio, mp3 = [
                base / n for n in nomes
            ]

            await _executar(
                "nice", "-n", "10",
                str(KOKORO_PYTHON),
                str(KOKORO_LOCUTOR),
                "--voz", VOZ_PADRAO,
                "--velocidade", str(velocidade),
                "--pitch", str(pitch),
                "--studio",
                "--saida", str(original),
                "--", texto,
                timeout=TIMEOUT_GERACAO,
            )

            for arquivo in (original, studio):
                await _executar(
                    "ffmpeg", "-v", "error", "-xerror",
                    "-i", str(arquivo),
                    "-map", "0:a:0", "-f", "null", "-",
                    timeout=TIMEOUT_CONVERSAO,
                )

            await _executar(
                "ffmpeg", "-hide_banner",
                "-loglevel", "error", "-n",
                "-i", str(studio),
                "-c:a", "libmp3lame",
                "-b:a", "192k",
                "-ar", "44100", "-ac", "1",
                str(mp3),
                timeout=TIMEOUT_CONVERSAO,
            )

            duracao = await validar_audio_mp3(mp3)

            publicados = []

            try:
                for nome in nomes:
                    destino = output_dir / nome
                    os.link(base / nome, destino)
                    publicados.append(destino)
            except Exception:
                for arquivo in publicados:
                    arquivo.unlink(missing_ok=True)
                raise

    return {
        "original": output_dir / nomes[0],
        "studio": output_dir / nomes[1],
        "mp3": output_dir / nomes[2],
        "duracao_real": duracao,
        "motor": "kokoro",
        "voz": VOZ_PADRAO,
        "pitch": pitch,
        "velocidade": velocidade,
    }
