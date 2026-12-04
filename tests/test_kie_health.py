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


@pytest.mark.parametrize("nivel,esperado", [
    (1, 600),
    (2, 1200),
    (3, 1800),
    (4, 1800),
    (10, 1800),
    (100, 1800),
])
def test_intervalo_bloqueio(nivel, esperado):
    assert KieHealth.intervalo_bloqueio(nivel) == esperado


@pytest.mark.parametrize("nivel", [
    0, -1, -10, None, True, False, "1", 1.5
])
def test_intervalo_nivel_invalido(nivel):
    with pytest.raises(ValueError):
        KieHealth.intervalo_bloqueio(nivel)


def test_politica_comercial():
    assert KieHealth.LIMITE_FALHAS == 2
    assert KieHealth.INTERVALOS_MINUTOS == (10, 20, 30)


def test_circuito_sem_historico(health):
    resultado = health.consultar_circuito("kling")

    assert resultado["state"] == "closed"
    assert resultado["level"] == 0
    assert resultado["blocked_until"] is None
    assert resultado["segundos_restantes"] == 0
    assert resultado["reavaliacao_disponivel"] is False


@pytest.mark.parametrize("nivel,prazo", [
    (1, 600),
    (2, 1200),
    (3, 1800),
])
@pytest.mark.parametrize("decorrido", [
    0, 300, 600, 1200, 1800, 3600
])
def test_consulta_circuito_bloqueado(
    health, monkeypatch, nivel, prazo, decorrido
):
    import sqlite3
    import time
    from contextlib import closing

    inicio = 1000000

    with closing(sqlite3.connect(health.db_path)) as conn:
        with conn:
            conn.execute(
                """
                INSERT INTO motor_circuit
                (model, level, blocked_until, state)
                VALUES (?, ?, ?, ?)
                """,
                ("kling", nivel, inicio + prazo, "open"),
            )

    monkeypatch.setattr(
        time, "time", lambda: inicio + decorrido
    )

    resultado = health.consultar_circuito("kling")

    assert resultado["state"] == "open"
    assert resultado["level"] == nivel
    assert resultado["segundos_restantes"] == max(
        0, prazo - decorrido
    )
    assert resultado["reavaliacao_disponivel"] == (
        decorrido >= prazo
    )

    outro = health.consultar_circuito("infinitalk")
    assert outro["state"] == "closed"


@pytest.mark.parametrize("modelo", [
    "", " ", None, 123, True
])
def test_consulta_circuito_modelo_invalido(health, modelo):
    with pytest.raises(ValueError):
        health.consultar_circuito(modelo)


def test_primeira_falha_nao_bloqueia(health):
    health.registrar_resultado(
        "task-1", "kling", "fail", "500"
    )
    assert health.consultar_circuito("kling")["state"] == "closed"


def test_segunda_falha_bloqueia(health, monkeypatch):
    import time

    monkeypatch.setattr(time, "time", lambda: 1000000)

    for i in range(2):
        health.registrar_resultado(
            f"task-{i}", "kling", "fail", "500"
        )

    circuito = health.consultar_circuito("kling")

    assert circuito["state"] == "open"
    assert circuito["level"] == 1
    assert circuito["blocked_until"] == 1000600
    assert circuito["segundos_restantes"] == 600


def test_duplicidade_nao_bloqueia(health):
    for _ in range(5):
        health.registrar_resultado(
            "task-1", "kling", "fail", "500"
        )

    assert health.consultar_circuito("kling")["state"] == "closed"


@pytest.mark.parametrize("codigo", [
    "400", "401", "403", "422", "429", None
])
def test_falhas_nao_externas_nao_bloqueiam(health, codigo):
    for i in range(3):
        health.registrar_resultado(
            f"task-{i}", "kling", "fail", codigo
        )

    assert health.consultar_circuito("kling")["state"] == "closed"


def test_sucesso_interrompe_sequencia(health):
    health.registrar_resultado(
        "task-1", "kling", "fail", "500"
    )
    health.registrar_resultado(
        "task-2", "kling", "success"
    )
    health.registrar_resultado(
        "task-3", "kling", "fail", "500"
    )

    assert health.consultar_circuito("kling")["state"] == "closed"


def test_bloqueio_independente(health):
    for i in range(2):
        health.registrar_resultado(
            f"task-{i}", "infinitalk", "fail", "500"
        )

    assert health.consultar_circuito("infinitalk")["state"] == "open"
    assert health.consultar_circuito("kling")["state"] == "closed"


def test_bloqueio_persistente(health):
    for i in range(2):
        health.registrar_resultado(
            f"task-{i}", "kling", "fail", "500"
        )

    novo = KieHealth(health.db_path)

    assert novo.consultar_circuito("kling")["state"] == "open"


def test_resultados_tardios_preservam_bloqueio(
    health, monkeypatch
):
    import time

    monkeypatch.setattr(time, "time", lambda: 1000000)

    for i in range(2):
        health.registrar_resultado(
            f"task-{i}", "kling", "fail", "500"
        )

    antes = health.consultar_circuito("kling")

    monkeypatch.setattr(time, "time", lambda: 1000300)

    health.registrar_resultado(
        "task-3", "kling", "fail", "500"
    )
    health.registrar_resultado(
        "task-4", "kling", "success"
    )

    depois = health.consultar_circuito("kling")

    assert depois["state"] == "open"
    assert depois["level"] == 1
    assert depois["blocked_until"] == antes["blocked_until"]
    assert depois["segundos_restantes"] == 300


@pytest.fixture
def circuito_bloqueado(health, monkeypatch):
    import time

    monkeypatch.setattr(time, "time", lambda: 1000000)

    for i in range(2):
        health.registrar_resultado(
            f"task-{i}", "kling", "fail", "500"
        )

    return health


@pytest.mark.parametrize("decorrido,permitido", [
    (0, False),
    (300, False),
    (599, False),
    (600, True),
    (601, True),
    (1800, True),
])
def test_autorizacao_respeita_prazo(
    circuito_bloqueado, monkeypatch, decorrido, permitido
):
    import time

    health = circuito_bloqueado

    monkeypatch.setattr(
        time, "time", lambda: 1000000 + decorrido
    )

    assert health.autorizar_reavaliacao(
        "kling", "job-1"
    ) is permitido

    estado = health.consultar_circuito("kling")

    assert estado["state"] == (
        "half_open" if permitido else "open"
    )


def test_autorizacao_circuito_fechado(health):
    assert health.autorizar_reavaliacao(
        "kling", "job-1"
    ) is False


def test_autorizacao_exclusiva(
    circuito_bloqueado, monkeypatch
):
    import time

    health = circuito_bloqueado
    monkeypatch.setattr(time, "time", lambda: 1000600)

    assert health.autorizar_reavaliacao(
        "kling", "job-1"
    ) is True

    assert health.autorizar_reavaliacao(
        "kling", "job-2"
    ) is False

    estado = health.consultar_circuito("kling")

    assert estado["probe_job_id"] == "job-1"
    assert estado["probe_task_id"] is None


def test_autorizacoes_simultaneas(
    circuito_bloqueado, monkeypatch
):
    import time
    from threading import Barrier
    from concurrent.futures import ThreadPoolExecutor

    health = circuito_bloqueado
    monkeypatch.setattr(time, "time", lambda: 1000600)

    barreira = Barrier(2)

    def solicitar(job_id):
        barreira.wait(timeout=5)
        return health.autorizar_reavaliacao(
            "kling", job_id
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        resultados = list(executor.map(
            solicitar, ["job-1", "job-2"]
        ))

    assert resultados.count(True) == 1
    assert resultados.count(False) == 1


def test_autorizacao_persistente(
    circuito_bloqueado, monkeypatch
):
    import time

    health = circuito_bloqueado
    monkeypatch.setattr(time, "time", lambda: 1000600)

    assert health.autorizar_reavaliacao(
        "kling", "job-1"
    ) is True

    novo = KieHealth(health.db_path)
    estado = novo.consultar_circuito("kling")

    assert estado["state"] == "half_open"
    assert estado["probe_job_id"] == "job-1"

    assert novo.autorizar_reavaliacao(
        "kling", "job-2"
    ) is False


@pytest.mark.parametrize("modelo,job_id", [
    ("", "job-1"),
    ("kling", ""),
    (None, "job-1"),
    ("kling", None),
    ("kling", " "),
])
def test_autorizacao_dados_invalidos(
    health, modelo, job_id
):
    with pytest.raises(ValueError):
        health.autorizar_reavaliacao(modelo, job_id)


@pytest.fixture
def circuito_autorizado(circuito_bloqueado, monkeypatch):
    import time

    health = circuito_bloqueado
    monkeypatch.setattr(time, "time", lambda: 1000600)

    assert health.autorizar_reavaliacao(
        "kling", "job-1"
    ) is True

    return health


def test_vinculacao_autorizada(circuito_autorizado):
    health = circuito_autorizado

    assert health.vincular_task_reavaliacao(
        "kling", "job-1", "probe-1"
    ) is True

    estado = health.consultar_circuito("kling")

    assert estado["state"] == "half_open"
    assert estado["probe_job_id"] == "job-1"
    assert estado["probe_task_id"] == "probe-1"


def test_vinculacao_job_incorreto(circuito_autorizado):
    health = circuito_autorizado

    assert health.vincular_task_reavaliacao(
        "kling", "job-2", "probe-1"
    ) is False

    assert health.consultar_circuito(
        "kling"
    )["probe_task_id"] is None


def test_vinculacao_motor_incorreto(circuito_autorizado):
    assert circuito_autorizado.vincular_task_reavaliacao(
        "infinitalk", "job-1", "probe-1"
    ) is False


def test_vinculacao_sem_autorizacao(circuito_bloqueado):
    assert circuito_bloqueado.vincular_task_reavaliacao(
        "kling", "job-1", "probe-1"
    ) is False


def test_vinculacao_nao_permite_substituicao(
    circuito_autorizado
):
    health = circuito_autorizado

    assert health.vincular_task_reavaliacao(
        "kling", "job-1", "probe-1"
    ) is True

    assert health.vincular_task_reavaliacao(
        "kling", "job-1", "probe-2"
    ) is False

    assert health.consultar_circuito(
        "kling"
    )["probe_task_id"] == "probe-1"


def test_vinculacao_rejeita_task_antiga(circuito_autorizado):
    assert circuito_autorizado.vincular_task_reavaliacao(
        "kling", "job-1", "task-0"
    ) is False


def test_vinculacao_persistente(circuito_autorizado):
    health = circuito_autorizado

    assert health.vincular_task_reavaliacao(
        "kling", "job-1", "probe-1"
    ) is True

    novo = KieHealth(health.db_path)

    assert novo.consultar_circuito(
        "kling"
    )["probe_task_id"] == "probe-1"


@pytest.mark.parametrize("modelo,job_id,task_id", [
    ("", "job-1", "probe-1"),
    ("kling", "", "probe-1"),
    ("kling", "job-1", ""),
    (None, "job-1", "probe-1"),
    ("kling", None, "probe-1"),
    ("kling", "job-1", None),
])
def test_vinculacao_dados_invalidos(
    health, modelo, job_id, task_id
):
    with pytest.raises(ValueError):
        health.vincular_task_reavaliacao(
            modelo, job_id, task_id
        )


@pytest.fixture
def circuito_em_reavaliacao(circuito_autorizado):
    health = circuito_autorizado

    assert health.vincular_task_reavaliacao(
        "kling", "job-1", "probe-1"
    ) is True

    return health


def test_reavaliacao_sucesso(circuito_em_reavaliacao):
    health = circuito_em_reavaliacao

    assert health.registrar_resultado(
        "probe-1", "kling", "success"
    ) is True

    estado = health.consultar_circuito("kling")

    assert estado["state"] == "closed"
    assert estado["level"] == 0
    assert estado["blocked_until"] is None
    assert estado["probe_job_id"] is None
    assert estado["probe_task_id"] is None


def test_progressao_adaptativa(
    circuito_em_reavaliacao, monkeypatch
):
    import time

    health = circuito_em_reavaliacao
    agora = 1000600

    for tentativa, nivel in [(1, 2), (2, 3), (3, 3)]:
        monkeypatch.setattr(
            time, "time", lambda: agora
        )

        assert health.registrar_resultado(
            f"probe-{tentativa}",
            "kling", "fail", "500"
        ) is True

        estado = health.consultar_circuito("kling")

        assert estado["state"] == "open"
        assert estado["level"] == nivel
        assert estado["segundos_restantes"] == nivel * 600
        assert estado["probe_job_id"] is None
        assert estado["probe_task_id"] is None

        agora += nivel * 600

        monkeypatch.setattr(
            time, "time", lambda: agora
        )

        assert health.autorizar_reavaliacao(
            "kling", f"job-{tentativa + 1}"
        ) is True

        assert health.vincular_task_reavaliacao(
            "kling",
            f"job-{tentativa + 1}",
            f"probe-{tentativa + 1}"
        ) is True

    health.registrar_resultado(
        "probe-4", "kling", "success"
    )

    estado = health.consultar_circuito("kling")
    assert estado["state"] == "closed"
    assert estado["level"] == 0


@pytest.mark.parametrize("codigo", [
    "400", "401", "403", "422", "429", None
])
def test_reavaliacao_falha_nao_externa(
    circuito_em_reavaliacao, codigo
):
    health = circuito_em_reavaliacao

    health.registrar_resultado(
        "probe-1", "kling", "fail", codigo
    )

    estado = health.consultar_circuito("kling")

    assert estado["state"] == "open"
    assert estado["level"] == 1
    assert estado["segundos_restantes"] == 600


@pytest.mark.parametrize("resultado", [
    "success", "fail"
])
def test_resultado_nao_autorizado(
    circuito_em_reavaliacao, resultado
):
    health = circuito_em_reavaliacao

    health.registrar_resultado(
        "task-antiga", "kling", resultado, "500"
    )

    estado = health.consultar_circuito("kling")

    assert estado["state"] == "half_open"
    assert estado["level"] == 1
    assert estado["probe_task_id"] == "probe-1"


def test_reavaliacao_resultado_duplicado(
    circuito_em_reavaliacao, monkeypatch
):
    import time

    health = circuito_em_reavaliacao

    assert health.registrar_resultado(
        "probe-1", "kling", "fail", "500"
    ) is True

    antes = health.consultar_circuito("kling")

    monkeypatch.setattr(
        time, "time", lambda: 1000900
    )

    assert health.registrar_resultado(
        "probe-1", "kling", "fail", "500"
    ) is False

    depois = health.consultar_circuito("kling")

    assert depois["level"] == 2
    assert depois["blocked_until"] == antes["blocked_until"]


def test_novo_bloqueio_apos_recuperacao(
    circuito_em_reavaliacao
):
    health = circuito_em_reavaliacao

    health.registrar_resultado(
        "probe-1", "kling", "success"
    )

    for i in range(2):
        health.registrar_resultado(
            f"nova-task-{i}", "kling", "fail", "500"
        )

    estado = health.consultar_circuito("kling")

    assert estado["state"] == "open"
    assert estado["level"] == 1
    assert estado["segundos_restantes"] == 600


def test_vinculacoes_simultaneas(circuito_autorizado):
    from threading import Barrier
    from concurrent.futures import ThreadPoolExecutor

    health = circuito_autorizado
    barreira = Barrier(2)

    def vincular(task_id):
        barreira.wait(timeout=5)
        return health.vincular_task_reavaliacao(
            "kling", "job-1", task_id
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        resultados = list(executor.map(
            vincular, ["probe-1", "probe-2"]
        ))

    assert resultados.count(True) == 1
    assert resultados.count(False) == 1

    estado = health.consultar_circuito("kling")
    assert estado["probe_task_id"] in ("probe-1", "probe-2")


def test_task_id_exclusivo_entre_motores(
    circuito_em_reavaliacao, monkeypatch
):
    import time

    health = circuito_em_reavaliacao

    for i in range(2):
        health.registrar_resultado(
            f"inf-task-{i}", "infinitalk", "fail", "500"
        )

    monkeypatch.setattr(time, "time", lambda: 1001200)

    assert health.autorizar_reavaliacao(
        "infinitalk", "job-inf"
    ) is True

    assert health.vincular_task_reavaliacao(
        "infinitalk", "job-inf", "probe-1"
    ) is False

    assert health.consultar_circuito(
        "infinitalk"
    )["probe_task_id"] is None


def test_transacao_atomica(health, monkeypatch):
    health.registrar_resultado(
        "task-1", "kling", "fail", "500"
    )

    def falha_interna(*args):
        raise RuntimeError("Falha simulada")

    with monkeypatch.context() as m:
        m.setattr(
            health, "_atualizar_circuito", falha_interna
        )

        with pytest.raises(RuntimeError):
            health.registrar_resultado(
                "task-2", "kling", "fail", "500"
            )

    assert len(health.historico("kling")) == 1
    assert health.consultar_circuito("kling")["state"] == "closed"

    assert health.registrar_resultado(
        "task-2", "kling", "fail", "500"
    ) is True

    assert health.consultar_circuito("kling")["state"] == "open"


@pytest.mark.parametrize("resultado", ["success", "fail"])
def test_resultado_motor_incorreto(
    circuito_em_reavaliacao, resultado
):
    health = circuito_em_reavaliacao

    antes = health.consultar_circuito("kling")

    with pytest.raises(
        ValueError, match="Task ID vinculado a outro motor"
    ):
        health.registrar_resultado(
            "probe-1", "infinitalk", resultado, "500"
        )

    assert health.historico("infinitalk") == []
    assert health.consultar_circuito("kling") == antes

    assert health.registrar_resultado(
        "probe-1", "kling", "success"
    ) is True

    assert health.consultar_circuito(
        "kling"
    )["state"] == "closed"


def test_motor_incorreto_preserva_historico(
    circuito_em_reavaliacao
):
    health = circuito_em_reavaliacao

    health.registrar_resultado(
        "inf-task-1", "infinitalk", "fail", "500"
    )

    antes = health.historico("infinitalk")

    with pytest.raises(ValueError):
        health.registrar_resultado(
            "probe-1", "infinitalk", "fail", "500"
        )

    assert health.historico("infinitalk") == antes

    assert health.consultar_circuito(
        "infinitalk"
    )["state"] == "closed"

    assert health.consultar_circuito(
        "kling"
    )["state"] == "half_open"


def test_vinculacao_idempotente(circuito_em_reavaliacao):
    health = circuito_em_reavaliacao
    antes = health.consultar_circuito("kling")

    for _ in range(3):
        assert health.vincular_task_reavaliacao(
            "kling", "job-1", "probe-1"
        ) is True

    assert health.consultar_circuito("kling") == antes


def test_vinculacao_recuperada_apos_reinicio(
    circuito_em_reavaliacao
):
    health = KieHealth(circuito_em_reavaliacao.db_path)

    assert health.vincular_task_reavaliacao(
        "kling", "job-1", "probe-1"
    ) is True


def test_vinculacao_repetida_job_incorreto(
    circuito_em_reavaliacao
):
    assert circuito_em_reavaliacao.vincular_task_reavaliacao(
        "kling", "job-errado", "probe-1"
    ) is False


def test_vinculacao_apos_conclusao(
    circuito_em_reavaliacao
):
    health = circuito_em_reavaliacao

    health.registrar_resultado(
        "probe-1", "kling", "success"
    )

    assert health.vincular_task_reavaliacao(
        "kling", "job-1", "probe-1"
    ) is False


def test_vinculacao_idempotente_simultanea(
    circuito_em_reavaliacao
):
    from threading import Barrier
    from concurrent.futures import ThreadPoolExecutor

    health = circuito_em_reavaliacao
    barreira = Barrier(2)

    def confirmar(_):
        barreira.wait(timeout=5)
        return health.vincular_task_reavaliacao(
            "kling", "job-1", "probe-1"
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        resultados = list(executor.map(confirmar, range(2)))

    assert resultados == [True, True]
    assert health.consultar_circuito(
        "kling"
    )["probe_task_id"] == "probe-1"


def _criar_banco_antigo_migracao(db_path):
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(db_path)) as conn:
        with conn:
            conn.execute("""
                CREATE TABLE motor_circuit (
                    model TEXT PRIMARY KEY,
                    level INTEGER NOT NULL DEFAULT 0,
                    blocked_until REAL,
                    state TEXT NOT NULL DEFAULT 'closed'
                )
            """)

            conn.execute("""
                INSERT INTO motor_circuit
                (model, level, blocked_until, state)
                VALUES ('kling', 2, 1001200, 'open')
            """)


def test_migracao_preserva_registros(tmp_path):
    db = tmp_path / "antigo.db"
    _criar_banco_antigo_migracao(db)

    health = KieHealth(db)
    estado = health.consultar_circuito("kling")

    assert estado["state"] == "open"
    assert estado["level"] == 2
    assert estado["blocked_until"] == 1001200
    assert estado["probe_job_id"] is None
    assert estado["probe_task_id"] is None


@pytest.mark.parametrize("banco_antigo", [False, True])
def test_inicializacao_simultanea(tmp_path, banco_antigo):
    from threading import Barrier
    from concurrent.futures import ThreadPoolExecutor

    db = tmp_path / "simultaneo.db"

    if banco_antigo:
        _criar_banco_antigo_migracao(db)

    barreira = Barrier(4)

    def inicializar(_):
        barreira.wait(timeout=5)
        health = KieHealth(db)
        return health.consultar_circuito("kling")

    with ThreadPoolExecutor(max_workers=4) as executor:
        resultados = list(executor.map(
            inicializar, range(4)
        ))

    for estado in resultados:
        if banco_antigo:
            assert estado["state"] == "open"
            assert estado["level"] == 2
            assert estado["probe_job_id"] is None
            assert estado["probe_task_id"] is None
        else:
            assert estado["state"] == "closed"
            assert estado["level"] == 0

    health = KieHealth(db)

    assert health.registrar_resultado(
        "teste-migracao", "infinitalk", "success"
    ) is True

    assert len(health.historico("infinitalk")) == 1
