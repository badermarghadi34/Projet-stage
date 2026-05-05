import json
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def test_proxmox_connection(
    *,
    host: str,
    port: int,
    username: str,
    password: str,
    api_token_id: str | None = None,
    api_token_secret: str | None = None,
    timeout: int = 10,
) -> tuple[bool, str]:
    base_url = _proxmox_base_url(host, port)
    if api_token_id and api_token_secret:
        return _test_with_token(base_url, api_token_id, api_token_secret, timeout)
    return _test_with_password(base_url, username, password, timeout)


def _test_with_token(base_url: str, api_token_id: str, api_token_secret: str, timeout: int) -> tuple[bool, str]:
    request = Request(f"{base_url}/version", method="GET")
    request.add_header("Authorization", f"PVEAPIToken={api_token_id}={api_token_secret}")
    return _read_version(request, timeout)


def _test_with_password(base_url: str, username: str, password: str, timeout: int) -> tuple[bool, str]:
    payload = urlencode({"username": username, "password": password}).encode()
    login_request = Request(f"{base_url}/access/ticket", data=payload, method="POST")
    login_request.add_header("Content-Type", "application/x-www-form-urlencoded")
    success, message = _send(login_request, timeout)
    if not success:
        return False, f"Authentification Proxmox impossible : {message}"

    data = json.loads(message).get("data", {})
    ticket = data.get("ticket")
    if not ticket:
        return False, "Authentification Proxmox réussie mais aucun ticket reçu."

    version_request = Request(f"{base_url}/version", method="GET")
    version_request.add_header("Cookie", f"PVEAuthCookie={ticket}")
    return _read_version(version_request, timeout)


def _read_version(request: Request, timeout: int) -> tuple[bool, str]:
    success, message = _send(request, timeout)
    if not success:
        return False, message
    data = json.loads(message).get("data", {})
    version = data.get("version") or "version inconnue"
    release = data.get("release") or ""
    suffix = f" {release}" if release else ""
    return True, f"Connexion réussie à Proxmox ({version}{suffix})."


def _send(request: Request, timeout: int) -> tuple[bool, str]:
    try:
        context = ssl._create_unverified_context()
        with urlopen(request, timeout=timeout, context=context) as response:
            return True, response.read().decode()
    except HTTPError as exc:
        body = exc.read().decode(errors="replace")
        return False, f"HTTP {exc.code} : {body}"
    except URLError as exc:
        return False, f"Proxmox indisponible : {exc.reason}"
    except TimeoutError:
        return False, "Proxmox ne répond pas dans le délai attendu."
    except json.JSONDecodeError as exc:
        return False, f"Réponse Proxmox invalide : {exc}"


def _proxmox_base_url(host: str, port: int) -> str:
    clean_host = host.strip().removeprefix("https://").removeprefix("http://").rstrip("/")
    if ":" in clean_host:
        return f"https://{clean_host}/api2/json"
    return f"https://{clean_host}:{port}/api2/json"
