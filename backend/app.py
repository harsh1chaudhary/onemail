import os
from datetime import datetime
from flask import Flask, jsonify, render_template, request, redirect, url_for
from urllib.parse import urlencode
from flask_cors import CORS

from email_service import AccountManager, GeminiSearch
from oauth_providers import GoogleOAuthClient, MicrosoftOAuthClient, OAuthStateStore
os.environ["OAUTHLIB_INSECURE_TRANSPORT"] = "1"

app = Flask(
    __name__,
    static_folder="../frontend/static",
    template_folder="../frontend/templates",
)


@app.get("/")
def index():
    return render_template("index.html")

CORS(app)

account_manager = AccountManager()
search_client = GeminiSearch(api_key=os.getenv("GEMINI_API_KEY"))
state_store = OAuthStateStore()
google_oauth = GoogleOAuthClient()
microsoft_oauth = MicrosoftOAuthClient()


def _oauth_redirect(status: str, provider: str, message: str):
    target = url_for("index")
    query = urlencode(
        {
            "oauth_status": status,
            "provider": provider,
            "message": message,
        }
    )
    return redirect(f"{target}?{query}")


@app.get("/api/accounts")
def list_accounts():
    accounts = account_manager.list_accounts()
    return jsonify({"accounts": accounts})


@app.post("/api/accounts")
def add_account():
    payload = request.json or {}
    provider = payload.get("provider")
    email_address = payload.get("email")
    password = payload.get("password")
    label = payload.get("label")

    try:
        account_manager.add_account(provider=provider, email_address=email_address, password=password, label=label)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({"status": "ok"}), 201


@app.get("/api/oauth/<provider>/start")
def oauth_start(provider: str):
    provider_key = (provider or "").lower()
    if provider_key == "google":
        if not google_oauth.is_configured:
            error_msg = f"Google OAuth is not configured. Please add credentials.json to the project root."
            if hasattr(google_oauth, 'credentials_path'):
                error_msg += f" Expected location: {google_oauth.credentials_path}"
            return jsonify({"error": error_msg}), 503
        state = state_store.create("google")
        auth_url = google_oauth.authorization_url(state)
        return jsonify({"auth_url": auth_url})
    if provider_key == "outlook":
        if not microsoft_oauth.is_configured:
            return jsonify({"error": "Microsoft OAuth is not configured. Set MS_CLIENT_ID, MS_CLIENT_SECRET, and MS_REDIRECT_URI environment variables."}), 503
        state = state_store.create("outlook")
        auth_url = microsoft_oauth.authorization_url(state)
        return jsonify({"auth_url": auth_url})
    return jsonify({"error": "Unsupported provider"}), 400


@app.get("/oauth/google/callback")
def oauth_google_callback():
    state = request.args.get("state", "")
    metadata = state_store.pop(state)
    if not metadata:
        return _oauth_redirect("error", "google", "Invalid OAuth state. Please try again.")
    try:
        account = google_oauth.fetch_token(request)
        if not account.email:
            raise ValueError("Google account email not available")
        account_manager.add_oauth_account(account)
        return _oauth_redirect("success", "google", f"Connected {account.email}")
    except Exception as exc:  # pylint: disable=broad-except
        return _oauth_redirect("error", "google", str(exc))


@app.get("/oauth/outlook/callback")
def oauth_outlook_callback():
    state = request.args.get("state", "")
    metadata = state_store.pop(state)
    if not metadata:
        return _oauth_redirect("error", "outlook", "Invalid OAuth state. Please try again.")
    try:
        account = microsoft_oauth.fetch_token(request.args)
        if not account.email:
            raise ValueError("Microsoft account email not available")
        account_manager.add_oauth_account(account)
        return _oauth_redirect("success", "outlook", f"Connected {account.email}")
    except Exception as exc:  # pylint: disable=broad-except
        return _oauth_redirect("error", "outlook", str(exc))


@app.delete("/api/accounts/<email_address>")
def delete_account(email_address: str):
    account_manager.remove_account(email_address)
    return jsonify({"status": "ok"})


@app.get("/api/emails")
def get_emails():
    since = request.args.get("since")
    limit = request.args.get("limit", type=int)

    if since:
        try:
            since_dt = datetime.fromisoformat(since)
        except ValueError:
            return jsonify({"error": "Invalid ISO date for 'since'"}), 400
    else:
        since_dt = None

    emails = account_manager.fetch_emails(since=since_dt, limit=limit)
    return jsonify({"emails": emails})


@app.get("/api/emails/stored")
def get_stored_emails():
    """Get all stored emails from JSON file"""
    limit = request.args.get("limit", type=int)
    emails = account_manager.get_stored_emails(limit=limit)
    return jsonify({"emails": emails, "count": len(emails)})


@app.get("/api/search")
def search_emails():
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"error": "Missing query"}), 400

    candidates = account_manager.fetch_emails(limit=200)
    if search_client.is_available:
        matches = search_client.semantic_search(query=query, emails=candidates)
        return jsonify({"emails": matches, "provider": "gemini"})

    matches = account_manager.simple_search(query=query, emails=candidates)
    return jsonify({"emails": matches, "provider": "fallback"})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", 8000)), debug=True)
