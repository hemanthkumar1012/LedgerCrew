import os

from . import config


class MissingKey(RuntimeError):
    pass


def make_model():
    if config.scripted():
        from .offline import ScriptedModel

        return ScriptedModel()
    from langchain_google_genai import ChatGoogleGenerativeAI

    key = os.getenv("GEMINI_API_KEY")
    if not key:
        raise MissingKey("GEMINI_API_KEY is not set")
    return ChatGoogleGenerativeAI(
        model=config.gemini_model(), google_api_key=key, timeout=60, max_retries=3
    )
