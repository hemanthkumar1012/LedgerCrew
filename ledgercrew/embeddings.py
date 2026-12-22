"""Turns text into vectors, so notes can be found by meaning."""

import math
import os
import re
import zlib

from . import config
from .db import EMBEDDING_SIZE


def cosine(a, b) -> float:
    size = math.hypot(*a) * math.hypot(*b)
    return sum(x * y for x, y in zip(a, b, strict=True)) / size if size else 0.0


class GeminiEmbedder:
    name = "gemini-embedding-001"

    def __init__(self):
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        self._model = GoogleGenerativeAIEmbeddings(
            model=self.name, google_api_key=os.environ["GEMINI_API_KEY"],
            output_dimensionality=EMBEDDING_SIZE,
        )

    def query(self, text: str) -> list[float]:
        return self._model.embed_query(text)

    def document(self, text: str) -> list[float]:
        return self._model.embed_documents([text])[0]


class WordEmbedder:
    """Counts words into fixed slots. No AI: it matches shared words, not meaning."""

    name = "words"

    def query(self, text: str) -> list[float]:
        vector = [0.0] * EMBEDDING_SIZE
        for word in re.findall(r"[a-z]{3,}", text.lower()):
            vector[zlib.crc32(word.encode()) % EMBEDDING_SIZE] += 1.0
        return vector

    document = query


def make_embedder():
    if config.scripted() or not os.getenv("GEMINI_API_KEY"):
        return WordEmbedder()
    return GeminiEmbedder()
