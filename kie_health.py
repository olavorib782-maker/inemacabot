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

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(
            parents=True, exist_ok=True
        )

        with closing(sqlite3.connect(self.db_path)) as conn:
            with conn:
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
                cursor = conn.execute(
                    """
                    INSERT INTO motor_results
                    (task_id, model, state, fail_code)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(task_id) DO NOTHING
                    """,
                    (task_id, modelo, estado, codigo_falha),
                )
                return cursor.rowcount == 1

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
