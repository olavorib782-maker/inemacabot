"""Monitoramento persistente dos motores KIE."""

import sqlite3
from pathlib import Path
from contextlib import closing



def classificar_falha(codigo: str | int | None) -> str:
    """Classifica conservadoramente uma falha KIE."""

    if type(codigo) not in (str, int):
        return "desconhecida"

    codigo = str(codigo).strip()

    if codigo == "500":
        return "externa"

    if codigo in ("400", "422"):
        return "entrada"

    if codigo in ("401", "403"):
        return "autenticacao"

    if codigo == "429":
        return "limite"

    return "desconhecida"


class KieHealth:

    LIMITE_FALHAS = 2
    INTERVALOS_MINUTOS = (10, 20, 30)

    @classmethod
    def intervalo_bloqueio(cls, nivel: int) -> int:
        """Retorna o intervalo de bloqueio em segundos."""

        if type(nivel) is not int or nivel < 1:
            raise ValueError("Nivel de bloqueio invalido.")

        indice = min(
            nivel, len(cls.INTERVALOS_MINUTOS)
        ) - 1

        return cls.INTERVALOS_MINUTOS[indice] * 60


    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(
            parents=True, exist_ok=True
        )

        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")

                conn.execute("""
                    CREATE TABLE IF NOT EXISTS motor_results (
                        task_id TEXT PRIMARY KEY,
                        model TEXT NOT NULL,
                        state TEXT NOT NULL
                            CHECK(state IN ('success', 'fail')),
                        fail_code TEXT,
                        recorded_at TEXT NOT NULL
                            DEFAULT CURRENT_TIMESTAMP
                    )
                """)


                conn.execute("""
                    CREATE TABLE IF NOT EXISTS motor_circuit (
                        model TEXT PRIMARY KEY,
                        level INTEGER NOT NULL DEFAULT 0
                            CHECK(level BETWEEN 0 AND 3),
                        blocked_until REAL,
                        state TEXT NOT NULL DEFAULT 'closed'
                            CHECK(state IN (
                                'closed', 'open', 'half_open'
                            ))
                    )
                """)


                colunas = {
                    registro[1]
                    for registro in conn.execute(
                        "PRAGMA table_info(motor_circuit)"
                    )
                }

                if "probe_job_id" not in colunas:
                    conn.execute(
                        "ALTER TABLE motor_circuit "
                        "ADD COLUMN probe_job_id TEXT"
                    )

                if "probe_task_id" not in colunas:
                    conn.execute(
                        "ALTER TABLE motor_circuit "
                        "ADD COLUMN probe_task_id TEXT"
                    )

    def registrar_resultado(
        self,
        task_id: str,
        modelo: str,
        estado: str,
        codigo_falha: str | None = None,
    ) -> bool:
        """Registra um resultado terminal uma unica vez."""

        if not task_id.strip() or not modelo.strip():
            raise ValueError("Task ID ou modelo invalido.")

        if estado not in ("success", "fail"):
            raise ValueError("Estado terminal invalido.")

        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")

                vinculo = conn.execute(
                    """
                    SELECT model FROM motor_circuit
                    WHERE probe_task_id = ?
                    """,
                    (task_id,),
                ).fetchone()

                if vinculo and vinculo[0] != modelo:
                    raise ValueError(
                        "Task ID vinculado a outro motor."
                    )

                cursor = conn.execute(
                    """
                    INSERT INTO motor_results
                    (task_id, model, state, fail_code)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(task_id) DO NOTHING
                    """,
                    (task_id, modelo, estado, codigo_falha),
                )
                if cursor.rowcount != 1:
                    return False

                self._atualizar_circuito(
                    conn, modelo, task_id, estado, codigo_falha
                )
                return True

    def historico(self, modelo: str) -> list[dict]:
        """Retorna os resultados registrados do motor."""

        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row

            registros = conn.execute(
                """
                SELECT * FROM motor_results
                WHERE model = ?
                ORDER BY rowid DESC
                """,
                (modelo,),
            ).fetchall()

            return [dict(r) for r in registros]


    def falhas_consecutivas(self, modelo: str) -> int:
        """Conta falhas externas desde o ultimo sucesso."""

        total = 0

        for registro in self.historico(modelo):
            if registro["state"] == "success":
                break

            categoria = classificar_falha(
                registro["fail_code"]
            )

            if categoria == "externa":
                total += 1

        return total


    def consultar_circuito(self, modelo: str) -> dict:
        """Consulta o estado persistente do circuito."""

        import time
        import math

        if not isinstance(modelo, str) or not modelo.strip():
            raise ValueError("Modelo invalido.")

        with closing(sqlite3.connect(self.db_path)) as conn:
            conn.row_factory = sqlite3.Row

            registro = conn.execute(
                """
                SELECT * FROM motor_circuit
                WHERE model = ?
                """,
                (modelo,),
            ).fetchone()

        if registro is None:
            return {
                "model": modelo,
                "level": 0,
                "state": "closed",
                "blocked_until": None,
                "segundos_restantes": 0,
                "reavaliacao_disponivel": False,
            }

        resultado = dict(registro)
        prazo = resultado["blocked_until"]

        restantes = (
            max(0, math.ceil(prazo - time.time()))
            if prazo is not None else 0
        )

        resultado["segundos_restantes"] = restantes

        resultado["reavaliacao_disponivel"] = (
            resultado["state"] == "open"
            and prazo is not None
            and restantes == 0
        )

        return resultado


    def _atualizar_circuito(
        self, conn, modelo, task_id, estado, codigo_falha
    ):
        """Atualiza o bloqueio na mesma transacao."""

        import time

        circuito = conn.execute(
            """
            SELECT state, level, probe_task_id FROM motor_circuit
            WHERE model = ?
            """,
            (modelo,),
        ).fetchone()

        if circuito and circuito[0] == "half_open":
            if circuito[2] == task_id:
                self._concluir_reavaliacao(
                    conn, modelo, circuito[1],
                    estado, codigo_falha
                )
            return

        if circuito and circuito[0] != "closed":
            return

        if estado != "fail":
            return

        if classificar_falha(codigo_falha) != "externa":
            return

        registros = conn.execute(
            """
            SELECT state, fail_code FROM motor_results
            WHERE model = ?
            ORDER BY rowid DESC
            """,
            (modelo,),
        )

        total = 0

        for situacao, codigo in registros:
            if situacao == "success":
                break
            if classificar_falha(codigo) == "externa":
                total += 1
            if total >= self.LIMITE_FALHAS:
                break

        if total < self.LIMITE_FALHAS:
            return

        prazo = time.time() + self.intervalo_bloqueio(1)

        conn.execute(
            """
            INSERT INTO motor_circuit
            (model, level, blocked_until, state)
            VALUES (?, 1, ?, 'open')
            ON CONFLICT(model) DO UPDATE SET
                level = 1,
                blocked_until = excluded.blocked_until,
                state = 'open'
            """,
            (modelo, prazo),
        )


    def autorizar_reavaliacao(
        self, modelo: str, job_id: str
    ) -> bool:
        """Reserva uma unica tentativa de reavaliacao."""

        import time

        for valor in (modelo, job_id):
            if not isinstance(valor, str) or not valor.strip():
                raise ValueError("Modelo ou Job ID invalido.")

        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")


                banco_financeiro = conn.execute(
                    """
                    SELECT 1 FROM sqlite_master
                    WHERE type = 'table'
                      AND name = 'paid_tasks'
                    """
                ).fetchone()

                if banco_financeiro:
                    existente = conn.execute(
                        """
                        SELECT 1 FROM paid_tasks
                        WHERE job_id = ?
                        """,
                        (job_id,),
                    ).fetchone()

                    if existente:
                        return False

                autorizado = conn.execute(
                    """
                    SELECT 1 FROM motor_circuit
                    WHERE probe_job_id = ?
                      AND state = 'half_open'
                    """,
                    (job_id,),
                ).fetchone()

                if autorizado:
                    return False

                cursor = conn.execute(
                    """
                    UPDATE motor_circuit
                    SET state = 'half_open',
                        probe_job_id = ?,
                        probe_task_id = NULL
                    WHERE model = ?
                      AND state = 'open'
                      AND blocked_until IS NOT NULL
                      AND blocked_until <= ?
                    """,
                    (job_id, modelo, time.time()),
                )

                return cursor.rowcount == 1



    def cancelar_reavaliacao_nao_iniciada(
        self, modelo: str, job_id: str
    ) -> bool:
        """Cancela somente uma autorizacao sem reserva."""

        for valor in (modelo, job_id):
            if not isinstance(valor, str) or not valor.strip():
                raise ValueError("Identificacao invalida.")

        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")

                tabela = conn.execute(
                    """
                    SELECT 1 FROM sqlite_master
                    WHERE type = 'table'
                      AND name = 'paid_tasks'
                    """
                ).fetchone()

                if not tabela:
                    return False

                reserva = conn.execute(
                    """
                    SELECT 1 FROM paid_tasks
                    WHERE job_id = ?
                    """,
                    (job_id,),
                ).fetchone()

                if reserva:
                    return False

                cursor = conn.execute(
                    """
                    UPDATE motor_circuit
                    SET state = 'open',
                        probe_job_id = NULL,
                        probe_task_id = NULL
                    WHERE model = ?
                      AND state = 'half_open'
                      AND probe_job_id = ?
                      AND probe_task_id IS NULL
                    """,
                    (modelo, job_id),
                )

                return cursor.rowcount == 1


    def vincular_task_reavaliacao(
        self, modelo: str, job_id: str, task_id: str
    ) -> bool:
        """Vincula a tarefa KIE a reavaliacao autorizada."""

        for valor in (modelo, job_id, task_id):
            if not isinstance(valor, str) or not valor.strip():
                raise ValueError("Identificacao invalida.")

        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
                conn.execute("BEGIN IMMEDIATE")

                existente = conn.execute(
                    """
                    SELECT 1 FROM motor_results
                    WHERE task_id = ?
                    """,
                    (task_id,),
                ).fetchone()

                if existente:
                    return False

                vinculado = conn.execute(
                    """
                    SELECT model, probe_job_id, state
                    FROM motor_circuit
                    WHERE probe_task_id = ?
                    """,
                    (task_id,),
                ).fetchone()

                if vinculado:
                    return vinculado == (
                        modelo, job_id, "half_open"
                    )

                cursor = conn.execute(
                    """
                    UPDATE motor_circuit
                    SET probe_task_id = ?
                    WHERE model = ?
                      AND state = 'half_open'
                      AND probe_job_id = ?
                      AND probe_task_id IS NULL
                    """,
                    (task_id, modelo, job_id),
                )

                return cursor.rowcount == 1


    def _concluir_reavaliacao(
        self, conn, modelo, nivel, estado, codigo_falha
    ):
        """Processa o resultado da tentativa autorizada."""

        import time

        if estado == "success":
            conn.execute(
                """
                UPDATE motor_circuit
                SET state = 'closed',
                    level = 0,
                    blocked_until = NULL,
                    probe_job_id = NULL,
                    probe_task_id = NULL
                WHERE model = ?
                """,
                (modelo,),
            )
            return

        if classificar_falha(codigo_falha) == "externa":
            nivel = min(
                nivel + 1,
                len(self.INTERVALOS_MINUTOS)
            )

        nivel = max(1, nivel)
        prazo = time.time() + self.intervalo_bloqueio(nivel)

        conn.execute(
            """
            UPDATE motor_circuit
            SET state = 'open',
                level = ?,
                blocked_until = ?,
                probe_job_id = NULL,
                probe_task_id = NULL
            WHERE model = ?
            """,
            (nivel, prazo, modelo),
        )
