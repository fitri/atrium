from .base import LLMProvider

_providers: dict[str, LLMProvider] = {}


def register(provider: LLMProvider) -> None:
    _providers[provider.name] = provider


def get(name: str) -> LLMProvider:
    if name not in _providers:
        raise KeyError(f"Provider '{name}' not registered. Available: {list(_providers.keys())}")
    return _providers[name]


def list_providers() -> list[str]:
    return list(_providers.keys())
