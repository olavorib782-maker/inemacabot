
import pytest

from job_service import (
    parse_video_motor,
    NarrationReferenceError,
)


@pytest.mark.parametrize("entrada, esperado", [
    ("kling", "kling_avatar"),
    ("kling_avatar", "kling_avatar"),
    ("infinitetalk", "infinite_talk"),
    ("infinite_talk", "infinite_talk"),
    (" INFINITETALK ", "infinite_talk"),
])
def test_motor_valido(entrada, esperado):
    motor, legenda = parse_video_motor(
        f"Motor: {entrada}\nDirecao: Sorriso natural."
    )
    assert motor == esperado
    assert legenda == "Direcao: Sorriso natural."


def test_motor_ausente():
    legenda = "Direcao: Sorriso natural."
    assert parse_video_motor(legenda) == (None, legenda)


@pytest.mark.parametrize("legenda", [
    "Motor: desconhecido",
    "Motor:",
    "Motor: kling\nMotor: infinitetalk",
])
def test_motor_invalido(legenda):
    with pytest.raises(NarrationReferenceError):
        parse_video_motor(legenda)
