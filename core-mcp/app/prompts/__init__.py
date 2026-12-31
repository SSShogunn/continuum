from pathlib import Path

_FOLDER = Path(__file__).parent


def load(name: str) -> str:
    return (_FOLDER / f"{name}.md").read_text(encoding="utf-8").removesuffix("\n")
