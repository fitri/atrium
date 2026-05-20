from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class OAuthUserInfo:
    provider: str
    provider_subject: str
    email: str
    display_name: str
    avatar_url: str | None


class OAuthProvider(ABC):
    name: str

    @abstractmethod
    def get_authorization_url(self, redirect_uri: str, state: str, code_verifier: str) -> str: ...

    @abstractmethod
    async def exchange_code(self, code: str, redirect_uri: str, code_verifier: str) -> dict: ...

    @abstractmethod
    async def get_user_info(self, access_token: str) -> OAuthUserInfo: ...
