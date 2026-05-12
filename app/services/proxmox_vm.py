from __future__ import annotations

import json
import shutil
import ssl
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlparse
from urllib.request import Request, urlopen

from app.models.domain import Provider
from app.services.esxi_vm import VMRequest, VMResult
from app.services.proxmox_provider import _proxmox_base_url


@dataclass(frozen=True)
class ProxmoxSession:
    base_url: str
    headers: dict[str, str]


def create_vm_from_iso(provider: Provider, request: VMRequest) -> VMResult:
    session_result = _connect(provider)
    if not session_result.success:
        return VMResult(False, session_result.message)
    session = session_result.session
    assert session is not None

    vmid_result = _next_vmid(session)
    if not vmid_result.success:
        return VMResult(False, vmid_result.message)

    node = _node(provider)
    vmid = vmid_result.value
    payload = {
        "vmid": vmid,
        "name": request.vm_name,
        "memory": request.ram_mb,
        "cores": request.cpu,
        "sockets": 1,
        "ostype": _ostype(request.os_type),
        "scsihw": "virtio-scsi-pci",
        "scsi0": f"{request.datastore}:{int(request.disk_gb or 20)}",
        "ide2": f"{_normalize_iso_volume(request.datastore, request.iso_path)},media=cdrom",
        "net0": f"virtio,bridge={request.network}",
        "boot": "order=ide2;scsi0",
        "agent": 1,
    }
    create_result = _post(session, f"/nodes/{node}/qemu", payload)
    if not create_result.success:
        return create_result
    task_result = _wait_for_task(session, node, create_result.value)
    if not task_result.success:
        return task_result

    start_result = _post(session, f"/nodes/{node}/qemu/{vmid}/status/start", {})
    if not start_result.success:
        return VMResult(False, f"VM créée sur Proxmox mais démarrage échoué : {start_result.message}")
    task_result = _wait_for_task(session, node, start_result.value)
    if not task_result.success:
        return VMResult(False, f"VM créée sur Proxmox mais démarrage échoué : {task_result.message}")
    return VMResult(True, f"VM '{request.vm_name}' créée et démarrée sur Proxmox (VMID {vmid}).")


def clone_template(provider: Provider, request: VMRequest) -> VMResult:
    template_vmid = (request.template_name or "").strip()
    if not template_vmid.isdigit():
        return VMResult(False, "Pour Proxmox, le champ Template doit contenir le VMID numérique du template.")

    session_result = _connect(provider)
    if not session_result.success:
        return VMResult(False, session_result.message)
    session = session_result.session
    assert session is not None

    vmid_result = _next_vmid(session)
    if not vmid_result.success:
        return VMResult(False, vmid_result.message)

    node = _node(provider)
    vmid = vmid_result.value
    clone_payload = {
        "newid": vmid,
        "name": request.vm_name,
        "full": 1,
    }
    if request.datastore:
        clone_payload["storage"] = request.datastore
    clone_result = _post(session, f"/nodes/{node}/qemu/{template_vmid}/clone", clone_payload)
    if not clone_result.success:
        return clone_result
    task_result = _wait_for_task(session, node, clone_result.value)
    if not task_result.success:
        return task_result

    config_payload = {
        "memory": request.ram_mb,
        "cores": request.cpu,
        "net0": f"virtio,bridge={request.network}",
        "agent": 1,
        "ide2": _cloudinit_volume(request.datastore),
        "ciuser": request.username,
        "cipassword": request.password,
        "ipconfig0": _ipconfig(request),
        "nameserver": request.dns or "",
    }
    config_result = _post(session, f"/nodes/{node}/qemu/{vmid}/config", config_payload)
    if not config_result.success:
        return VMResult(False, f"VM clonée sur Proxmox mais configuration échouée : {config_result.message}")

    start_result = _post(session, f"/nodes/{node}/qemu/{vmid}/status/start", {})
    if not start_result.success:
        return VMResult(False, f"VM clonée sur Proxmox mais démarrage échoué : {start_result.message}")
    task_result = _wait_for_task(session, node, start_result.value)
    if not task_result.success:
        return VMResult(False, f"VM clonée sur Proxmox mais démarrage échoué : {task_result.message}")
    return VMResult(True, f"VM '{request.vm_name}' clonée et démarrée sur Proxmox (VMID {vmid}).")


def mark_vm_as_template(provider: Provider, vmid: str) -> VMResult:
    clean_vmid = (vmid or "").strip()
    if not clean_vmid.isdigit():
        lookup_result = find_vmid_by_name(provider, clean_vmid)
        if not lookup_result.success:
            return VMResult(False, lookup_result.message)
        clean_vmid = lookup_result.value
    session_result = _connect(provider)
    if not session_result.success:
        return VMResult(False, session_result.message)
    session = session_result.session
    assert session is not None
    node = _node(provider)

    stop_result = _post(session, f"/nodes/{node}/qemu/{clean_vmid}/status/stop", {})
    if stop_result.success and stop_result.value:
        task_result = _wait_for_task(session, node, stop_result.value)
        if not task_result.success and "already stopped" not in task_result.message.lower():
            return task_result

    template_result = _post(session, f"/nodes/{node}/qemu/{clean_vmid}/template", {})
    if not template_result.success:
        return template_result
    if template_result.value:
        task_result = _wait_for_task(session, node, template_result.value)
        if not task_result.success:
            return task_result
    return VMResult(True, f"VM Proxmox {clean_vmid} convertie en template.")


def destroy_vm(provider: Provider, vmid_or_name: str) -> VMResult:
    clean_identifier = (vmid_or_name or "").strip()
    if not clean_identifier:
        return VMResult(False, "VMID ou nom Proxmox manquant.")
    if not clean_identifier.isdigit():
        lookup_result = find_vmid_by_name(provider, clean_identifier)
        if not lookup_result.success:
            return VMResult(False, lookup_result.message)
        clean_identifier = lookup_result.value

    session_result = _connect(provider)
    if not session_result.success:
        return VMResult(False, session_result.message)
    session = session_result.session
    assert session is not None
    node = _node(provider)

    stop_result = _post(session, f"/nodes/{node}/qemu/{clean_identifier}/status/stop", {})
    if stop_result.success and stop_result.value:
        task_result = _wait_for_task(session, node, stop_result.value)
        if not task_result.success and "already stopped" not in task_result.message.lower():
            return VMResult(False, f"Arrêt Proxmox échoué : {task_result.message}")

    delete_result = _delete(session, f"/nodes/{node}/qemu/{clean_identifier}", {"purge": 1, "destroy-unreferenced-disks": 1})
    if not delete_result.success:
        return VMResult(False, delete_result.message)
    if delete_result.value:
        task_result = _wait_for_task(session, node, delete_result.value)
        if not task_result.success:
            return task_result
    return VMResult(True, f"VM Proxmox {clean_identifier} supprimée.")


def power_on_vm(provider: Provider, vmid_or_name: str) -> VMResult:
    identifier_result = _resolve_vmid(provider, vmid_or_name)
    if not identifier_result.success:
        return VMResult(False, identifier_result.message)

    session_result = _connect(provider)
    if not session_result.success:
        return VMResult(False, session_result.message)
    session = session_result.session
    assert session is not None
    node = _node(provider)

    status_result = _get(session, f"/nodes/{node}/qemu/{identifier_result.value}/status/current")
    if not status_result.success:
        return VMResult(False, status_result.message)
    status = json.loads(status_result.value).get("data", {}).get("status")
    if status == "running":
        return VMResult(True, f"VM Proxmox {identifier_result.value} déjà allumée.")

    start_result = _post(session, f"/nodes/{node}/qemu/{identifier_result.value}/status/start", {})
    if not start_result.success:
        return VMResult(False, start_result.message)
    if start_result.value:
        task_result = _wait_for_task(session, node, start_result.value)
        if not task_result.success:
            return task_result
    return VMResult(True, f"VM Proxmox {identifier_result.value} allumée.")


def power_off_vm(provider: Provider, vmid_or_name: str) -> VMResult:
    identifier_result = _resolve_vmid(provider, vmid_or_name)
    if not identifier_result.success:
        return VMResult(False, identifier_result.message)

    session_result = _connect(provider)
    if not session_result.success:
        return VMResult(False, session_result.message)
    session = session_result.session
    assert session is not None
    node = _node(provider)

    status_result = _get(session, f"/nodes/{node}/qemu/{identifier_result.value}/status/current")
    if not status_result.success:
        return VMResult(False, status_result.message)
    status = json.loads(status_result.value).get("data", {}).get("status")
    if status == "stopped":
        return VMResult(True, f"VM Proxmox {identifier_result.value} déjà éteinte.")

    shutdown_result = _post(session, f"/nodes/{node}/qemu/{identifier_result.value}/status/shutdown", {"timeout": 60})
    if shutdown_result.success and shutdown_result.value:
        task_result = _wait_for_task(session, node, shutdown_result.value, timeout=90)
        if task_result.success:
            return VMResult(True, f"VM Proxmox {identifier_result.value} éteinte.")

    stop_result = _post(session, f"/nodes/{node}/qemu/{identifier_result.value}/status/stop", {})
    if not stop_result.success:
        return VMResult(False, stop_result.message)
    if stop_result.value:
        task_result = _wait_for_task(session, node, stop_result.value)
        if not task_result.success:
            return task_result
    return VMResult(True, f"VM Proxmox {identifier_result.value} éteinte.")


def _resolve_vmid(provider: Provider, vmid_or_name: str) -> _ValueResult:
    clean_identifier = (vmid_or_name or "").strip()
    if not clean_identifier:
        return _ValueResult(False, "VMID ou nom Proxmox manquant.")
    if clean_identifier.isdigit():
        return _ValueResult(True, "VMID Proxmox reçu.", clean_identifier)
    return find_vmid_by_name(provider, clean_identifier)


def find_vmid_by_name(provider: Provider, name: str) -> _ValueResult:
    clean_name = (name or "").strip()
    if not clean_name:
        return _ValueResult(False, "VMID Proxmox introuvable pour cette machine.")
    session_result = _connect(provider)
    if not session_result.success or session_result.session is None:
        return _ValueResult(False, session_result.message)
    result = _get(session_result.session, "/cluster/resources?type=vm")
    if not result.success:
        return result
    for item in json.loads(result.value).get("data", []):
        if item.get("name") == clean_name and item.get("type") == "qemu":
            return _ValueResult(True, "VMID Proxmox trouvé.", str(item.get("vmid")))
    return _ValueResult(False, f"VM Proxmox introuvable par nom : {clean_name}")


def upload_iso(provider: Provider, *, storage: str, fileobj, filename: str) -> VMResult:
    session_result = _connect(provider)
    if not session_result.success:
        return VMResult(False, session_result.message)
    session = session_result.session
    assert session is not None

    clean_storage = (storage or "").strip() or "local"
    clean_filename = _safe_iso_filename(filename)
    node = _node(provider)
    storage_result = _get(session, f"/nodes/{node}/storage/{clean_storage}/status")
    if not storage_result.success:
        return VMResult(
            False,
            f"Stockage Proxmox '{clean_storage}' inaccessible sur le node '{node}' : {storage_result.message}",
        )
    result = _upload_multipart(
        session,
        f"/nodes/{node}/storage/{clean_storage}/upload",
        fields={"content": "iso"},
        file_field="filename",
        filename=clean_filename,
        fileobj=fileobj,
    )
    if not result.success:
        return VMResult(False, result.message)
    if result.value.startswith("UPID:"):
        task_result = _wait_for_task(session, node, result.value, timeout=1800)
        if not task_result.success:
            return task_result
    return VMResult(True, f"{clean_storage}:iso/{clean_filename}")


@dataclass(frozen=True)
class _SessionResult:
    success: bool
    message: str
    session: ProxmoxSession | None = None


@dataclass(frozen=True)
class _ValueResult:
    success: bool
    message: str
    value: str = ""


def _connect(provider: Provider) -> _SessionResult:
    base_url = _proxmox_base_url(provider.host, provider.port)
    if provider.api_token_id and provider.api_token_secret:
        return _SessionResult(
            True,
            "Authentification Proxmox par token.",
            ProxmoxSession(base_url, {"Authorization": f"PVEAPIToken={provider.api_token_id}={provider.api_token_secret}"}),
        )

    payload = {"username": provider.username, "password": provider.password}
    result = _request(base_url, "/access/ticket", method="POST", payload=payload, headers={})
    if not result.success:
        return _SessionResult(False, f"Authentification Proxmox impossible : {result.message}")
    data = json.loads(result.value).get("data", {})
    ticket = data.get("ticket")
    csrf = data.get("CSRFPreventionToken")
    if not ticket or not csrf:
        return _SessionResult(False, "Authentification Proxmox réussie mais ticket incomplet.")
    return _SessionResult(
        True,
        "Authentification Proxmox par mot de passe.",
        ProxmoxSession(base_url, {"Cookie": f"PVEAuthCookie={ticket}", "CSRFPreventionToken": csrf}),
    )


def _next_vmid(session: ProxmoxSession) -> _ValueResult:
    result = _get(session, "/cluster/nextid")
    if not result.success:
        return result
    return _ValueResult(True, "VMID Proxmox reçu.", str(json.loads(result.value).get("data")))


def _get(session: ProxmoxSession, path: str) -> _ValueResult:
    return _request(session.base_url, path, method="GET", payload=None, headers=session.headers)


def _post(session: ProxmoxSession, path: str, payload: dict) -> _ValueResult:
    result = _request(session.base_url, path, method="POST", payload=payload, headers=session.headers)
    if not result.success:
        return result
    return _ValueResult(True, result.message, str(json.loads(result.value).get("data") or ""))


def _delete(session: ProxmoxSession, path: str, payload: dict | None = None) -> _ValueResult:
    if payload:
        separator = "&" if "?" in path else "?"
        path = f"{path}{separator}{urlencode(payload)}"
    result = _request(session.base_url, path, method="DELETE", payload=None, headers=session.headers)
    if not result.success:
        return result
    return _ValueResult(True, result.message, str(json.loads(result.value).get("data") or ""))


def _request(base_url: str, path: str, *, method: str, payload: dict | None, headers: dict[str, str]) -> _ValueResult:
    data = urlencode(payload).encode() if payload is not None else None
    request = Request(f"{base_url}{path}", data=data, method=method)
    for key, value in headers.items():
        request.add_header(key, value)
    if payload is not None:
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        context = ssl._create_unverified_context()
        with urlopen(request, timeout=30, context=context) as response:
            return _ValueResult(True, "Requête Proxmox terminée.", response.read().decode())
    except HTTPError as exc:
        body = exc.read().decode(errors="replace")
        return _ValueResult(False, f"HTTP {exc.code} : {body}")
    except URLError as exc:
        return _ValueResult(False, f"Proxmox indisponible : {exc.reason}")
    except TimeoutError:
        return _ValueResult(False, "Proxmox ne répond pas dans le délai attendu.")


def _upload_multipart(
    session: ProxmoxSession,
    path: str,
    *,
    fields: dict[str, str],
    file_field: str,
    filename: str,
    fileobj,
) -> _ValueResult:
    parsed = urlparse(session.base_url)
    upload_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}{path}"
    temp_path = None
    try:
        fileobj.seek(0)
        with tempfile.NamedTemporaryFile(prefix="openlabs-upload-", suffix=f"-{filename}", delete=False) as temp_file:
            temp_path = Path(temp_file.name)
            shutil.copyfileobj(fileobj, temp_file, length=1024 * 1024)

        command = ["curl", "--http1.1", "-k", "-sS", "--fail-with-body", "-H", "Expect:"]
        for key, value in session.headers.items():
            command.extend(["-H", f"{key}: {value}"])
        for name, value in fields.items():
            command.extend(["-F", f"{name}={value}"])
        command.extend(["-F", f"{file_field}=@{temp_path};filename={filename}", upload_url])
        completed = subprocess.run(command, capture_output=True, text=True, timeout=1800, check=False)
        body = (completed.stdout or completed.stderr).strip()
        if completed.returncode != 0:
            return _ValueResult(False, f"curl code {completed.returncode} : {body}")
        return _ValueResult(True, "Upload ISO Proxmox terminé.", str(json.loads(body).get("data") or ""))
    except (OSError, subprocess.TimeoutExpired) as exc:
        return _ValueResult(False, f"Upload ISO impossible : {exc}")
    except json.JSONDecodeError as exc:
        return _ValueResult(False, f"Réponse Proxmox invalide après upload : {exc}")
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def _wait_for_task(session: ProxmoxSession, node: str, upid: str, timeout: int = 600) -> VMResult:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = _get(session, f"/nodes/{node}/tasks/{upid}/status")
        if not result.success:
            return VMResult(False, result.message)
        data = json.loads(result.value).get("data", {})
        if data.get("status") == "stopped":
            exitstatus = data.get("exitstatus")
            if exitstatus == "OK":
                return VMResult(True, "Tâche Proxmox terminée.")
            return VMResult(False, f"Tâche Proxmox échouée : {exitstatus}")
        time.sleep(2)
    return VMResult(False, "Tâche Proxmox trop longue.")


def _normalize_iso_volume(storage: str, iso_path: str) -> str:
    clean = iso_path.strip()
    if clean.startswith("[") and "]" in clean:
        datastore, path = clean[1:].split("]", 1)
        return f"{datastore}:{path.strip()}"
    if ":" in clean:
        return clean
    return f"{storage}:iso/{clean}"


def _ostype(os_type: str) -> str:
    return "win11" if os_type == "windows" else "l26"


def _node(provider: Provider) -> str:
    return (provider.node or "").strip() or "pve"


def _ipconfig(request: VMRequest) -> str:
    if not request.ip_address:
        return "ip=dhcp"
    gateway = f",gw={request.gateway}" if request.gateway else ""
    ip_address = request.ip_address if "/" in request.ip_address else f"{request.ip_address}/24"
    return f"ip={ip_address}{gateway}"


def _cloudinit_volume(storage: str) -> str:
    clean_storage = (storage or "").strip() or "local-lvm"
    return f"{clean_storage}:cloudinit"


def _safe_iso_filename(filename: str) -> str:
    name = Path(filename or "upload.iso").name.replace(" ", "-")
    if not name.lower().endswith(".iso"):
        name = f"{name}.iso"
    return name
