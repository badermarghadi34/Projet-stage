import base64
import json
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app.core.config import settings


@dataclass(frozen=True)
class GuacamoleResult:
    success: bool
    message: str
    connection_id: str | None = None


class GuacamoleClient:
    def __init__(self) -> None:
        self.base_url = settings.guacamole_base_url.rstrip("/")
        self.web_url = settings.guacamole_web_url.rstrip("/")
        self.datasource = settings.guacamole_datasource

    def authenticate(self) -> GuacamoleResult:
        payload = urlencode(
            {
                "username": settings.guacamole_username,
                "password": settings.guacamole_password,
            }
        ).encode()
        request = Request(f"{self.base_url}/tokens", data=payload, method="POST")
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
        response = self._send(request)
        if not response.success:
            return response
        data = json.loads(response.message)
        return GuacamoleResult(True, data["authToken"])

    def create_connection(
        self,
        *,
        name: str,
        protocol: str,
        hostname: str,
        port: int,
        username: str,
        password: str,
    ) -> GuacamoleResult:
        token = self.authenticate()
        if not token.success:
            return GuacamoleResult(False, f"Authentification Guacamole impossible : {token.message}")

        payload = {
            "parentIdentifier": "ROOT",
            "name": name,
            "protocol": protocol,
            "parameters": self._connection_parameters(
                protocol=protocol,
                hostname=hostname,
                port=port,
                username=username,
                password=password,
            ),
            "attributes": {
                "max-connections": "",
                "max-connections-per-user": "",
                "weight": "",
                "failover-only": "",
                "guacd-port": "",
                "guacd-encryption": "",
                "guacd-hostname": "",
            },
        }
        url = f"{self.base_url}/session/data/{self.datasource}/connections?token={token.message}"
        request = Request(url, data=json.dumps(payload).encode(), method="POST")
        request.add_header("Content-Type", "application/json")
        response = self._send(request)
        if not response.success:
            return response
        data = json.loads(response.message)
        connection_id = str(data.get("identifier") or data.get("id") or "")
        if not connection_id:
            return GuacamoleResult(False, f"Connexion Guacamole créée sans identifiant exploitable : {data}")
        return GuacamoleResult(True, "Connexion Guacamole créée.", connection_id)

    def update_connection(
        self,
        *,
        connection_id: str,
        name: str,
        protocol: str,
        hostname: str,
        port: int,
        username: str,
        password: str,
    ) -> GuacamoleResult:
        token = self.authenticate()
        if not token.success:
            return GuacamoleResult(False, f"Authentification Guacamole impossible : {token.message}")
        payload = {
            "identifier": connection_id,
            "parentIdentifier": "ROOT",
            "name": name,
            "protocol": protocol,
            "parameters": self._connection_parameters(
                protocol=protocol,
                hostname=hostname,
                port=port,
                username=username,
                password=password,
            ),
            "attributes": {},
        }
        url = f"{self.base_url}/session/data/{self.datasource}/connections/{connection_id}?token={token.message}"
        request = Request(url, data=json.dumps(payload).encode(), method="PUT")
        request.add_header("Content-Type", "application/json")
        response = self._send(request)
        if not response.success:
            return response
        return GuacamoleResult(True, "Connexion Guacamole mise à jour.", connection_id)

    def delete_connection(self, connection_id: str) -> GuacamoleResult:
        token = self.authenticate()
        if not token.success:
            return GuacamoleResult(False, f"Authentification Guacamole impossible : {token.message}")
        url = f"{self.base_url}/session/data/{self.datasource}/connections/{connection_id}?token={token.message}"
        request = Request(url, method="DELETE")
        response = self._send(request)
        if not response.success:
            return response
        return GuacamoleResult(True, "Connexion Guacamole supprimée.")

    def connection_url(self, connection_id: str) -> str:
        client_id = encode_connection_id(connection_id, self.datasource)
        return f"{self.web_url}/#/client/{client_id}"

    def authenticated_connection_url(self, connection_id: str) -> GuacamoleResult:
        token = self.authenticate()
        if not token.success:
            return GuacamoleResult(False, token.message)
        client_id = encode_connection_id(connection_id, self.datasource)
        return GuacamoleResult(True, f"{self.web_url}/#/client/{client_id}?token={token.message}", connection_id)

    def _send(self, request: Request) -> GuacamoleResult:
        try:
            with urlopen(request, timeout=10) as response:
                return GuacamoleResult(True, response.read().decode())
        except HTTPError as exc:
            body = exc.read().decode(errors="replace")
            return GuacamoleResult(False, f"HTTP {exc.code} : {body}")
        except URLError as exc:
            return GuacamoleResult(False, f"Guacamole indisponible : {exc.reason}")
        except TimeoutError:
            return GuacamoleResult(False, "Guacamole ne répond pas dans le délai attendu.")

    def _connection_parameters(
        self,
        *,
        protocol: str,
        hostname: str,
        port: int,
        username: str,
        password: str,
    ) -> dict[str, str]:
        parameters = {
            "hostname": hostname,
            "port": str(port),
            "username": username,
            "password": password,
        }
        if protocol == "rdp":
            parameters.update(
                {
                    "security": "nla",
                    "ignore-cert": "true",
                }
            )
        return parameters


def encode_connection_id(connection_id: str, datasource: str = "mysql") -> str:
    raw = f"{connection_id}\0c\0{datasource}".encode()
    return base64.b64encode(raw).decode().rstrip("=")
