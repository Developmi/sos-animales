"""CLI entrypoint for SOS Animales operational commands."""

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime

from app import housekeeping
from app.config import settings
from app.shared import maintenance
from app.shared.email import test_smtp_connection


async def handle_maintenance(args: argparse.Namespace) -> int:
    """Execute maintenance subcommand."""
    action = args.action.lower()

    if action == "on":
        reason = (
            getattr(args, "reason", "") or "Pausa operativa manual por administrador"
        )
        success = await maintenance.set_maintenance_mode(True, reason=reason)
        if success:
            print(f"✓ MODO MANTENIMIENTO ACTIVADO: {reason}")
            return 0
        print("✗ Error: no se pudo activar el modo mantenimiento")
        return 1

    if action == "off":
        success = await maintenance.set_maintenance_mode(False)
        if success:
            print("✓ MODO MANTENIMIENTO DESACTIVADO: Sistema en línea")
            return 0
        print("✗ Error: no se pudo desactivar el modo mantenimiento")
        return 1

    if action == "status":
        info = await maintenance.get_maintenance_info()
        active = info.get("active", False)
        status_str = (
            "ACTIVO (503 Service Unavailable)" if active else "INACTIVO (En línea)"
        )
        source_str = info.get("source", "unknown")
        reason_str = info.get("reason", "N/A")
        print(f"Estado de Mantenimiento: {status_str}")
        print(f"Origen del dato: {source_str}")
        if active and reason_str:
            print(f"Motivo: {reason_str}")
        return 0

    print(f"Acción desconocida: {action}. Use on, off o status.")
    return 1


def handle_test_smtp(args: argparse.Namespace) -> int:
    """Execute live diagnostic test of email provider configuration and connectivity."""
    to_email: str | None = getattr(args, "to", None)
    provider_name = (settings.EMAIL_PROVIDER or "smtp").lower()
    print(f"Iniciando prueba de diagnóstico (proveedor: {provider_name})...")
    ok, message = test_smtp_connection(to_email=to_email)
    if ok:
        print(f"✓ ÉXITO: {message}")
        return 0
    print(f"✗ ERROR: {message}")
    return 1


async def handle_housekeeping(args: argparse.Namespace) -> int:
    """Run the periodic job and print one JSON line with its counters."""
    now: datetime = args.now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    result = await housekeeping.run(now, args.dry_run)
    print(json.dumps(result))
    return housekeeping.exit_code(result)


def build_parser() -> argparse.ArgumentParser:
    """Build root CLI parser with subcommands."""
    parser = argparse.ArgumentParser(
        prog="python -m app.cli",
        description="Herramientas operativas de línea de comandos para SOS Animales",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True)

    # Subcommand: maintenance
    maint_parser = subparsers.add_parser(
        "maintenance",
        help="Gestionar el modo mantenimiento de la aplicación",
    )
    maint_parser.add_argument(
        "action",
        choices=["on", "off", "status"],
        help="Acción a ejecutar sobre el modo mantenimiento",
    )
    maint_parser.add_argument(
        "--reason",
        "-r",
        type=str,
        default="",
        help="Motivo opcional del mantenimiento (visible en logs y admin)",
    )

    # Subcommand: test-smtp / test-email
    for cmd_name in ("test-smtp", "test-email"):
        smtp_parser = subparsers.add_parser(
            cmd_name,
            help=f"Probar conectividad y autenticación de correo ({cmd_name})",
        )
        smtp_parser.add_argument(
            "--to",
            "-t",
            type=str,
            default=None,
            help="Destinatario opcional para enviar un correo de prueba real",
        )

    job_parser = subparsers.add_parser(
        "housekeeping",
        help="Tareas periódicas: vencimientos, reportes sin respuesta y purga",
    )
    job_parser.add_argument(
        "--dry-run", action="store_true", help="Solo contar, sin escribir ni enviar"
    )
    job_parser.add_argument(
        "--now",
        type=datetime.fromisoformat,
        default=None,
        help="Fecha y hora ISO que se toma como actual (UTC si no lleva zona)",
    )

    return parser


async def main(args: Sequence[str] | None = None) -> int:
    """CLI execution entrypoint."""
    parser = build_parser()
    parsed_args = parser.parse_args(args)

    if parsed_args.subcommand == "maintenance":
        return await handle_maintenance(parsed_args)

    if parsed_args.subcommand in ("test-smtp", "test-email"):
        return handle_test_smtp(parsed_args)

    if parsed_args.subcommand == "housekeeping":
        return await handle_housekeeping(parsed_args)

    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))
