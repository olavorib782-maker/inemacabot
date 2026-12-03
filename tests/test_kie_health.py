"""Testes isolados do monitoramento KIE."""

import pytest

from kie_health import KieHealth


@pytest.fixture
def health(tmp_path):
    return KieHealth(tmp_path / "kie_health.db")


def test_criar_banco(health):
    assert health.db_path.is_file()
    assert health.historico("kling") == []


def test_registrar_sucesso(health):
    assert health.registrar_resultado(
        "task-1", "kling", "success"
    ) is True

    registros = health.historico("kling")
    assert len(registros) == 1
    assert registros[0]["state"] == "success"


def test_registrar_falha(health):
    assert health.registrar_resultado(
        "task-2", "infinitalk", "fail", "500"
    ) is True

    registro = health.historico("infinitalk")[0]
    assert registro["state"] == "fail"
    assert registro["fail_code"] == "500"


def test_impedir_duplicidade(health):
    assert health.registrar_resultado(
        "task-1", "kling", "fail", "500"
    ) is True

    assert health.registrar_resultado(
        "task-1", "kling", "fail", "500"
    ) is False

    assert len(health.historico("kling")) == 1


def test_isolamento_motores(health):
    health.registrar_resultado(
        "task-1", "kling", "success"
    )
    health.registrar_resultado(
        "task-2", "infinitalk", "fail", "500"
    )

    assert len(health.historico("kling")) == 1
    assert len(health.historico("infinitalk")) == 1


def test_persistencia(health):
    health.registrar_resultado(
        "task-1", "kling", "fail", "500"
    )

    novo = KieHealth(health.db_path)
    assert len(novo.historico("kling")) == 1


def test_ordem_historico(health):
    health.registrar_resultado(
        "task-1", "kling", "fail", "500"
    )
    health.registrar_resultado(
        "task-2", "kling", "success"
    )

    registros = health.historico("kling")
    assert registros[0]["task_id"] == "task-2"
    assert registros[1]["task_id"] == "task-1"


@pytest.mark.parametrize("task_id,modelo,estado", [
    ("", "kling", "success"),
    ("task-1", "", "success"),
    ("task-1", "kling", "waiting"),
    ("task-1", "kling", "generating"),
])
def test_rejeitar_dados_invalidos(
    health, task_id, modelo, estado
):
    with pytest.raises(ValueError):
        health.registrar_resultado(
            task_id, modelo, estado
        )

    assert health.historico("kling") == []


@pytest.mark.parametrize("codigo,esperado", [
    ("500", "externa"),
    (500, "externa"),
    (" 500 ", "externa"),
    ("400", "entrada"),
    (422, "entrada"),
    ("401", "autenticacao"),
    (403, "autenticacao"),
    ("429", "limite"),
    ("502", "desconhecida"),
    ("503", "desconhecida"),
    ("504", "desconhecida"),
    ("999", "desconhecida"),
    (None, "desconhecida"),
    ("", "desconhecida"),
    (True, "desconhecida"),
    (500.0, "desconhecida"),
    ({}, "desconhecida"),
    ([], "desconhecida"),
])
def test_classificar_falha(codigo, esperado):
    from kie_health import classificar_falha

    assert classificar_falha(codigo) == esperado


@pytest.mark.parametrize("eventos,esperado", [
    ([], 0),
    ([("success", None)], 0),
    ([("fail", "500")], 1),
    ([("fail", "500")] * 2, 2),
    ([("fail", "500")] * 3, 3),
    ([("fail", "400")], 0),
    ([("fail", None)], 0),
    ([("fail", "500"), ("success", None)], 0),
    ([("success", None), ("fail", "500")], 1),
    ([("fail", "500"), ("fail", "400"),
      ("fail", "500")], 2),
    ([("fail", "500"), ("fail", "401")], 1),
    ([("fail", "500"), ("success", None),
      ("fail", "500")], 1),
])
def test_contagem_falhas(health, eventos, esperado):
    for indice, (estado, codigo) in enumerate(eventos):
        health.registrar_resultado(
            f"task-{indice}", "kling", estado, codigo
        )

    assert health.falhas_consecutivas("kling") == esperado


def test_contagem_sem_duplicidade(health):
    for _ in range(5):
        health.registrar_resultado(
            "task-1", "kling", "fail", "500"
        )

    assert health.falhas_consecutivas("kling") == 1


def test_contagem_independente(health):
    health.registrar_resultado(
        "task-1", "infinitalk", "fail", "500"
    )
    health.registrar_resultado(
        "task-2", "infinitalk", "fail", "500"
    )
    health.registrar_resultado(
        "task-3", "kling", "success"
    )

    assert health.falhas_consecutivas("infinitalk") == 2
    assert health.falhas_consecutivas("kling") == 0


def test_contagem_apos_reinicio(health):
    health.registrar_resultado(
        "task-1", "kling", "fail", "500"
    )
    health.registrar_resultado(
        "task-2", "kling", "fail", "500"
    )

    novo = KieHealth(health.db_path)
    assert novo.falhas_consecutivas("kling") == 2
