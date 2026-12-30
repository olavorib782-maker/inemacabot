"""Renderizacao de partituras PDF com MuseScore."""

import asyncio
import os
from pathlib import Path


class PdfService:
    """Converte MusicXML em PDF sem interface grafica."""

    @staticmethod
    async def generate(
        musicxml: Path,
        output: Path,
    ) -> Path:
        musicxml = Path(musicxml).resolve()
        output = Path(output).resolve()

        if not musicxml.is_file():
            raise FileNotFoundError(musicxml)

        if output.suffix.lower() != ".pdf":
            raise ValueError("Saida deve ser PDF.")

        temporary = output.with_name(
            output.stem + ".tmp.pdf"
        )
        temporary.unlink(missing_ok=True)

        env = os.environ.copy()
        env["QT_QPA_PLATFORM"] = "offscreen"

        process = await asyncio.create_subprocess_exec(
            "/usr/bin/musescore3",
            "-o",
            str(temporary),
            str(musicxml),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        try:
            _, stderr = await asyncio.wait_for(
                process.communicate(), timeout=60
            )

            if process.returncode != 0:
                raise RuntimeError(
                    stderr.decode(errors="replace")
                )

            if not temporary.is_file():
                raise RuntimeError("PDF nao gerado.")

            with temporary.open("rb") as file:
                if file.read(5) != b"%PDF-":
                    raise RuntimeError("PDF invalido.")

            temporary.replace(output)
            return output

        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

            temporary.unlink(missing_ok=True)
