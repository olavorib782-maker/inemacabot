
import pytest

from kie_health import KieHealth
from paid_task_guard import PaidTaskGuard, PaidTaskError

MODELO = "kling/ai-avatar-standard"
OUTRO = "infinitalk/from-audio"


@pytest.fixture
def sistema(tmp_path):
    banco = tmp_path / "paid_tasks.db"
    return PaidTaskGuard(banco), KieHealth(banco)


@pytest.fixture
def bloqueado(sistema, monkeypatch):
    monkeypatch.setattr("time.time", lambda: 1000000)
    guard, health = sistema

    for i in range(2):
        health.registrar_resultado(
            f"falha-{i}", MODELO, "fail", "500"
        )

    return guard, health


def test_reserva_motor_liberado(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)

    registro = guard.consultar("job-1")
    assert registro["state"] == "reserved"
    assert registro["model"] == MODELO
    assert registro["task_id"] is None


def test_reserva_duplicada(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)

    with pytest.raises(PaidTaskError):
        guard.reservar_com_circuito("job-1", MODELO)


def test_motor_bloqueado(bloqueado):
    guard, health = bloqueado

    with pytest.raises(PaidTaskError):
        guard.reservar_com_circuito("job-1", MODELO)

    assert guard.consultar("job-1") is None


def test_prazo_expirado_sem_autorizacao(
    bloqueado, monkeypatch
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    with pytest.raises(PaidTaskError):
        guard.reservar_com_circuito("job-1", MODELO)

    assert guard.consultar("job-1") is None


def test_isolamento_entre_motores(bloqueado):
    guard, health = bloqueado
    guard.reservar_com_circuito("job-1", OUTRO)

    assert guard.consultar("job-1")["model"] == OUTRO


def test_reavaliacao_autorizada(bloqueado, monkeypatch):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")

    guard.reservar_com_circuito("job-1", MODELO)

    assert guard.consultar("job-1")["state"] == "reserved"


def test_reavaliacao_job_incorreto(
    bloqueado, monkeypatch
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")

    with pytest.raises(PaidTaskError):
        guard.reservar_com_circuito("job-2", MODELO)

    assert guard.consultar("job-2") is None


def test_reavaliacao_sem_duplicidade(
    bloqueado, monkeypatch
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")

    guard.reservar_com_circuito("job-1", MODELO)

    with pytest.raises(PaidTaskError):
        guard.reservar_com_circuito("job-1", MODELO)


def test_preserva_reserva_elevenlabs(bloqueado):
    guard, health = bloqueado

    guard.reservar(
        "job-voz", "elevenlabs/text-to-dialogue-v3"
    )

    assert guard.consultar("job-voz")["state"] == "reserved"


def test_reservas_simultaneas(sistema):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    guard, health = sistema
    barreira = Barrier(2)

    def reservar():
        barreira.wait(timeout=10)
        try:
            guard.reservar_com_circuito("job-1", MODELO)
            return True
        except PaidTaskError:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        resultados = list(
            executor.map(lambda _: reservar(), range(2))
        )

    assert resultados.count(True) == 1
    assert resultados.count(False) == 1
    assert guard.consultar("job-1")["state"] == "reserved"


def test_reavaliacao_simultanea(bloqueado, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")
    barreira = Barrier(2)

    def reservar():
        barreira.wait(timeout=10)
        try:
            guard.reservar_com_circuito("job-1", MODELO)
            return True
        except PaidTaskError:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        resultados = list(
            executor.map(lambda _: reservar(), range(2))
        )

    assert resultados.count(True) == 1
    assert resultados.count(False) == 1


def test_banco_indisponivel(sistema, monkeypatch):
    import sqlite3

    guard, health = sistema

    def falhar(*args, **kwargs):
        raise sqlite3.OperationalError("Banco indisponivel")

    with monkeypatch.context() as m:
        m.setattr(sqlite3, "connect", falhar)

        with pytest.raises(
            PaidTaskError, match="indisponivel"
        ):
            guard.reservar_com_circuito("job-1", MODELO)

    assert guard.consultar("job-1") is None


def test_reserva_atomica(sistema):
    import sqlite3

    guard, health = sistema

    with sqlite3.connect(guard.db_path) as conn:
        conn.execute("""
            CREATE TRIGGER simular_falha_reserva
            AFTER INSERT ON paid_tasks
            BEGIN
                SELECT RAISE(ABORT, 'Falha simulada');
            END
        """)

    with pytest.raises(PaidTaskError):
        guard.reservar_com_circuito("job-1", MODELO)

    assert guard.consultar("job-1") is None


def test_reavaliacao_com_task_vinculada(
    bloqueado, monkeypatch
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")
    assert health.vincular_task_reavaliacao(
        MODELO, "job-1", "task-1"
    )

    with pytest.raises(PaidTaskError):
        guard.reservar_com_circuito("job-1", MODELO)

    assert guard.consultar("job-1") is None


def test_registro_integrado_normal(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)

    guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    registro = guard.consultar("job-1")
    assert registro["state"] == "submitted"
    assert registro["task_id"] == "task-1"


def test_registro_integrado_idempotente(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)

    for _ in range(2):
        guard.registrar_task_id_com_circuito(
            "job-1", MODELO, "task-1"
        )

    assert guard.consultar("job-1")["task_id"] == "task-1"


def test_registro_sem_reserva(sistema):
    guard, health = sistema

    with pytest.raises(PaidTaskError):
        guard.registrar_task_id_com_circuito(
            "job-1", MODELO, "task-1"
        )

    assert guard.consultar("job-1") is None


def test_registro_modelo_incorreto(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)

    with pytest.raises(PaidTaskError):
        guard.registrar_task_id_com_circuito(
            "job-1", OUTRO, "task-1"
        )

    assert guard.consultar("job-1")["state"] == "reserved"


def test_registro_impede_substituicao(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)

    guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    with pytest.raises(PaidTaskError):
        guard.registrar_task_id_com_circuito(
            "job-1", MODELO, "task-2"
        )

    assert guard.consultar("job-1")["task_id"] == "task-1"


def test_registro_task_duplicada(sistema):
    guard, health = sistema

    guard.reservar_com_circuito("job-1", MODELO)
    guard.reservar_com_circuito("job-2", OUTRO)

    guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    with pytest.raises(PaidTaskError):
        guard.registrar_task_id_com_circuito(
            "job-2", OUTRO, "task-1"
        )

    assert guard.consultar("job-2")["state"] == "reserved"


@pytest.fixture
def reserva_reavaliacao(bloqueado, monkeypatch):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")
    guard.reservar_com_circuito("job-1", MODELO)

    return guard, health


def test_registro_vincula_reavaliacao(reserva_reavaliacao):
    guard, health = reserva_reavaliacao

    guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    assert guard.consultar("job-1")["task_id"] == "task-1"

    circuito = health.consultar_circuito(MODELO)
    assert circuito["state"] == "half_open"
    assert circuito["probe_job_id"] == "job-1"
    assert circuito["probe_task_id"] == "task-1"


def test_registro_integrado_rollback(reserva_reavaliacao):
    import sqlite3

    guard, health = reserva_reavaliacao

    with sqlite3.connect(guard.db_path) as conn:
        conn.execute("""
            CREATE TRIGGER falha_registro_integrado
            BEFORE UPDATE ON paid_tasks
            BEGIN
                SELECT RAISE(ABORT, 'Falha simulada');
            END
        """)

    with pytest.raises(PaidTaskError):
        guard.registrar_task_id_com_circuito(
            "job-1", MODELO, "task-1"
        )

    registro = guard.consultar("job-1")
    assert registro["state"] == "reserved"
    assert registro["task_id"] is None

    circuito = health.consultar_circuito(MODELO)
    assert circuito["state"] == "half_open"
    assert circuito["probe_task_id"] is None


def test_registro_simultaneo_idempotente(reserva_reavaliacao):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    guard, health = reserva_reavaliacao
    barreira = Barrier(2)

    def registrar():
        barreira.wait(timeout=10)
        guard.registrar_task_id_com_circuito(
            "job-1", MODELO, "task-1"
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(lambda _: registrar(), range(2)))

    assert guard.consultar("job-1")["task_id"] == "task-1"
    assert health.consultar_circuito(
        MODELO
    )["probe_task_id"] == "task-1"


def test_registro_simultaneo_task_duplicada(sistema):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    guard, health = sistema
    barreira = Barrier(2)

    guard.reservar_com_circuito("job-1", MODELO)
    guard.reservar_com_circuito("job-2", MODELO)

    def registrar(job_id):
        barreira.wait(timeout=10)
        try:
            guard.registrar_task_id_com_circuito(
                job_id, MODELO, "task-1"
            )
            return True
        except PaidTaskError:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        resultados = list(executor.map(
            registrar, ["job-1", "job-2"]
        ))

    assert resultados.count(True) == 1
    assert resultados.count(False) == 1

    estados = [
        guard.consultar(job)["state"]
        for job in ("job-1", "job-2")
    ]

    assert sorted(estados) == ["reserved", "submitted"]


def test_registro_persistente(reserva_reavaliacao):
    guard, health = reserva_reavaliacao

    guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    novo_guard = PaidTaskGuard(guard.db_path)
    novo_health = KieHealth(guard.db_path)

    novo_guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    assert novo_guard.consultar(
        "job-1"
    )["task_id"] == "task-1"

    assert novo_health.consultar_circuito(
        MODELO
    )["probe_task_id"] == "task-1"


def test_registro_apos_bloqueio(sistema):
    guard, health = sistema

    guard.reservar_com_circuito("job-1", MODELO)

    for i in range(2):
        health.registrar_resultado(
            f"falha-{i}", MODELO, "fail", "500"
        )

    guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    assert guard.consultar("job-1")["state"] == "submitted"
    assert health.consultar_circuito(MODELO)["state"] == "open"


def test_registro_rejeita_task_terminal(sistema):
    guard, health = sistema

    health.registrar_resultado(
        "task-antiga", MODELO, "success"
    )

    guard.reservar_com_circuito("job-1", MODELO)

    with pytest.raises(PaidTaskError):
        guard.registrar_task_id_com_circuito(
            "job-1", MODELO, "task-antiga"
        )

    assert guard.consultar("job-1")["state"] == "reserved"


@pytest.mark.parametrize("submetido", [False, True])
def test_autorizacao_rejeita_job_antigo(
    bloqueado, monkeypatch, submetido
):
    guard, health = bloqueado

    guard.reservar("job-antigo", MODELO)

    if submetido:
        guard.registrar_task_id(
            "job-antigo", "task-antiga"
        )

    monkeypatch.setattr("time.time", lambda: 1000601)

    assert not health.autorizar_reavaliacao(
        MODELO, "job-antigo"
    )

    assert health.consultar_circuito(
        MODELO
    )["state"] == "open"


def test_autorizacao_rejeita_job_outro_motor(
    bloqueado, monkeypatch
):
    guard, health = bloqueado

    guard.reservar("job-antigo", OUTRO)

    monkeypatch.setattr("time.time", lambda: 1000601)

    assert not health.autorizar_reavaliacao(
        MODELO, "job-antigo"
    )


def test_autorizacao_exclusiva_entre_motores(
    bloqueado, monkeypatch
):
    guard, health = bloqueado

    for i in range(2):
        health.registrar_resultado(
            f"outro-{i}", OUTRO, "fail", "500"
        )

    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(
        MODELO, "job-1"
    )

    assert not health.autorizar_reavaliacao(
        OUTRO, "job-1"
    )

    assert health.consultar_circuito(
        OUTRO
    )["state"] == "open"

    assert health.autorizar_reavaliacao(
        OUTRO, "job-2"
    )


def test_autorizacao_simultanea_entre_motores(
    bloqueado, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    guard, health = bloqueado

    for i in range(2):
        health.registrar_resultado(
            f"outro-{i}", OUTRO, "fail", "500"
        )

    monkeypatch.setattr("time.time", lambda: 1000601)
    barreira = Barrier(2)

    def autorizar(modelo):
        barreira.wait(timeout=10)
        return health.autorizar_reavaliacao(
            modelo, "job-1"
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        resultados = list(executor.map(
            autorizar, [MODELO, OUTRO]
        ))

    assert resultados.count(True) == 1
    assert resultados.count(False) == 1

    estados = [
        health.consultar_circuito(motor)["state"]
        for motor in (MODELO, OUTRO)
    ]

    assert sorted(estados) == ["half_open", "open"]


@pytest.mark.parametrize("modelo", [
    MODELO, "elevenlabs/text-to-dialogue-v3"
])
def test_reserva_convencional_job_autorizado(
    bloqueado, monkeypatch, modelo
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(
        MODELO, "job-1"
    )

    with pytest.raises(PaidTaskError):
        guard.reservar("job-1", modelo)

    assert guard.consultar("job-1") is None


def test_reserva_integrada_outro_motor(
    bloqueado, monkeypatch
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(
        MODELO, "job-1"
    )

    with pytest.raises(PaidTaskError):
        guard.reservar_com_circuito("job-1", OUTRO)

    assert guard.consultar("job-1") is None

    guard.reservar_com_circuito("job-1", MODELO)

    assert guard.consultar("job-1")["model"] == MODELO


def test_reserva_elevenlabs_job_independente(
    bloqueado, monkeypatch
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(
        MODELO, "job-1"
    )

    voz = "elevenlabs/text-to-dialogue-v3"
    guard.reservar("job-voz", voz)

    assert guard.consultar("job-voz")["model"] == voz
    assert guard.consultar("job-1") is None


def test_disputa_autorizacao_reserva(
    bloqueado, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    barreira = Barrier(2)

    def autorizar():
        barreira.wait(timeout=10)
        return health.autorizar_reavaliacao(
            MODELO, "job-1"
        )

    def reservar():
        barreira.wait(timeout=10)
        try:
            guard.reservar("job-1", OUTRO)
            return True
        except PaidTaskError:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        a = executor.submit(autorizar)
        b = executor.submit(reservar)
        autorizado = a.result(timeout=15)
        reservado = b.result(timeout=15)

    assert autorizado != reservado

    circuito = health.consultar_circuito(MODELO)

    if autorizado:
        assert circuito["state"] == "half_open"
        assert guard.consultar("job-1") is None
    else:
        assert circuito["state"] == "open"
        assert guard.consultar("job-1")["model"] == OUTRO


def test_cancelamento_sem_reserva(
    bloqueado, monkeypatch
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    anterior = health.consultar_circuito(MODELO)

    assert health.autorizar_reavaliacao(
        MODELO, "job-1"
    )

    assert health.cancelar_reavaliacao_nao_iniciada(
        MODELO, "job-1"
    )

    atual = health.consultar_circuito(MODELO)

    assert atual["state"] == "open"
    assert atual["level"] == anterior["level"]
    assert atual["blocked_until"] == anterior["blocked_until"]
    assert atual["probe_job_id"] is None
    assert atual["probe_task_id"] is None
    assert atual["reavaliacao_disponivel"]
    assert guard.consultar("job-1") is None


@pytest.mark.parametrize("submetido", [False, True])
def test_cancelamento_com_reserva(
    bloqueado, monkeypatch, submetido
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(
        MODELO, "job-1"
    )

    guard.reservar_com_circuito("job-1", MODELO)

    if submetido:
        guard.registrar_task_id_com_circuito(
            "job-1", MODELO, "task-1"
        )

    assert not health.cancelar_reavaliacao_nao_iniciada(
        MODELO, "job-1"
    )

    assert health.consultar_circuito(
        MODELO
    )["state"] == "half_open"

    assert guard.consultar("job-1") is not None


@pytest.mark.parametrize("motor, job", [
    (MODELO, "job-incorreto"),
    (OUTRO, "job-1"),
])
def test_cancelamento_identificacao_incorreta(
    bloqueado, monkeypatch, motor, job
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(
        MODELO, "job-1"
    )

    assert not health.cancelar_reavaliacao_nao_iniciada(
        motor, job
    )

    assert health.consultar_circuito(
        MODELO
    )["state"] == "half_open"


def test_cancelamento_task_vinculada(
    bloqueado, monkeypatch
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(
        MODELO, "job-1"
    )

    assert health.vincular_task_reavaliacao(
        MODELO, "job-1", "task-1"
    )

    assert not health.cancelar_reavaliacao_nao_iniciada(
        MODELO, "job-1"
    )


def test_cancelamento_sem_tabela_financeira(
    tmp_path, monkeypatch
):
    health = KieHealth(tmp_path / "isolado.db")
    monkeypatch.setattr("time.time", lambda: 1000000)

    for i in range(2):
        health.registrar_resultado(
            f"falha-{i}", MODELO, "fail", "500"
        )

    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(
        MODELO, "job-1"
    )

    assert not health.cancelar_reavaliacao_nao_iniciada(
        MODELO, "job-1"
    )


def test_disputa_cancelamento_reserva(
    bloqueado, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(
        MODELO, "job-1"
    )

    barreira = Barrier(2)

    def cancelar():
        barreira.wait(timeout=10)
        return health.cancelar_reavaliacao_nao_iniciada(
            MODELO, "job-1"
        )

    def reservar():
        barreira.wait(timeout=10)
        try:
            guard.reservar_com_circuito("job-1", MODELO)
            return True
        except PaidTaskError:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        a = executor.submit(cancelar)
        b = executor.submit(reservar)
        cancelado = a.result(timeout=15)
        reservado = b.result(timeout=15)

    assert cancelado != reservado

    circuito = health.consultar_circuito(MODELO)

    if cancelado:
        assert circuito["state"] == "open"
        assert guard.consultar("job-1") is None
    else:
        assert circuito["state"] == "half_open"
        assert guard.consultar("job-1") is not None


def test_cancelamento_repetido(bloqueado, monkeypatch):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")
    assert health.cancelar_reavaliacao_nao_iniciada(
        MODELO, "job-1"
    )
    assert not health.cancelar_reavaliacao_nao_iniciada(
        MODELO, "job-1"
    )


def test_cancelamento_persistente(bloqueado, monkeypatch):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")
    assert health.cancelar_reavaliacao_nao_iniciada(
        MODELO, "job-1"
    )

    recuperado = KieHealth(health.db_path)
    circuito = recuperado.consultar_circuito(MODELO)

    assert circuito["state"] == "open"
    assert circuito["probe_job_id"] is None
    assert circuito["probe_task_id"] is None
    assert circuito["reavaliacao_disponivel"]


def test_nova_autorizacao_apos_cancelamento(
    bloqueado, monkeypatch
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")
    assert health.cancelar_reavaliacao_nao_iniciada(
        MODELO, "job-1"
    )
    assert health.autorizar_reavaliacao(MODELO, "job-2")
    assert not health.cancelar_reavaliacao_nao_iniciada(
        MODELO, "job-1"
    )

    guard.reservar_com_circuito("job-2", MODELO)
    assert guard.consultar("job-2")["state"] == "reserved"


def test_cancelamento_banco_indisponivel(
    bloqueado, monkeypatch
):
    import sqlite3

    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")

    def indisponivel(*args, **kwargs):
        raise sqlite3.OperationalError("Banco indisponivel")

    with monkeypatch.context() as m:
        m.setattr(sqlite3, "connect", indisponivel)

        with pytest.raises(sqlite3.OperationalError):
            health.cancelar_reavaliacao_nao_iniciada(
                MODELO, "job-1"
            )

    circuito = health.consultar_circuito(MODELO)
    assert circuito["state"] == "half_open"
    assert circuito["probe_job_id"] == "job-1"


def test_marcar_reserva_inconclusiva(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)

    assert guard.marcar_inconclusiva("job-1", MODELO)

    registro = guard.consultar("job-1")
    assert registro["state"] == "inconclusive"
    assert registro["task_id"] is None
    assert registro["model"] == MODELO


def test_inconclusiva_idempotente(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)

    assert guard.marcar_inconclusiva("job-1", MODELO)
    assert guard.marcar_inconclusiva("job-1", MODELO)


def test_inconclusiva_sem_reserva(sistema):
    guard, health = sistema

    assert not guard.marcar_inconclusiva("job-1", MODELO)
    assert guard.consultar("job-1") is None


def test_inconclusiva_motor_incorreto(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)

    assert not guard.marcar_inconclusiva("job-1", OUTRO)
    assert guard.consultar("job-1")["state"] == "reserved"


def test_inconclusiva_preserva_task_id(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)
    guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    assert not guard.marcar_inconclusiva("job-1", MODELO)

    registro = guard.consultar("job-1")
    assert registro["state"] == "submitted"
    assert registro["task_id"] == "task-1"


def test_inconclusiva_bloqueia_reenvio(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)
    assert guard.marcar_inconclusiva("job-1", MODELO)

    with pytest.raises(PaidTaskError):
        guard.reservar_com_circuito("job-1", MODELO)

    with pytest.raises(PaidTaskError):
        guard.reservar("job-1", MODELO)


def test_inconclusiva_persistente(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)
    assert guard.marcar_inconclusiva("job-1", MODELO)

    recuperado = PaidTaskGuard(guard.db_path)

    assert recuperado.consultar(
        "job-1"
    )["state"] == "inconclusive"


def test_inconclusiva_preserva_reavaliacao(
    bloqueado, monkeypatch
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")
    guard.reservar_com_circuito("job-1", MODELO)

    assert guard.marcar_inconclusiva("job-1", MODELO)

    assert not health.cancelar_reavaliacao_nao_iniciada(
        MODELO, "job-1"
    )

    circuito = health.consultar_circuito(MODELO)
    assert circuito["state"] == "half_open"
    assert circuito["probe_job_id"] == "job-1"
    assert circuito["probe_task_id"] is None

    with pytest.raises(PaidTaskError):
        guard.reservar_com_circuito("job-2", MODELO)


def test_recuperar_inconclusiva(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)
    assert guard.marcar_inconclusiva("job-1", MODELO)

    guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    registro = guard.consultar("job-1")
    assert registro["state"] == "submitted"
    assert registro["task_id"] == "task-1"


def test_recuperacao_inconclusiva_repetida(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)
    assert guard.marcar_inconclusiva("job-1", MODELO)

    for _ in range(2):
        guard.registrar_task_id_com_circuito(
            "job-1", MODELO, "task-1"
        )

    assert guard.consultar("job-1")["task_id"] == "task-1"


def test_recuperacao_inconclusiva_motor_errado(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)
    assert guard.marcar_inconclusiva("job-1", MODELO)

    with pytest.raises(PaidTaskError):
        guard.registrar_task_id_com_circuito(
            "job-1", OUTRO, "task-1"
        )

    assert guard.consultar("job-1")["state"] == "inconclusive"


def test_recuperacao_inconclusiva_task_duplicada(sistema):
    guard, health = sistema

    guard.reservar_com_circuito("job-1", MODELO)
    guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    guard.reservar_com_circuito("job-2", MODELO)
    assert guard.marcar_inconclusiva("job-2", MODELO)

    with pytest.raises(PaidTaskError):
        guard.registrar_task_id_com_circuito(
            "job-2", MODELO, "task-1"
        )

    registro = guard.consultar("job-2")
    assert registro["state"] == "inconclusive"
    assert registro["task_id"] is None


def test_recuperacao_inconclusiva_reavaliacao(
    bloqueado, monkeypatch
):
    guard, health = bloqueado
    monkeypatch.setattr("time.time", lambda: 1000601)

    assert health.autorizar_reavaliacao(MODELO, "job-1")
    guard.reservar_com_circuito("job-1", MODELO)
    assert guard.marcar_inconclusiva("job-1", MODELO)

    guard.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    circuito = health.consultar_circuito(MODELO)
    assert circuito["state"] == "half_open"
    assert circuito["probe_job_id"] == "job-1"
    assert circuito["probe_task_id"] == "task-1"

    assert guard.consultar("job-1")["state"] == "submitted"

    assert health.registrar_resultado(
        "task-1", MODELO, "success"
    )

    circuito = health.consultar_circuito(MODELO)
    assert circuito["state"] == "closed"
    assert circuito["level"] == 0


def test_recuperacao_inconclusiva_persistente(sistema):
    guard, health = sistema
    guard.reservar_com_circuito("job-1", MODELO)
    assert guard.marcar_inconclusiva("job-1", MODELO)

    recuperado = PaidTaskGuard(guard.db_path)
    recuperado.registrar_task_id_com_circuito(
        "job-1", MODELO, "task-1"
    )

    confirmado = PaidTaskGuard(guard.db_path)
    registro = confirmado.consultar("job-1")

    assert registro["state"] == "submitted"
    assert registro["task_id"] == "task-1"
