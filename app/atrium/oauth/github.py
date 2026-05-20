import httpx
from urllib.parse import urlencode
from .base import OAuthProvider, OAuthUserInfo


class GitHubOAuth(OAuthProvider):
    name = "github"
    AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
    TOKEN_URL = "https://github.com/login/oauth/access_token"
    USERINFO_URL = "https://api.github.com/user"
    EMAILS_URL = "https://api.github.com/user/emails"
    SCOPE = "user:email"

    def __init__(self, client_id: str, client_secret: str):
        self._client_id = client_id
        self._client_secret = client_secret

    def get_authorization_url(self, redirect_uri, state, code_verifier):
        params = {"client_id": self._client_id, "redirect_uri": redirect_uri, "scope": self.SCOPE, "state": state}
        return f"{self.AUTHORIZE_URL}?{urlencode(params)}"

    async def exchange_code(self, code, redirect_uri, code_verifier):
        async with httpx.AsyncClient() as client:
            resp = await client.post(self.TOKEN_URL, headers={"Accept": "application/json"},
                data={"client_id": self._client_id, "client_secret": self._client_secret, "code": code, "redirect_uri": redirect_uri})
            resp.raise_for_status()
            return resp.json()

    async def get_user_info(self, access_token):
        headers = {"Authorization": f"Bearer {access_token}"}
        async with httpx.AsyncClient() as client:
            user_resp = await client.get(self.USERINFO_URL, headers=headers)
            user_resp.raise_for_status()
            user = user_resp.json()
            email = user.get("email")
            if not email:
                emails_resp = await client.get(self.EMAILS_URL, headers=headers)
                emails_resp.raise_for_status()
                emails = emails_resp.json()
                primary = next((e for e in emails if e.get("primary")), emails[0] if emails else None)
                email = primary["email"] if primary else f"{user['login']}@github.com"
        return OAuthUserInfo(provider="github", provider_subject=str(user["id"]),
            email=email, display_name=user.get("name") or user["login"], avatar_url=user.get("avatar_url"))
