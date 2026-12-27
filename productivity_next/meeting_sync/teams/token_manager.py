import requests
import frappe
from datetime import datetime, timedelta

_tokens = {}  # (site, client id) -> (token, expiry); one worker process can serve several sites


def get_access_token():
    settings = frappe.get_cached_doc("Meeting Sync Settings")
    tenant_id = settings.tenant_id
    client_id = settings.client_id
    key = (frappe.local.site, tenant_id, client_id)
    token, expiry = _tokens.get(key) or (None, None)
    if token and datetime.now() < expiry - timedelta(minutes=5):
        return token

    client_secret = settings.get_password("client_secret")

    url = f"https://login.microsoftonline.com/{tenant_id}/oauth2/v2.0/token"
    data = {
        "client_id": client_id,
        "client_secret": client_secret,
        "scope": "https://graph.microsoft.com/.default",
        "grant_type": "client_credentials",
    }

    # timeout added: without it a stalled token request can hang a worker forever
    res = requests.post(url, data=data, timeout=30)
    res.raise_for_status()

    token_data = res.json()
    token = token_data["access_token"]
    _tokens[key] = (token, datetime.now() + timedelta(seconds=token_data["expires_in"]))

    frappe.logger().info("MS Graph access token refreshed successfully")
    return token