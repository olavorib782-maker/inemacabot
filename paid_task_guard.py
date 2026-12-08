"""Protecao persistente contra duplicidade de tarefas pagas."""

import sqlite3
from pathlib import Path


class PaidTaskError(RuntimeError):
    """Falha ou duplicidade de tarefa paga."""


class PaidTaskGuard:

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(
            parents=True, exist_ok=True
        )

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS paid_tasks (
                    job_id TEXT PRIMARY KEY,
                    model TEXT NOT NULL,
                    state TEXT NOT NULL,
                    task_id TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            """)


    @staticmethod
    def _verificar_job_autorizado(
        conn, job_id, modelo, integrado=False
    ):
        """Protege a exclusividade da reavaliacao."""

        tabela = conn.execute(
            """
            SELECT 1 FROM sqlite_master
            WHERE type = 'table'
              AND name = 'motor_circuit'
            """
        ).fetchone()

        if not tabela:
            return

        autorizacoes = conn.execute(
            """
            SELECT model FROM motor_circuit
            WHERE probe_job_id = ?
              AND state = 'half_open'
            """,
            (job_id,),
        ).fetchall()

        if autorizacoes and (
            not integrado
            or autorizacoes != [(modelo,)]
        ):
            raise PaidTaskError(
                "Job reservado para reavaliacao KIE."
            )


    def reservar(self, job_id: str, modelo: str):
        """Reserva antes de enviar uma tarefa paga."""

        if not job_id.strip() or not modelo.strip():
            raise ValueError("Job ou modelo invalido.")

        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute("BEGIN IMMEDIATE")

                self._verificar_job_autorizado(
                    conn, job_id, modelo
                )

                conn.execute(
                    """
                    INSERT INTO paid_tasks
                    (job_id, model, state)
                    VALUES (?, ?, ?)
                    """,
                    (job_id, modelo, "reserved"),
                )

        except sqlite3.IntegrityError as erro:
            raise PaidTaskError(
                "Tarefa paga ja registrada. "
                "Novo envio bloqueado."
            ) from erro

    def registrar_task_id(
        self, job_id: str, task_id: str
    ):
        """Registra o identificador recebido da KIE."""

        if not task_id.strip():
            raise ValueError("Task ID invalido.")

        with sqlite3.connect(self.db_path) as conn:
            cursor = conn.execute(
                """
                UPDATE paid_tasks
                SET task_id = ?, state = ?
                WHERE job_id = ?
                AND state = ?
                """,
                (task_id, "submitted", job_id, "reserved"),
            )

            if cursor.rowcount != 1:
                raise PaidTaskError(
                    "Reserva inexistente ou ja submetida."
                )

    def consultar(self, job_id: str):
        """Recupera uma tarefa registrada."""

        with sqlite3.connect(self.db_path) as conn:
            conn.row_factory = sqlite3.Row

            registro = conn.execute(
                """
                SELECT * FROM paid_tasks
                WHERE job_id = ?
                """,
                (job_id,),
            ).fetchone()

            return dict(registro) if registro else None



    def marcar_inconclusiva(
        self, job_id: str, modelo: str
    ) -> bool:
        """Identifica uma reserva de envio inconclusivo."""

        from contextlib import closing

        for valor in (job_id, modelo):
            if not isinstance(valor, str) or not valor.strip():
                raise ValueError("Identificacao invalida.")

        try:
            with closing(sqlite3.connect(self.db_path)) as conn:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")

                    registro = conn.execute(
                        """
                        SELECT model, state, task_id
                        FROM paid_tasks
                        WHERE job_id = ?
                        """,
                        (job_id,),
                    ).fetchone()

                    if registro == (
                        modelo, "inconclusive", None
                    ):
                        return True

                    if registro != (
                        modelo, "reserved", None
                    ):
                        return False

                    cursor = conn.execute(
                        """
                        UPDATE paid_tasks
                        SET state = 'inconclusive'
                        WHERE job_id = ?
                          AND model = ?
                          AND state = 'reserved'
                          AND task_id IS NULL
                        """,
                        (job_id, modelo),
                    )

                    return cursor.rowcount == 1

        except sqlite3.Error as erro:
            raise PaidTaskError(
                "Falha no registro inconclusivo. "
                "Novo envio bloqueado."
            ) from erro


    def reservar_com_circuito(
        self, job_id: str, modelo: str
    ):
        """Reserva uma tarefa respeitando o circuito KIE."""

        from contextlib import closing
        from kie_health import KieHealth

        for valor in (job_id, modelo):
            if not isinstance(valor, str) or not valor.strip():
                raise ValueError("Job ou modelo invalido.")

        try:
            KieHealth(self.db_path)

            with closing(sqlite3.connect(self.db_path)) as conn:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")

                    self._verificar_job_autorizado(
                        conn, job_id, modelo,
                        integrado=True
                    )


                    circuito = conn.execute(
                        """
                        SELECT state, probe_job_id, probe_task_id
                        FROM motor_circuit
                        WHERE model = ?
                        """,
                        (modelo,),
                    ).fetchone()

                    if circuito is not None:
                        estado, autorizado, task_id = circuito

                        permitido = (
                            estado == "closed"
                            or (
                                estado == "half_open"
                                and autorizado == job_id
                                and task_id is None
                            )
                        )

                        if not permitido:
                            raise PaidTaskError(
                                "Circuito KIE bloqueado. "
                                "Nova tarefa paga nao autorizada."
                            )

                    conn.execute(
                        """
                        INSERT INTO paid_tasks
                        (job_id, model, state)
                        VALUES (?, ?, ?)
                        """,
                        (job_id, modelo, "reserved"),
                    )

        except sqlite3.IntegrityError as erro:
            raise PaidTaskError(
                "Tarefa paga ja registrada. "
                "Novo envio bloqueado."
            ) from erro

        except sqlite3.Error as erro:
            raise PaidTaskError(
                "Protecao financeira indisponivel. "
                "Novo envio bloqueado."
            ) from erro


    def registrar_task_id_com_circuito(
        self, job_id: str, modelo: str, task_id: str
    ):
        """Registra a tarefa e sua reavaliacao atomicamente."""

        from contextlib import closing
        from kie_health import KieHealth

        for valor in (job_id, modelo, task_id):
            if not isinstance(valor, str) or not valor.strip():
                raise ValueError("Identificacao invalida.")

        try:
            KieHealth(self.db_path)

            with closing(sqlite3.connect(self.db_path)) as conn:
                with conn:
                    conn.execute("BEGIN IMMEDIATE")

                    registro = conn.execute(
                        """
                        SELECT model, state, task_id
                        FROM paid_tasks WHERE job_id = ?
                        """,
                        (job_id,),
                    ).fetchone()

                    if not registro or registro[0] != modelo:
                        raise PaidTaskError(
                            "Reserva ou modelo invalido."
                        )

                    if registro == (modelo, "submitted", task_id):
                        return

                    if registro not in (
                        (modelo, "reserved", None),
                        (modelo, "inconclusive", None),
                    ):
                        raise PaidTaskError(
                            "Reserva incompatível."
                        )

                    duplicado = conn.execute(
                        """
                        SELECT 1 FROM paid_tasks
                        WHERE task_id = ? AND job_id != ?
                        """,
                        (task_id, job_id),
                    ).fetchone()

                    terminal = conn.execute(
                        """
                        SELECT 1 FROM motor_results
                        WHERE task_id = ?
                        """,
                        (task_id,),
                    ).fetchone()

                    if duplicado or terminal:
                        raise PaidTaskError(
                            "Task ID ja registrado."
                        )

                    vinculo = conn.execute(
                        """
                        SELECT model, probe_job_id, state
                        FROM motor_circuit
                        WHERE probe_task_id = ?
                        """,
                        (task_id,),
                    ).fetchone()

                    if vinculo and vinculo != (
                        modelo, job_id, "half_open"
                    ):
                        raise PaidTaskError(
                            "Task ID vinculado a outra operacao."
                        )

                    circuito = conn.execute(
                        """
                        SELECT state, probe_job_id, probe_task_id
                        FROM motor_circuit
                        WHERE model = ?
                        """,
                        (modelo,),
                    ).fetchone()

                    if (
                        circuito
                        and circuito[0] == "half_open"
                        and circuito[1] == job_id
                    ):
                        if circuito[2] not in (None, task_id):
                            raise PaidTaskError(
                                "Reavaliacao ja vinculada."
                            )

                        conn.execute(
                            """
                            UPDATE motor_circuit
                            SET probe_task_id = ?
                            WHERE model = ?
                            """,
                            (task_id, modelo),
                        )

                    cursor = conn.execute(
                        """
                        UPDATE paid_tasks
                        SET task_id = ?, state = 'submitted'
                        WHERE job_id = ?
                          AND model = ?
                          AND state IN ('reserved', 'inconclusive')
                          AND task_id IS NULL
                        """,
                        (task_id, job_id, modelo),
                    )

                    if cursor.rowcount != 1:
                        raise PaidTaskError(
                            "Falha no registro financeiro."
                        )

        except sqlite3.Error as erro:
            raise PaidTaskError(
                "Falha no registro integrado. "
                "Novo envio nao autorizado."
            ) from erro
