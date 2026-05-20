import pytest
from atrium.llm.registry import register, get, list_providers


def test_register_and_get(fake_llm_provider):
    register(fake_llm_provider)
    retrieved = get("fake")
    assert retrieved.name == "fake"
    assert "fake" in list_providers()


def test_get_unknown_raises():
    with pytest.raises(KeyError):
        get("nonexistent_provider")


def test_list_providers_empty():
    # providers are module-level, so just test it runs
    providers = list_providers()
    assert isinstance(providers, list)
