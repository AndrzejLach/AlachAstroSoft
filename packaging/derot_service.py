"""Entry point of the embedded derot service (no Qt): `derot-service serve --parent-stdin`."""

import multiprocessing

if __name__ == "__main__":
    # the frozen binary re-launches itself for worker processes (parallel limb fits):
    # those must run the worker, not the command line
    multiprocessing.freeze_support()
    from derot.cli.main import app

    app()
