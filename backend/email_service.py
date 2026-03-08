import imaplib
import json
import os
import ssl
from collections import deque
from dataclasses import dataclass, asdict
from datetime import timezone
from email import message_from_bytes
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime
from typing import Deque, Dict, List, Optional, Tuple
import email
import base64
from bs4 import BeautifulSoup
try:
    import google.generativeai as genai
except ModuleNotFoundError:  # pragma: no cover - optional dependency
    genai = None  # type: ignore[assignment]

from google.oauth2.credentials import Credentials as GoogleCredentials
from google.auth.transport.requests import Request as GoogleRequest
from googleapiclient.discovery import build as google_build
import requests
import msal

from oauth_providers import OAuthAccount

# Mapping for common providers
IMAP_SETTINGS = {
    "gmail": {
        "host": "imap.gmail.com",
        "port": 993,
        "use_ssl": True,
        "label": "Gmail",
        "notes": "Requires 2FA-enabled accounts with app-specific passwords or OAuth tokens.",
    },
    "outlook": {
        "host": "outlook.office365.com",
        "port": 993,
        "use_ssl": True,
        "label": "Outlook",
        "notes": "Supports personal and work accounts with app passwords or OAuth tokens.",
    },
    "yahoo": {
        "host": "imap.mail.yahoo.com",
        "port": 993,
        "use_ssl": True,
        "label": "Yahoo",
        "notes": "Requires app passwords for accounts with 2FA.",
    },
}


@dataclass
class EmailAccount:
    provider: str
    email: str
    password: str
    label: Optional[str] = None

    def to_safe_dict(self) -> Dict[str, str]:
        return {
            "provider": self.provider,
            "email": self.email,
            "label": self.label or IMAP_SETTINGS.get(self.provider, {}).get("label", self.provider.title()),
            "auth_type": "password",
        }


@dataclass
class EmailRecord:
    account_email: str
    provider: str
    subject: str
    sender: str
    timestamp: str
    snippet: str
    message_id: str = ""
    message_body: str = "" 

    def to_dict(self) -> Dict[str, str]:
        return asdict(self)
    
    def get_unique_id(self) -> str:
        """Generate unique ID for this email"""
        if self.message_id:
            return f"{self.provider}::{self.account_email}::{self.message_id}"
        # Fallback to composite key if no message_id
        return f"{self.account_email}::{self.timestamp}::{self.subject}"


class AccountManager:
    def __init__(self, storage_file: Optional[str] = None):
        self._accounts: Dict[str, EmailAccount] = {}
        self._oauth_accounts: Dict[Tuple[str, str], OAuthAccount] = {}
        self._msal_app: Optional[msal.ConfidentialClientApplication] = None
        
        # Set up storage file path
        if storage_file is None:
            # Default to emails.json in project root
            backend_dir = os.path.dirname(os.path.abspath(__file__))
            project_root = os.path.dirname(backend_dir)
            storage_file = os.path.join(project_root, "emails.json")
        self._storage_file = storage_file

    def add_account(self, provider: str, email_address: str, password: str, label: Optional[str] = None) -> None:
        provider_key = (provider or "").lower()
        if provider_key not in IMAP_SETTINGS:
            raise ValueError("Unsupported provider. Choose gmail, outlook, or yahoo.")

        if not email_address or not password:
            raise ValueError("Email and password/app token are required.")

        account = EmailAccount(provider=provider_key, email=email_address, password=password, label=label)
        self._test_connection(account)
        self._accounts[email_address.lower()] = account

    def add_oauth_account(self, account: OAuthAccount) -> None:
        key = (account.provider, account.email.lower())
        self._oauth_accounts[key] = account

    def remove_account(self, email_address: str) -> None:
        self._accounts.pop(email_address.lower(), None)
        to_delete = [key for key in self._oauth_accounts if key[1] == email_address.lower()]
        for key in to_delete:
            self._oauth_accounts.pop(key, None)

    def _save_emails_to_file(self, emails: List[Dict[str, str]]) -> None:
        """Save emails (with message body) to JSON file using unique message IDs"""
        try:
            email_dict = {}
            for email in emails:
                message_id = email.get('message_id', '')
                if message_id:
                    email_id = f"{email.get('provider', '')}::{email.get('account_email', '')}::{message_id}"
                else:
                    email_id = f"{email.get('account_email', '')}::{email.get('timestamp', '')}::{email.get('subject', '')}"
                email_dict[email_id] = email
            
            existing_emails = self._load_emails_from_file()
            for email_id, email_data in existing_emails.items():
                if email_id not in email_dict:
                    email_dict[email_id] = email_data
            
            with open(self._storage_file, "w", encoding="utf-8") as f:
                json.dump(email_dict, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"Warning: Failed to save emails to file: {e}")


    def _load_emails_from_file(self) -> Dict[str, Dict[str, str]]:
        """Load emails from JSON file"""
        if not os.path.exists(self._storage_file):
            return {}
        
        try:
            with open(self._storage_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, IOError) as e:
            print(f"Warning: Failed to load emails from file: {e}")
            return {}

    def get_stored_emails(self, limit: Optional[int] = None) -> List[Dict[str, str]]:
        """Get all stored emails from JSON file"""
        email_dict = self._load_emails_from_file()
        emails = list(email_dict.values())
        
        # Sort by timestamp (newest first)
        emails.sort(key=lambda x: x.get("timestamp", ""), reverse=True)
        
        if limit:
            emails = emails[:limit]
        
        return emails

    def list_accounts(self) -> List[Dict[str, str]]:
        # Create list copies to avoid "dictionary changed size during iteration" error
        items = [account.to_safe_dict() for account in list(self._accounts.values())]
        for account in list(self._oauth_accounts.values()):
            items.append(
                {
                    "provider": account.provider,
                    "email": account.email,
                    "label": IMAP_SETTINGS.get(account.provider, {}).get("label", account.provider.title()),
                    "auth_type": "oauth",
                }
            )
        return items

    def _test_connection(self, account: EmailAccount) -> None:
        settings = IMAP_SETTINGS[account.provider]
        host = settings["host"]
        port = settings["port"]
        use_ssl = settings.get("use_ssl", True)

        client = None
        try:
            if use_ssl:
                context = ssl.create_default_context()
                client = imaplib.IMAP4_SSL(host, port, ssl_context=context)
            else:
                client = imaplib.IMAP4(host, port)

            client.login(account.email, account.password)
        except imaplib.IMAP4.error as exc:
            raise ValueError(f"Authentication failed for {account.email}: {exc}") from exc
        except OSError as exc:
            raise ValueError(f"Unable to connect to {account.provider.title()} IMAP server: {exc}") from exc
        finally:
            if client is not None:
                try:
                    client.logout()
                except imaplib.IMAP4.error:
                    pass

    def fetch_emails(self, since=None, limit: Optional[int] = None) -> List[Dict[str, str]]:
        collected: Deque[EmailRecord] = deque()

        # Create a list copy to avoid "dictionary changed size during iteration" error
        for account in list(self._accounts.values()):
            settings = IMAP_SETTINGS[account.provider]
            emails = self._fetch_from_account(account=account, settings=settings, since=since, limit=limit)
            collected.extend(emails)

        # Create a list copy to avoid "dictionary changed size during iteration" error
        for account in list(self._oauth_accounts.values()):
            if account.provider == "google":
                emails = self._fetch_from_google_account(account, since=since, limit=limit)
            elif account.provider == "outlook":
                emails = self._fetch_from_outlook_account(account, since=since, limit=limit)
            else:
                emails = []
            collected.extend(emails)

        sorted_emails = sorted(
            collected,
            key=lambda item: item.timestamp or "",
            reverse=True,
        )
        if limit:
            sorted_emails = sorted_emails[:limit]
        
        # Convert to dict format
        email_list = [email.to_dict() for email in sorted_emails]
        
        # Save emails to JSON file
        self._save_emails_to_file(email_list)
        
        return email_list

    def _fetch_from_account(self, account: EmailAccount, settings: Dict[str, str], since=None, limit: Optional[int] = None) -> List[EmailRecord]:
        host = settings["host"]
        port = settings["port"]
        use_ssl = settings.get("use_ssl", True)

        if use_ssl:
            context = ssl.create_default_context()
            client = imaplib.IMAP4_SSL(host, port, ssl_context=context)
        else:
            client = imaplib.IMAP4(host, port)

        try:
            client.login(account.email, account.password)
            client.select("INBOX")

            criteria = ["ALL"]
            if since:
                criteria = ["SINCE", since.strftime("%d-%b-%Y")]
            status, data = client.search(None, *criteria)
            if status != "OK":
                return []

            message_numbers = data[0].split()
            if limit:
                message_numbers = message_numbers[-limit:]

            records: List[EmailRecord] = []
            for num in reversed(message_numbers):
                status, msg_data = client.fetch(num, "(RFC822)")
                if status != "OK":
                    continue

                msg_bytes = b"".join(part[1] for part in msg_data if isinstance(part, tuple))
                if not msg_bytes:
                    continue
                message = message_from_bytes(msg_bytes)

                subject_header = message.get("Subject", "")
                subject = str(make_header(decode_header(subject_header)))

                from_header = message.get("From", "")
                sender = str(make_header(decode_header(from_header)))

                date_header = message.get("Date")
                timestamp = self._parse_date(date_header)

                snippet = self._extract_snippet(message)

                # 🔧 Extract full message body
                message_body = self._extract_full_body(message)

                message_id_header = message.get("Message-ID", "")
                message_id = str(make_header(decode_header(message_id_header))) if message_id_header else ""
                if not message_id:
                    message_id = str(num.decode() if isinstance(num, bytes) else num)

                records.append(
                    EmailRecord(
                        account_email=account.email,
                        provider=account.provider,
                        subject=subject,
                        sender=sender,
                        timestamp=timestamp,
                        snippet=snippet,
                        message_id=message_id,
                    ).to_dict() | {"message_body": message_body}  # 🔧 merged full body
                )

            return [EmailRecord(**r) if isinstance(r, dict) else r for r in records]
        finally:
            try:
                client.logout()
            except imaplib.IMAP4.error:
                pass

    def _fetch_from_google_account(self, account: OAuthAccount, since=None, limit: Optional[int] = None) -> List[EmailRecord]:
        credentials = GoogleCredentials.from_authorized_user_info(account.token)
        if credentials.expired and credentials.refresh_token:
            credentials.refresh(GoogleRequest())
            self._update_google_token(account, credentials)

        service = google_build("gmail", "v1", credentials=credentials, cache_discovery=False)
        max_results = limit or 20
        query = None
        if since:
            query = f"after:{since.strftime('%Y/%m/%d')}"

        message_list = (
            service.users()
            .messages()
            .list(userId="me", maxResults=max_results, q=query)
            .execute()
        )
        messages = message_list.get("messages", [])
        records: List[EmailRecord] = []
        for message_meta in messages:
            gmail_message_id = message_meta.get("id", "")
            message = (
                service.users()
                .messages()
                .get(userId="me", id=gmail_message_id, format="full")  # 🔧 changed from 'metadata' to 'full'
                .execute()
            )
            headers = {header["name"]: header["value"] for header in message.get("payload", {}).get("headers", [])}
            subject = headers.get("Subject", "(No Subject)")
            sender = headers.get("From", "Unknown")
            date = headers.get("Date", "")
            timestamp = self._parse_date(date)
            snippet = message.get("snippet", "")
            message_id = gmail_message_id or headers.get("Message-ID", "")

            # 🔧 Extract full message body
            message_body = self._extract_gmail_body(message.get("payload", {}))

            records.append(
                EmailRecord(
                    account_email=account.email,
                    provider="google",
                    subject=subject,
                    sender=sender,
                    timestamp=timestamp,
                    snippet=snippet,
                    message_id=message_id,
                ).to_dict() | {"message_body": message_body}  # 🔧 added body
            )
        return [EmailRecord(**r) if isinstance(r, dict) else r for r in records]

    @staticmethod
    def _extract_full_body(message) -> str:
        """Extract and clean plain-text or HTML email content"""
        body = ""
        if message.is_multipart():
            for part in message.walk():
                content_type = part.get_content_type()
                disposition = part.get_content_disposition()
                if content_type in ["text/plain", "text/html"] and disposition in (None, "inline"):
                    try:
                        part_body = part.get_payload(decode=True).decode(
                            part.get_content_charset() or "utf-8", errors="ignore"
                        )
                        body += "\n" + part_body
                    except Exception:
                        continue
        else:
            try:
                body = message.get_payload(decode=True).decode(
                    message.get_content_charset() or "utf-8", errors="ignore"
                )
            except Exception:
                body = ""

        # 🔧 Clean HTML tags if needed
        return AccountManager._clean_html(body)

    @staticmethod
    def _extract_gmail_body(payload: dict) -> str:
        """Extract full body text recursively from Gmail API message payload and clean it"""
        if "parts" in payload:
            text = ""
            for part in payload["parts"]:
                text += AccountManager._extract_gmail_body(part)
            return text
        else:
            body_data = payload.get("body", {}).get("data", "")
            if not body_data:
                return ""
            decoded = base64.urlsafe_b64decode(body_data.encode("UTF-8")).decode("utf-8", errors="ignore")
            return AccountManager._clean_html(decoded)
    @staticmethod
    def _clean_html(raw_html: str) -> str:
        """Convert HTML to readable plain text"""
        soup = BeautifulSoup(raw_html, "html.parser")

        # Remove scripts and styles
        for tag in soup(["script", "style", "meta", "link", "noscript"]):
            tag.extract()

        text = soup.get_text(separator=" ", strip=True)

        # Remove excessive whitespace
        text = " ".join(text.split())
        return text

    def _update_google_token(self, account: OAuthAccount, credentials: GoogleCredentials) -> None:
        account.token.update(
            {
                "token": credentials.token,
                "refresh_token": credentials.refresh_token,
                "token_uri": credentials.token_uri,
                "client_id": credentials.client_id,
                "client_secret": credentials.client_secret,
                "scopes": credentials.scopes,
            }
        )

    def _fetch_from_outlook_account(self, account: OAuthAccount, since=None, limit: Optional[int] = None) -> List[EmailRecord]:
        token = account.token
        access_token = token.get("access_token")
        headers = {"Authorization": f"Bearer {access_token}"}

        if since:
            filter_clause = f"receivedDateTime ge {since.isoformat()}"
        else:
            filter_clause = None

        params = {"$top": limit or 20, "$select": "id,subject,from,receivedDateTime,bodyPreview"}
        if filter_clause:
            params["$filter"] = filter_clause

        response = requests.get(
            "https://graph.microsoft.com/v1.0/me/messages",
            headers=headers,
            params=params,
            timeout=10,
        )

        if response.status_code == 401 and token.get("refresh_token"):
            access_token = self._refresh_outlook_token(account)
            headers["Authorization"] = f"Bearer {access_token}"
            response = requests.get(
                "https://graph.microsoft.com/v1.0/me/messages",
                headers=headers,
                params=params,
                timeout=10,
            )

        response.raise_for_status()
        data = response.json()
        records: List[EmailRecord] = []
        for item in data.get("value", []):
            sender = item.get("from", {}).get("emailAddress", {}).get("name") or item.get("from", {}).get("emailAddress", {}).get("address", "Unknown")
            message_id = item.get("id", "")
            records.append(
                EmailRecord(
                    account_email=account.email,
                    provider="outlook",
                    subject=item.get("subject") or "(No Subject)",
                    sender=sender,
                    timestamp=item.get("receivedDateTime", ""),
                    snippet=item.get("bodyPreview", "")[:240],
                    message_id=message_id,
                )
            )
        return records

    def _refresh_outlook_token(self, account: OAuthAccount) -> str:
        if not self._msal_app:
            self._msal_app = msal.ConfidentialClientApplication(
                client_id=os.getenv("MS_CLIENT_ID"),
                client_credential=os.getenv("MS_CLIENT_SECRET"),
                authority="https://login.microsoftonline.com/common",
            )

        refresh_token = account.token.get("refresh_token")
        if not refresh_token:
            raise RuntimeError("Missing refresh token for Outlook account")

        result = self._msal_app.acquire_token_by_refresh_token(
            refresh_token,
            scopes=["User.Read", "Mail.Read"],
        )
        if "access_token" not in result:
            raise RuntimeError(result.get("error_description", "Failed to refresh outlook token"))

        account.token.update(result)
        return result["access_token"]

    @staticmethod
    def _parse_date(date_header: Optional[str]) -> str:
        if not date_header:
            return ""
        try:
            parsed = parsedate_to_datetime(date_header)
            if not parsed:
                return date_header
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
        except Exception:
            return date_header
        return parsed.isoformat()

    @staticmethod
    def _extract_snippet(message) -> str:
        snippet = ""
        if message.is_multipart():
            for part in message.walk():
                content_type = part.get_content_type()
                disposition = part.get_content_disposition()
                if content_type == "text/plain" and disposition in (None, "inline"):
                    try:
                        snippet = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", errors="ignore")
                    except Exception:
                        continue
                    break
        else:
            try:
                snippet = message.get_payload(decode=True).decode(message.get_content_charset() or "utf-8", errors="ignore")
            except Exception:
                snippet = ""
        snippet = snippet.replace("\r", " ").replace("\n", " ").strip()
        return snippet[:240]

    @staticmethod
    def simple_search(query: str, emails: List[Dict[str, str]]) -> List[Dict[str, str]]:
        query_lower = query.lower()
        matches = [email for email in emails if query_lower in email["subject"].lower() or query_lower in email["sender"].lower() or query_lower in email.get("snippet", "").lower()]
        return matches


class GeminiSearch:
    def __init__(self, api_key: Optional[str]):
        self.api_key = api_key
        self.is_available = bool(api_key and genai)
        if self.is_available:
            genai.configure(api_key=api_key)
            self._model = genai.GenerativeModel("gemini-2.5-flash")
        else:
            self._model = None

    def semantic_search(self, query: str, emails: List[Dict[str, str]]) -> List[Dict[str, str]]:
        if not self.is_available or not self._model:
            return emails

        # Limit emails to avoid token limits (max 100 for better performance)
        limited_emails = emails[:100] if len(emails) > 100 else emails
        
        try:
            prompt = self._build_prompt(query=query, emails=limited_emails)
            response = self._model.generate_content(prompt)
            if not response or not response.text:
                # Fallback to simple search if Gemini fails
                return GeminiSearch._fallback_search(query, emails)
        except Exception as e:
            print(f"Gemini search error: {e}")
            # Fallback to simple search on error
            return GeminiSearch._fallback_search(query, emails)

        email_keys = self._parse_response(response.text)
        if not email_keys:
            return GeminiSearch._fallback_search(query, emails)

        indexed = {self._make_key(email): email for email in emails}
        results = [indexed[key] for key in email_keys if key in indexed]
        return results if results else GeminiSearch._fallback_search(query, emails)

    @staticmethod
    def _make_key(email: Dict[str, str]) -> str:
        """Generate unique key for email, using message_id if available"""
        message_id = email.get('message_id', '')
        if message_id:
            return f"{email.get('provider', '')}::{email.get('account_email', '')}::{message_id}"
        # Fallback to composite key
        return f"{email.get('account_email', '')}::{email.get('timestamp', '')}::{email.get('subject', '')}"

    def _build_prompt(self, query: str, emails: List[Dict[str, str]]) -> str:
        prompt_parts = [
            "Find emails matching this query: " + query,
            "Return ONLY the email keys (one per line).",
            "Key format: provider::account_email::message_id (or account_email::timestamp::subject if no message_id)",
            "Return up to 20 most relevant matches.",
            "",
            "Emails to search:",
        ]
        
        for idx, email in enumerate(emails, 1):
            key = self._make_key(email)
            sender = email.get('sender', 'Unknown')[:50]
            subject = email.get('subject', '(No Subject)')[:80]
            snippet = email.get('snippet', '')[:100]
            prompt_parts.append(f"{idx}. {key} | From: {sender} | Subject: {subject} | {snippet}")
        
        prompt_parts.append("")
        prompt_parts.append("Return only the keys of matching emails, one per line:")
        
        return "\n".join(prompt_parts)

    def _parse_response(self, text: str) -> List[str]:
        results: List[str] = []
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            
            # Look for the key pattern: email::timestamp::subject
            if "::" in line and line.count("::") >= 2:
                # Extract key - could be on its own or after some text
                parts = line.split("::")
                if len(parts) >= 3:
                    # Reconstruct the key
                    key = "::".join(parts[:3])  # Take first 3 parts
                    results.append(key)
            # Also check if line starts with a number (from list format)
            elif line[0].isdigit() and "::" in line:
                # Extract key after the number
                key_part = line.split(".", 1)[-1].strip() if "." in line else line
                if "::" in key_part:
                    parts = key_part.split("::")
                    if len(parts) >= 3:
                        key = "::".join(parts[:3])
                        results.append(key)
        
        return results
    @staticmethod
    def _extract_full_body(message) -> str:
        """Extract the full plain-text or HTML body from an IMAP email message"""
        body = ""
        if message.is_multipart():
            for part in message.walk():
                content_type = part.get_content_type()
                disposition = part.get_content_disposition()
                if content_type in ["text/plain", "text/html"] and disposition in (None, "inline"):
                    try:
                        part_body = part.get_payload(decode=True).decode(part.get_content_charset() or "utf-8", errors="ignore")
                        body += "\n" + part_body
                    except Exception:
                        continue
        else:
            try:
                body = message.get_payload(decode=True).decode(message.get_content_charset() or "utf-8", errors="ignore")
            except Exception:
                body = ""
        return body.strip()

    @staticmethod
    def _extract_gmail_body(payload: dict) -> str:
        """Extract full body text recursively from Gmail API message payload"""
        if "parts" in payload:
            parts_text = ""
            for part in payload["parts"]:
                parts_text += AccountManager._extract_gmail_body(part)
            return parts_text
        else:
            body_data = payload.get("body", {}).get("data", "")
            if not body_data:
                return ""
            decoded = base64.urlsafe_b64decode(body_data.encode("UTF-8"))
            return decoded.decode("utf-8", errors="ignore")

    @staticmethod
    def _fallback_search(query: str, emails: List[Dict[str, str]]) -> List[Dict[str, str]]:
        """Fallback to keyword search if Gemini fails"""
        query_lower = query.lower()
        matches = []
        for email in emails:
            if (query_lower in email.get("subject", "").lower() or
                query_lower in email.get("sender", "").lower() or
                query_lower in email.get("snippet", "").lower()):
                matches.append(email)
        return matches[:20]  # Limit to 20 results
