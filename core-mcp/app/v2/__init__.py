import os


def enabled() -> bool:
    return os.environ.get("CONTINUUM_MEMORY_V2") == "1"
