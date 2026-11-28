"""`derot serve`: local JSON/HTTP service for native and browser front ends."""

from __future__ import annotations

from typing import Annotated

import typer


def serve_cmd(
    port: Annotated[int, typer.Option(help="Port on 127.0.0.1 (0 = any free port)")] = 0,
    token: Annotated[
        str | None, typer.Option(help="Access token (default: random per launch)")
    ] = None,
    parent_stdin: Annotated[
        bool, typer.Option(help="Exit when stdin closes (set by the launching app)")
    ] = False,
) -> None:
    """Serve the core over HTTP on localhost. Prints a JSON handshake line, then serves."""
    from derot.service.server import serve

    serve(port, token, parent_stdin)
