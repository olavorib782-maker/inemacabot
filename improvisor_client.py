"""Cliente assíncrono isolado para a ponte headless do Impro-Visor."""

from __future__ import annotations

import asyncio
import os
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path


class ImproVisorClientError(RuntimeError):
    """Erro seguro e esperado ao converter um leadsheet."""


@dataclass(frozen=True, slots=True)
class ImproVisorClientConfig:
    """Configuração local necessária para executar a ponte Java."""

    classpath: str
    improvisor_home: Path
    user_home: Path
    java_executable: str = "java"
    timeout_seconds: float = 30.0

    def __post_init__(self) -> None:
        if not self.classpath.strip():
            raise ValueError("classpath não pode ser vazio")
        if not self.java_executable.strip():
            raise ValueError("java_executable não pode ser vazio")
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds deve ser positivo")

    @classmethod
    def from_env(cls) -> "ImproVisorClientConfig":
        """Carrega caminhos locais sem fixá-los no código versionado."""
        try:
            classpath = os.environ["IMPROVISOR_BRIDGE_CLASSPATH"]
            improvisor_home = Path(os.environ["IMPROVISOR_HOME"])
            user_home = Path(os.environ["IMPROVISOR_USER_HOME"])
        except KeyError as error:
            raise ImproVisorClientError(
                "Configuração do Impro-Visor ausente."
            ) from error

        timeout_text = os.getenv("IMPROVISOR_TIMEOUT_SECONDS", "30")
        try:
            timeout = float(timeout_text)
        except ValueError as error:
            raise ImproVisorClientError(
                "Configuração de timeout do Impro-Visor inválida."
            ) from error

        try:
            return cls(
                java_executable=os.getenv("IMPROVISOR_JAVA_EXECUTABLE", "java"),
                classpath=classpath,
                improvisor_home=improvisor_home,
                user_home=user_home,
                timeout_seconds=timeout,
            )
        except ValueError as error:
            raise ImproVisorClientError(
                "Configuração do Impro-Visor inválida."
            ) from error


@dataclass(frozen=True, slots=True)
class ImproVisorConversionResult:
    output_path: Path
    stdout: str
    duration_seconds: float


class ImproVisorClient:
    """Executa somente a classe conhecida ``ImproVisorBridge``."""

    def __init__(self, config: ImproVisorClientConfig) -> None:
        self._config = config

    async def convert(
        self, input_path: str | Path, output_path: str | Path
    ) -> ImproVisorConversionResult:
        return await self._run_bridge(input_path, output_path)

    async def generate_guidetones(
        self,
        input_path: str | Path,
        output_path: str | Path,
        instrument: str = "concert",
    ) -> ImproVisorConversionResult:
        """Gera guide tones em tom de concerto ou transposto."""
        operations = {
            "concert": "guidetones",
            "tenor": "guidetones-tenor",
            "alto": "guidetones-alto",
        }

        if instrument not in operations:
            raise ImproVisorClientError("Instrumento nao suportado.")

        result = await self._run_bridge(
            input_path, output_path, operations[instrument]
        )

        if instrument != "concert":
            self._apply_instrument_metadata(
                result.output_path, instrument
            )

        return result


    async def generate_improvisation(
        self,
        input_path: str | Path,
        output_path: str | Path,
        instrument: str = "concert",
    ) -> ImproVisorConversionResult:
        """Gera improvisacao em tom de concerto ou transposto."""
        operations = {
            "concert": "improvisation",
            "tenor": "improvisation-tenor",
            "alto": "improvisation-alto",
        }

        if instrument not in operations:
            raise ImproVisorClientError("Instrumento nao suportado.")

        result = await self._run_bridge(
            input_path, output_path, operations[instrument]
        )

        if instrument != "concert":
            self._apply_instrument_metadata(
                result.output_path, instrument
            )

        return result


    async def generate_dual_guidetones(
        self,
        input_path: str | Path,
        output_path: str | Path,
        instrument: str = "concert",
    ) -> ImproVisorConversionResult:
        """Gera duas partes complementares em um MusicXML."""
        operations = {
            "concert": "guidetones-dual",
            "tenor": "guidetones-dual-tenor",
            "alto": "guidetones-dual-alto",
        }

        if instrument not in operations:
            raise ImproVisorClientError("Instrumento nao suportado.")

        output = Path(output_path).resolve()
        second = Path(str(output) + ".voice2.xml")
        second.unlink(missing_ok=True)

        try:
            result = await self._run_bridge(
                input_path, output, operations[instrument]
            )

            if not second.is_file():
                raise ImproVisorClientError("Segunda voz ausente.")

            if instrument != "concert":
                self._apply_instrument_metadata(output, instrument)
                self._apply_instrument_metadata(second, instrument)

            self._merge_guide_parts(output, second, instrument)
            return result

        except (Exception, asyncio.CancelledError):
            output.unlink(missing_ok=True)
            raise

        finally:
            second.unlink(missing_ok=True)

    @staticmethod
    def _merge_guide_parts(
        output: Path, second: Path, instrument: str
    ) -> None:
        tree = ET.parse(output)
        root = tree.getroot()
        other = ET.parse(second).getroot()

        part_list = root.find("part-list")

        if part_list is None:
            raise ImproVisorClientError("Lista de partes ausente.")

        names = {
            "concert": "Piano",
            "tenor": "Tenor Saxophone",
            "alto": "Alto Saxophone",
        }

        programs = {
            "concert": "1",
            "tenor": "67",
            "alto": "66",
        }

        for number, source in enumerate((root, other), 1):
            score_part = source.find("./part-list/score-part")
            part = source.find("part")

            if score_part is None or part is None:
                raise ImproVisorClientError("Parte musical ausente.")

            part_id = f"P{number}"
            instrument_id = f"{part_id}-I1"

            score_part.set("id", part_id)
            part.set("id", part_id)

            fields = {
                "part-name": f"{names[instrument]} - Voz {number}",
                "score-instrument/instrument-name": names[instrument],
                "midi-instrument/midi-channel": str(number),
                "midi-instrument/midi-program": programs[instrument],
            }

            for path, value in fields.items():
                element = score_part.find(path)
                if element is None:
                    raise ImproVisorClientError(
                        "Metadados da parte ausentes."
                    )
                element.text = value

            for tag in ("score-instrument", "midi-instrument"):
                score_part.find(tag).set("id", instrument_id)

            for element in part.findall(".//instrument"):
                element.set("id", instrument_id)

            if number == 2:
                part_list.append(score_part)
                root.append(part)

        root.set("version", "2.0")
        root.find("movement-title").text = "Guide Tones - Dueto"

        temporary = output.with_suffix(".xml.merge")

        try:
            tree.write(
                temporary,
                encoding="utf-8",
                xml_declaration=True,
            )
            ET.parse(temporary)
            temporary.replace(output)
        finally:
            temporary.unlink(missing_ok=True)

    @staticmethod
    def _apply_instrument_metadata(
        output_path: Path, instrument: str
    ) -> None:
        profiles = {
            "tenor": ("Tenor Saxophone", 67, -1, -2, -1),
            "alto": ("Alto Saxophone", 66, -5, -9, 0),
        }

        name, program, diatonic, chromatic, octave = profiles[instrument]

        tree = ET.parse(output_path)
        root = tree.getroot()

        fields = {
            "./part-list/score-part/part-name": name,
            "./part-list/score-part/score-instrument/instrument-name": name,
            "./part-list/score-part/midi-instrument/midi-program": str(program),
        }

        for path, value in fields.items():
            element = root.find(path)
            if element is None:
                raise ImproVisorClientError(
                    "Estrutura instrumental MusicXML ausente."
                )
            element.text = value

        attributes = root.find("./part/measure/attributes")

        if attributes is None:
            raise ImproVisorClientError(
                "Atributos MusicXML ausentes."
            )

        for previous in attributes.findall("transpose"):
            attributes.remove(previous)

        transpose = ET.SubElement(attributes, "transpose")
        ET.SubElement(transpose, "diatonic").text = str(diatonic)
        ET.SubElement(transpose, "chromatic").text = str(chromatic)

        if octave:
            ET.SubElement(transpose, "octave-change").text = str(octave)

        root.set("version", "2.0")

        temporary = output_path.with_suffix(".xml.part")

        try:
            tree.write(
                temporary,
                encoding="utf-8",
                xml_declaration=True,
            )
            ET.parse(temporary)
            temporary.replace(output_path)
        finally:
            temporary.unlink(missing_ok=True)

    async def _run_bridge(
        self,
        input_path: str | Path,
        output_path: str | Path,
        *operation_args: str,
    ) -> ImproVisorConversionResult:
        input_file = Path(input_path).resolve()
        output_file = Path(output_path).resolve()
        self._validate_paths(input_file, output_file)

        # Impede que um XML antigo seja confundido com a saída desta execução.
        try:
            output_file.unlink(missing_ok=True)
        except OSError as error:
            raise ImproVisorClientError(
                "Não foi possível preparar o arquivo de saída."
            ) from error

        command = (
            self._config.java_executable,
            "-Djava.awt.headless=true",
            f"-Duser.home={self._config.user_home}",
            "-Xmx256m",
            "-cp",
            self._config.classpath,
            "ImproVisorBridge",
            *operation_args,
            str(input_file),
            str(output_file),
        )

        started_at = time.monotonic()
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                cwd=str(self._config.improvisor_home),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except (OSError, ValueError) as error:
            raise ImproVisorClientError(
                "Não foi possível iniciar a conversão musical."
            ) from error

        try:
            stdout_bytes, _stderr_bytes = await asyncio.wait_for(
                process.communicate(), timeout=self._config.timeout_seconds
            )
        except TimeoutError as error:
            process.kill()
            await process.wait()
            raise ImproVisorClientError(
                "A conversão musical excedeu o tempo limite."
            ) from error

        if process.returncode != 0:
            raise ImproVisorClientError("A conversão musical falhou.")
        if not output_file.is_file():
            raise ImproVisorClientError("A conversão não gerou o arquivo MusicXML.")

        try:
            ET.parse(output_file)
        except (ET.ParseError, OSError) as error:
            raise ImproVisorClientError(
                "A conversão gerou um arquivo MusicXML inválido."
            ) from error

        return ImproVisorConversionResult(
            output_path=output_file,
            stdout=stdout_bytes.decode("utf-8", errors="replace"),
            duration_seconds=time.monotonic() - started_at,
        )

    @staticmethod
    def _validate_paths(input_file: Path, output_file: Path) -> None:
        if input_file.suffix.lower() != ".ls":
            raise ImproVisorClientError("O arquivo de entrada deve usar a extensão .ls.")
        if not input_file.is_file():
            raise ImproVisorClientError("O arquivo .ls de entrada não existe.")
        if output_file.suffix.lower() != ".xml":
            raise ImproVisorClientError("O arquivo de saída deve usar a extensão .xml.")
        if not output_file.parent.is_dir():
            raise ImproVisorClientError("O diretório de saída não existe.")
