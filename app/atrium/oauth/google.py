from authlib.integrations.httpx_client import AsyncOAuth2Client
from .base import OAuthProvider, OAuthUserInfo


class GoogleOAuth(OAuthProvider):
    name = "google"
    AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
    SCOPE = "openid email profile"

    def __init__(self, client_id: str, client_secret: str):
        self._client_id = client_id
        self._client_secret = client_secret

    def get_authorization_url(self, redirect_uri, state, code_verifier):
        client = AsyncOAuth2Client(self._client_id, self._client_secret)
        return client.create_authorization_url(
            self.AUTHORIZE_URL, redirect_uri=redirect_uri, scope=self.SCOPE,
            state=state, code_verifier=code_verifier, code_challenge_method="S256")[0]

    async def exchange_code(self, code, redirect_uri, code_verifier):
        client = AsyncOAuth2Client(self._client_id, self._client_secret)
        return await client.fetch_token(self.TOKEN_URL, code=code, redirect_uri=redirect_uri, code_verifier=code_verifier)

    async def get_user_info(self, access_token):
        client = AsyncOAuth2Client(self._client_id, self._client_secret, token={"access_token": access_token})
        resp = await client.get(self.USERINFO_URL)
        resp.raise_for_status()
        data = resp.json()
        return OAuthUserInfo(provider="google", provider_subject=data["sub"],
            email=data.get("email", data["sub"]), display_name=data.get("name", data["sub"]),
            avatar_url=data.get("picture"))
