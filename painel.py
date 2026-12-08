
"""Painel operacional do InemacaBot."""

import asyncio
import sqlite3
from contextlib import closing
from pathlib import Path

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from job import JobStatus
from kie_client import KieClient
from kie_health import KieHealth


MOTORES = {
    "Kling Avatar": "kling/ai-avatar-standard",
    "InfiniteTalk": "infinitalk/from-audio",
}

FILAS = (
    "mkivideos",
    "mkitextos",
    "mkiservicos",
    "mkimusica",
)


def teclado_painel():
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                "Motores", callback_data="painel:motores"
            ),
            InlineKeyboardButton(
                "Saldo KIE", callback_data="painel:saldo"
            ),
        ],
        [
            InlineKeyboardButton(
                "Filas", callback_data="painel:filas"
            ),
            InlineKeyboardButton(
                "Producoes", callback_data="painel:producoes"
            ),
        ],
        [
            InlineKeyboardButton(
                "Protecao financeira",
                callback_data="painel:financeiro"
            ),
        ],
        [
            InlineKeyboardButton(
                "Atualizar painel",
                callback_data="painel:inicio"
            ),
        ],
    ])


def banco_financeiro(services):
    return Path(
        services.settings.jobs_db_path
    ).with_name("paid_tasks.db")


def resumo_producoes(services):
    jobs = services.job_registry.list_all()
    counts = {status: 0 for status in JobStatus}

    for job in jobs:
        counts[job.status] += 1

    linhas = ["PRODUCOES", ""]

    for status, total in counts.items():
        linhas.append(f"{status.value}: {total}")

    linhas.append(f"TOTAL: {len(jobs)}")

    return chr(10).join(linhas)


def resumo_filas(services):
    linhas = ["FILAS DE PRODUCAO", ""]

    for fila in FILAS:
        total = services.queue_manager.size(fila)
        linhas.append(f"{fila}: {total} aguardando")

    return chr(10).join(linhas)


def resumo_motores(banco):
    health = KieHealth(banco)
    linhas = ["ESTADO DOS MOTORES", ""]

    for nome, modelo in MOTORES.items():
        circuito = health.consultar_circuito(modelo)
        historico = health.historico(modelo)
        estado = circuito["state"]

        if estado == "half_open":
            situacao = "Reavaliacao autorizada ou pendente"

        elif estado == "open":
            segundos = circuito["segundos_restantes"]

            if segundos > 0:
                situacao = f"Bloqueado por {segundos}s"
            else:
                situacao = "Aguardando autorizacao"

        elif not historico:
            situacao = "Sem historico de funcionamento"

        elif historico[0]["state"] == "success":
            situacao = "Ultimo resultado: sucesso"

        else:
            situacao = "Ultimo resultado: falha"

        linhas.extend([
            nome,
            f"Situacao: {situacao}",
            f"Nivel de bloqueio: {circuito['level']}",
            "",
        ])

    return chr(10).join(linhas)


def resumo_financeiro(banco):
    if not banco.is_file():
        return "PROTECAO FINANCEIRA: sem banco registrado."

    with closing(sqlite3.connect(
        banco.resolve().as_uri() + "?mode=ro",
        uri=True,
    )) as conn:
        tabela = conn.execute(
            "SELECT 1 FROM sqlite_master "
            "WHERE type='table' AND name='paid_tasks'"
        ).fetchone()

        if not tabela:
            return "PROTECAO FINANCEIRA: sem reservas registradas."

        registros = dict(conn.execute(
            "SELECT state, COUNT(*) FROM paid_tasks GROUP BY state"
        ).fetchall())

    linhas = [
        "PROTECAO FINANCEIRA",
        "",
        f"Reservadas: {registros.get('reserved', 0)}",
        f"Submetidas: {registros.get('submitted', 0)}",
        f"Inconclusivas: {registros.get('inconclusive', 0)}",
        "",
        "Submetidas inclui tarefas anteriores.",
        "Nenhuma reserva pode ser liberada pelo painel.",
    ]

    return chr(10).join(linhas)


async def resumo_saldo():
    try:
        saldo = await KieClient().consultar_saldo()
        valor = f"{saldo:.2f}".replace(".", ",")
        return f"SALDO KIE: {valor} creditos"
    except Exception:
        return "SALDO KIE: consulta indisponivel."


async def renderizar_painel(services, secao="inicio"):
    banco = banco_financeiro(services)

    if secao == "saldo":
        return await resumo_saldo()

    if secao == "filas":
        return resumo_filas(services)

    if secao == "producoes":
        return resumo_producoes(services)

    if secao in ("motores", "financeiro"):
        try:
            funcao = (
                resumo_motores if secao == "motores"
                else resumo_financeiro
            )
            return await asyncio.to_thread(funcao, banco)
        except Exception:
            return "Informacoes temporariamente indisponiveis."

    return chr(10).join([
        "INEMACABOT",
        "Central de Operacoes",
        "",
        resumo_filas(services),
        "",
        resumo_producoes(services),
        "",
        "Selecione uma opcao abaixo.",
        "Painel exclusivamente informativo.",
    ])
