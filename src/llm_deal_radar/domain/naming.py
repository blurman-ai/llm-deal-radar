"""Узнавание провайдера и модели в разноголосице источников.

Провайдер — по первому слову имени («Google AI Studio», «Google Gemini» →
google), модель — по id без префикса организации и служебных хвостов
(«openai/gpt-oss-120b» и «GPT OSS 120B» → gptoss120b).
"""

import re

MODEL_NOISE = re.compile(r"(:free|-versatile|-instant|-instruct|-it|-latest|-chat)$")
NON_ALNUM = re.compile(r"[^a-z0-9]+")


def provider_key(provider: str) -> str:
    first = provider.split(",")[0].strip().lower().split()
    return NON_ALNUM.sub("", first[0]) if first else ""


def model_key(model_id: str) -> str:
    tail = model_id.strip().lower().split("/")[-1]
    previous = None
    while previous != tail:
        previous, tail = tail, MODEL_NOISE.sub("", tail)
    return NON_ALNUM.sub("", tail)
