"""Count serialized requests, using an offline upper bound without a cached tokenizer."""
import hashlib
import json
import os
import tempfile
from functools import lru_cache
from pathlib import Path

from langchain_core.messages import convert_to_openai_messages
from langchain_core.utils.function_calling import convert_to_openai_tool


@lru_cache(maxsize=1)
def tokenizer():
    # Never download a vocabulary on the request path. The benchmark primes
    # the normal tiktoken cache. Uncached installations count UTF-8 bytes.
    cache = os.getenv("TIKTOKEN_CACHE_DIR", os.getenv("DATA_GYM_CACHE_DIR", os.path.join(tempfile.gettempdir(), "data-gym-cache")))
    url = b"https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken"
    if cache:
        cached = Path(cache) / hashlib.sha1(url).hexdigest()
        try:
            checksum = hashlib.sha256(cached.read_bytes()).hexdigest()
        except OSError:
            return None
        if checksum == "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d":
            import tiktoken
            return tiktoken.get_encoding("o200k_base")
    return None


def count(value: str) -> int:
    enc = tokenizer()
    return len(enc.encode_ordinary(value)) if enc else len(value.encode())


def clip(value: str, limit: int) -> str:
    if limit < 1:
        return ""
    enc = tokenizer()
    if enc:
        return enc.decode_bytes(enc.encode_ordinary(value)[:limit]).decode(errors="ignore")
    return value.encode()[:limit].decode(errors="ignore")


def request_tokens(messages, tools) -> int:
    payload = {"messages": convert_to_openai_messages(messages)}
    if tools:
        payload["tools"] = [convert_to_openai_tool(t) for t in tools]
    return count(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
