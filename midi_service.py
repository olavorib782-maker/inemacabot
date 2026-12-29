"""Geracao local de MIDI para exercicios e improvisacoes."""

from pathlib import Path
from fractions import Fraction
import xml.etree.ElementTree as ET

import mido


class MidiServiceError(ValueError):
    """Erro esperado na geracao de MIDI."""


class MidiService:
    TICKS = 480

    NOTES = {
        "C": 0, "D": 2, "E": 4, "F": 5,
        "G": 7, "A": 9, "B": 11,
    }

    @classmethod
    def _track(cls, part, metadata, channel):
        track = mido.MidiTrack()

        name = metadata.findtext("part-name") or "Guide Tones"
        program = int(
            metadata.findtext("midi-instrument/midi-program", "1")
        )

        track.append(mido.MetaMessage("track_name", name=name))
        track.append(mido.Message(
            "program_change",
            channel=channel,
            program=max(0, min(127, program - 1)),
            time=0,
        ))

        divisions = None
        transpose = 0
        pending = 0
        position = Fraction(0)
        previous_tick = 0
        active_tie = None
        tied_ticks = 0

        for measure in part.findall("measure"):
            attributes = measure.find("attributes")

            if attributes is not None:
                value = attributes.findtext("divisions")

                if value is not None:
                    divisions = int(value)

                trans = attributes.find("transpose")

                if trans is not None:
                    transpose = (
                        int(trans.findtext("chromatic", "0"))
                        + 12 * int(
                            trans.findtext("octave-change", "0")
                        )
                    )

            if not divisions or divisions <= 0:
                raise MidiServiceError("Divisoes MusicXML invalidas.")

            for element in measure:
                if element.tag in ("backup", "forward"):
                    raise MidiServiceError(
                        "Estrutura ritmica nao suportada."
                    )

                if element.tag != "note":
                    continue

                if (
                    element.find("chord") is not None
                    or element.find("grace") is not None
                ):
                    raise MidiServiceError(
                        "Nota fora do formato melodico suportado."
                    )

                duration = int(element.findtext("duration", "0"))

                if duration <= 0:
                    raise MidiServiceError("Duracao invalida.")

                position += Fraction(
                    duration * cls.TICKS, divisions
                )

                tick = round(position)
                ticks = tick - previous_tick
                previous_tick = tick

                if element.find("rest") is not None:
                    if active_tie is not None:
                        raise MidiServiceError(
                            "Pausa durante ligadura ativa."
                        )
                    pending += ticks
                    continue

                pitch = element.find("pitch")

                if pitch is None:
                    raise MidiServiceError("Nota sem altura.")

                step = pitch.findtext("step")
                alter = int(pitch.findtext("alter", "0"))
                octave = int(pitch.findtext("octave"))

                note = (
                    12 * (octave + 1)
                    + cls.NOTES[step]
                    + alter
                    + transpose
                )

                if not 0 <= note <= 127:
                    raise MidiServiceError("Nota MIDI fora do limite.")

                ties = {
                    tie.get("type")
                    for tie in element.findall("tie")
                }

                if ties - {"start", "stop"}:
                    raise MidiServiceError("Ligadura desconhecida.")

                if "stop" in ties:
                    if active_tie != note:
                        raise MidiServiceError(
                            "Ligadura sem nota inicial correspondente."
                        )

                    tied_ticks += ticks

                    if "start" not in ties:
                        track.append(mido.Message(
                            "note_off",
                            channel=channel,
                            note=note,
                            velocity=0,
                            time=tied_ticks,
                        ))
                        active_tie = None
                        tied_ticks = 0

                    continue

                if active_tie is not None:
                    raise MidiServiceError(
                        "Ligadura anterior nao encerrada."
                    )

                track.append(mido.Message(
                    "note_on",
                    channel=channel,
                    note=note,
                    velocity=80,
                    time=pending,
                ))

                pending = 0

                if "start" in ties:
                    active_tie = note
                    tied_ticks = ticks
                else:
                    track.append(mido.Message(
                        "note_off",
                        channel=channel,
                        note=note,
                        velocity=0,
                        time=ticks,
                    ))

        if active_tie is not None:
            raise MidiServiceError("Ligadura nao encerrada.")

        track.append(mido.MetaMessage(
            "end_of_track", time=pending
        ))

        return track

    @classmethod
    def generate(cls, musicxml, output_dir, bpm=120):
        if not 30 <= bpm <= 300:
            raise MidiServiceError("Andamento fora do limite.")

        root = ET.parse(musicxml).getroot()
        parts = root.findall("part")

        if not 1 <= len(parts) <= 2:
            raise MidiServiceError("Quantidade de partes nao suportada.")

        metadata = {
            item.get("id"): item
            for item in root.findall("./part-list/score-part")
        }

        tracks = [
            cls._track(part, metadata[part.get("id")], index)
            for index, part in enumerate(parts)
        ]

        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)

        def save(filename, selected):
            midi = mido.MidiFile(type=1, ticks_per_beat=cls.TICKS)

            conductor = mido.MidiTrack()
            conductor.append(mido.MetaMessage(
                "set_tempo", tempo=mido.bpm2tempo(bpm)
            ))
            conductor.append(mido.MetaMessage(
                "time_signature", numerator=4, denominator=4
            ))

            midi.tracks.append(conductor)

            for track in selected:
                midi.tracks.append(track.copy())

            path = output_dir / filename
            midi.save(path)
            return path

        outputs = {
            f"voz_{i + 1}": save(f"voz_{i + 1}.mid", [track])
            for i, track in enumerate(tracks)
        }

        if len(tracks) == 2:
            outputs["dueto"] = save("dueto.mid", tracks)

        return outputs
