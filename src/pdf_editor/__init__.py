__version__ = "0.4.2"  # the same as in pyproject.toml; a test keeps them together


def main() -> None:
    from .app import main as _main

    _main()
