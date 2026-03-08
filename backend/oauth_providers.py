import os
import secrets
import string
from dataclasses import dataclass
from typing import Dict, Optional
import requests
from flask import Request
from google.oauth2.credentials import Credentials as GoogleCredentials
from google_auth_oauthlib.flow import Flow as GoogleFlow
import msal
import json
from dotenv import load_dotenv
from os.path import join, dirname

dotenv_path = join(dirname("/Users/harshchaudhary/H_projects/Project Baymax/onemail_cursor/backend/.env"), '.env')

load_dotenv(dotenv_path)
os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"


@dataclass
class OAuthAccount:
    provider: str
    email: str
    token: Dict[str, str]


class OAuthStateStore:
    def __init__(self):
        self._state: Dict[str, Dict[str, str]] = {}

    def create(self, provider: str, meta: Optional[Dict[str, str]] = None) -> str:
        state = self._generate_state()
        self._state[state] = {"provider": provider, **(meta or {})}
        return state

    def pop(self, state: str) -> Optional[Dict[str, str]]:
        return self._state.pop(state, None)

    @staticmethod
    def _generate_state() -> str:
        alphabet = string.ascii_letters + string.digits
        return "".join(secrets.choice(alphabet) for _ in range(32))


class GoogleOAuthClient:
    def __init__(self, credentials_path: Optional[str] = None):
        # Resolve path relative to project root (parent of backend directory)
        if credentials_path is None:
            # Get the directory where this file is located (backend/)
            backend_dir = os.path.dirname(os.path.abspath(__file__))
            # Go up one level to project root
            project_root = os.path.dirname(backend_dir)
            credentials_path = os.path.join(project_root, "credentials.json")
        else:
            # If path is provided, make it absolute
            if not os.path.isabs(credentials_path):
                backend_dir = os.path.dirname(os.path.abspath(__file__))
                project_root = os.path.dirname(backend_dir)
                credentials_path = os.path.join(project_root, credentials_path)

        self.credentials_path = credentials_path
        
        # Try to load credentials, but don't fail if file doesn't exist
        if not os.path.exists(credentials_path):
            self.client_id = None
            self.client_secret = None
            self.redirect_uri = None
        else:
            try:
                with open(credentials_path, "r") as f:
                    creds_data = json.load(f)
                
                # Handle both direct structure and nested 'web' structure
                if "web" in creds_data:
                    creds_data = creds_data["web"]
                
                self.client_id = creds_data.get("client_id")
                self.client_secret = creds_data.get("client_secret")
                
                # Try to get redirect_uri from credentials, or use environment variable, or default
                if "redirect_uris" in creds_data and creds_data["redirect_uris"]:
                    self.redirect_uri = creds_data["redirect_uris"][0]
                elif "redirect_uri" in creds_data:
                    self.redirect_uri = creds_data["redirect_uri"]
                else:
                    # Fallback to environment variable or default
                    self.redirect_uri = os.getenv("GOOGLE_REDIRECT_URI", "http://localhost:8000/oauth/google/callback")
                    
            except (KeyError, json.JSONDecodeError, IndexError) as e:
                # If there's an error parsing, set to None so is_configured returns False
                self.client_id = None
                self.client_secret = None
                self.redirect_uri = None
                print(f"Warning: Error loading credentials.json: {e}")
        
        self.scopes = [
            "https://www.googleapis.com/auth/userinfo.email",
            "openid",
            "https://www.googleapis.com/auth/gmail.readonly",
            "https://www.googleapis.com/auth/gmail.send",
        ]

    @property
    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.redirect_uri)

    def authorization_url(self, state: str) -> str:
        if not self.is_configured:
            raise RuntimeError(f"Google OAuth is not configured. Missing credentials.json at {self.credentials_path}")
        
        flow = GoogleFlow.from_client_secrets_file(
            self.credentials_path,
            scopes=self.scopes,
            redirect_uri=self.redirect_uri,
        )
        auth_url, _ = flow.authorization_url(
            access_type="offline",
            include_granted_scopes="true",
            state=state,
            prompt="consent",
        )
        return auth_url

    def fetch_token(self, request: Request) -> OAuthAccount:
        if not self.is_configured:
            raise RuntimeError(f"Google OAuth is not configured. Missing credentials.json at {self.credentials_path}")

        flow = GoogleFlow.from_client_secrets_file(
            self.credentials_path,
            scopes=self.scopes,
            redirect_uri=self.redirect_uri,
        )
        flow.fetch_token(authorization_response=request.url)
        credentials = flow.credentials
        userinfo = self._fetch_userinfo(credentials)
        return OAuthAccount(
            provider="google",
            email=userinfo.get("email", ""),
            token={
                "token": credentials.token,
                "refresh_token": credentials.refresh_token,
                "token_uri": credentials.token_uri,
                "client_id": credentials.client_id,
                "client_secret": credentials.client_secret,
                "scopes": credentials.scopes,
            },
        )

    @staticmethod
    def _fetch_userinfo(credentials: GoogleCredentials) -> Dict[str, str]:
        response = requests.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {credentials.token}"},
            timeout=10,
        )
        response.raise_for_status()
        return response.json()

MS_CLIENT_ID=os.environ.get("MS_CLIENT_ID")
MS_CLIENT_SECRET=os.environ.get("MS_CLIENT_SECRET")
class MicrosoftOAuthClient:
    def __init__(self):
        self.client_id = MS_CLIENT_ID
        self.client_secret = MS_CLIENT_SECRET
        self.redirect_uri = "http://localhost:8000/auth/microsoft/callback"
        self.authority = "https://login.microsoftonline.com/common"

        # 👇 Used only for login URL (can include reserved scopes)
        self.auth_scopes = [
            "User.Read",
            "Mail.Read",
            "email",


        ]

        # 👇 Used for token acquisition (must exclude reserved scopes)
        self.token_scopes = [
            "User.Read",
            "Mail.Read",
            "email",
        ]

    @property
    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret and self.redirect_uri)

    def authorization_url(self, state: str) -> str:
        app = msal.ConfidentialClientApplication(
            client_id=self.client_id,
            client_credential=self.client_secret,
            authority=self.authority,
        )
        return app.get_authorization_request_url(
            scopes=self.auth_scopes,  # ✅ this can include openid/offline_access
            state=state,
            redirect_uri=self.redirect_uri,
            prompt="consent",
        )

    def fetch_token(self, request_args: Dict[str, str]) -> OAuthAccount:
        if not self.is_configured:
            raise RuntimeError("Microsoft OAuth is not configured")

        code = request_args.get("code")
        if not code:
            raise ValueError("Missing authorization code")

        app = msal.ConfidentialClientApplication(
            client_id=self.client_id,
            client_credential=self.client_secret,
            authority=self.authority,
        )

        # ✅ only use token_scopes here
        result = app.acquire_token_by_authorization_code(
            code,
            scopes=self.token_scopes,
            redirect_uri=self.redirect_uri,
        )

        if "access_token" not in result:
            raise RuntimeError(result.get("error_description", "Failed to obtain token"))

        userinfo = self._fetch_userinfo(result["access_token"])
        return OAuthAccount(
            provider="outlook",
            email=userinfo.get("mail") or userinfo.get("userPrincipalName", ""),
            token=result,
        )

    @staticmethod
    def _fetch_userinfo(access_token: str) -> Dict[str, str]:
        response = requests.get(
            "https://graph.microsoft.com/v1.0/me",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )
        response.raise_for_status()
        return response.json()
