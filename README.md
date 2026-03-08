# Unified Mailbox

A lightweight email web app that aggregates Gmail, Outlook, and Yahoo messages into a single interface and supports natural language search powered by Gemini.

## Features

- Connect Gmail and Outlook accounts via OAuth with automatic token refresh
- Connect IMAP providers (including Yahoo) via app passwords when OAuth is unavailable
- Display messages from all linked accounts together with per-account badges and auth type indicators
- Search mail with Gemini (semantic) or a local fallback keyword search
- Runs on a single Flask backend with a vanilla HTML/CSS/JS frontend

## Prerequisites

- Python 3.10+
- Google Cloud project with OAuth client credentials (web type)
- Azure AD app registration with Microsoft Graph permissions
- App passwords for IMAP providers you plan to connect manually
- Optional: Google Gemini API key (`GEMINI_API_KEY`) for semantic search

## Quick Start

1. Install dependencies:

   ```bash
   cd /Users/harshchaudhary/Project\ Baymax/onemail_cursor
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Export provider credentials (adjust values to your apps):

   ```bash
   export GEMINI_API_KEY="your_gemini_key"  # optional
   export GOOGLE_CLIENT_ID="your_google_client_id"
   export GOOGLE_CLIENT_SECRET="your_google_client_secret"
   export GOOGLE_REDIRECT_URI="http://localhost:8000/oauth/google/callback"
   export MS_CLIENT_ID="your_ms_app_id"
   export MS_CLIENT_SECRET="your_ms_app_secret"
   export MS_REDIRECT_URI="http://localhost:8000/oauth/outlook/callback"
   ```

   > Tip: for local development, set the redirect URIs in the Google and Azure portals to match the values above.

3. Run the Flask server:

   ```bash
   export FLASK_APP=app
   export FLASK_ENV=development
   python backend/app.py
   ```

4. Open the app:

   Visit [http://localhost:8000](http://localhost:8000) in your browser.

## Using the App

- Use the **Connect with Google** or **Connect with Outlook** buttons to launch the OAuth flow; upon returning you should see a success banner.
- For providers that require IMAP credentials (e.g., Yahoo), supply the app-specific password via the form.
- Added accounts are stored in memory only; restart the server to clear them.
- Use the search bar to perform natural-language queries. Without a Gemini key the app falls back to keyword filtering.

## Notes & Limitations

- The current implementation keeps credentials and OAuth tokens in memory for demo purposes. For production, integrate persistent encrypted storage.
- Gmail fetching uses the Gmail API (read-only scope); Outlook fetching uses Microsoft Graph `Mail.Read`. Both pull the most recent messages when you refresh.
- Gemini search sends condensed email metadata (subject, sender, snippet) to the API. Ensure compliance with your data policies before enabling.

## Project Structure

```
backend/
  app.py             # Flask entry point, API routes, OAuth callbacks
  email_service.py   # IMAP, Gmail API, and Microsoft Graph fetch helpers
  oauth_providers.py # OAuth client utilities and state tracking
frontend/
  templates/index.html
  static/
    app.js
    styles.css
requirements.txt
README.md
```

## Next Steps

- Persist accounts and email cache in a database
- Handle OAuth token storage/rotation with a secure backing store
- Expand the UI with pagination, labels, and message bodies
- Harden error handling, add unit/integration tests, and provider-specific rate limit handling
