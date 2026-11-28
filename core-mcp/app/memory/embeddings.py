import asyncio
import os
import threading

EMBEDDING_MODEL = os.environ.get("CONTINUUM_EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")

_model = None
_model_lock = threading.Lock()


def _get_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                from fastembed import TextEmbedding
                _model = TextEmbedding(EMBEDDING_MODEL)
    return _model


def _embed_sync(text: str) -> list[float]:
    return next(iter(_get_model().embed([text]))).tolist()


async def warm() -> None:
    await asyncio.to_thread(_get_model)


async def embed(text: str) -> list[float]:
    return await asyncio.to_thread(_embed_sync, text)
