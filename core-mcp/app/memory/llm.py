import os
from functools import lru_cache

import instructor
from openai import AsyncOpenAI
from pydantic import BaseModel


@lru_cache(maxsize=4)
def _client(api_key: str, base_url: str) -> instructor.AsyncInstructor:
    client = AsyncOpenAI(api_key=api_key, base_url=base_url or None, max_retries=2, timeout=60)
    return instructor.from_openai(client, mode=instructor.Mode.JSON_SCHEMA)


def model_name(capture: bool = False) -> str:
    chosen = os.environ.get("CONTINUUM_CAPTURE_EXTRACTION_MODEL", "") if capture else ""
    return (chosen or os.environ.get("CONTINUUM_FACT_EXTRACTION_MODEL", "")).removeprefix("openai/")


async def structured_with_usage[T: BaseModel](
    prompt: str, response_model: type[T], system: str = "", model: str = ""
) -> tuple[T, int, int]:
    model = model or model_name()
    api_key = os.environ.get("CONTINUUM_FACT_EXTRACTION_API_KEY", "")
    if not model or not api_key:
        raise RuntimeError("CONTINUUM_FACT_EXTRACTION_MODEL/API_KEY is not set")
    messages = [{"role": "system", "content": system}] if system else []
    messages.append({"role": "user", "content": prompt})
    effort = os.environ.get("CONTINUUM_FACT_EXTRACTION_REASONING_EFFORT", "none")
    result, completion = await _client(
        api_key, os.environ.get("CONTINUUM_FACT_EXTRACTION_API_BASE", "")
    ).chat.completions.create_with_completion(
        model=model,
        messages=messages,
        response_model=response_model,
        max_retries=2,
        **({"reasoning_effort": effort} if effort else {}),
    )
    usage = completion.usage
    return result, usage.prompt_tokens, usage.completion_tokens


async def structured[T: BaseModel](prompt: str, response_model: type[T]) -> T:
    result, _, _ = await structured_with_usage(prompt, response_model)
    return result
