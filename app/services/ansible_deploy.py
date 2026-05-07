from __future__ import annotations

import os
import base64
import json
import shlex
import stat
import subprocess
import tempfile
import ssl
import time
from dataclasses import dataclass
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.ansible import LabApplication
from app.models.domain import Provider, ProviderType
from app.models.machine import Machine, MachineStatus, OSType
from app.services.proxmox_vm import _connect, _node, find_vmid_by_name


@dataclass(frozen=True)
class DeploymentResult:
    success: bool
    message: str


def deploy_lab_applications(db: Session, lab_id: int) -> DeploymentResult:
    machines = db.scalars(
        select(Machine)
        .where(
            Machine.lab_id == lab_id,
            Machine.is_template == 0,
            Machine.status == MachineStatus.running,
        )
        .order_by(Machine.name)
    ).all()
    applications = db.scalars(
        select(LabApplication)
        .where(LabApplication.lab_id == lab_id)
        .order_by(LabApplication.os_family, LabApplication.name)
    ).all()
    if not applications:
        return DeploymentResult(False, "Aucune application Ansible définie pour ce lab.")
    if not machines:
        return DeploymentResult(False, "Aucune VM démarrée dans ce lab.")

    lines: list[str] = []
    failures = 0
    for machine in machines:
        machine_apps = [
            application
            for application in applications
            if application.os_family in ("all", machine.os_type.value)
            and (application.target_machine_id is None or application.target_machine_id == machine.id)
        ]
        if not machine_apps:
            continue
        if not machine.ip_address:
            failures += 1
            lines.append(f"{machine.name}: IP manquante.")
            continue

        for application in machine_apps:
            if machine.os_type == OSType.linux:
                result = _deploy_linux_application(machine, application)
            elif machine.os_type == OSType.windows:
                provider = db.get(Provider, machine.provider_id)
                result = _deploy_windows_application(provider, machine, application) if provider else DeploymentResult(False, "provider introuvable.")
            else:
                result = DeploymentResult(False, "OS non pris en charge.")
            if result.success:
                lines.append(f"{machine.name}: {application.name} installé.")
            else:
                failures += 1
                lines.append(f"{machine.name}: {application.name} en erreur: {result.message}")

    if not lines:
        return DeploymentResult(False, "Aucune application compatible avec les VM du lab.")
    return DeploymentResult(failures == 0, "\n".join(lines))


def _deploy_linux_application(machine: Machine, application: LabApplication) -> DeploymentResult:
    method = application.install_method
    target = application.package_name.strip()
    if method in {"package", "apt"}:
        inner = f"export DEBIAN_FRONTEND=noninteractive; apt-get update; apt-get install -y {shlex.quote(target)}"
        command = f"sudo -S sh -lc {shlex.quote(inner)}"
    elif method == "command":
        command = f"sudo -S sh -lc {shlex.quote(target)}"
    else:
        return DeploymentResult(False, f"méthode '{method}' non prise en charge sur Linux dans cette version.")

    return _run_ssh_command(
        hostname=_clean_ip(machine.ip_address),
        username=machine.username,
        password=machine.password,
        command=command,
    )


def _deploy_windows_application(provider: Provider, machine: Machine, application: LabApplication) -> DeploymentResult:
    if provider.type != ProviderType.proxmox:
        return DeploymentResult(False, "déploiement Windows automatique disponible uniquement avec Proxmox.")

    method = application.install_method
    target = application.package_name.strip()
    if method in {"package", "winget"}:
        script = _windows_winget_or_known_installer(target)
    elif method == "chocolatey":
        script = (
            "$ErrorActionPreference = 'Stop'\n"
            "if (-not (Get-Command choco.exe -ErrorAction SilentlyContinue)) { "
            "Set-ExecutionPolicy Bypass -Scope Process -Force; "
            "[System.Net.ServicePointManager]::SecurityProtocol = [System.Net.ServicePointManager]::SecurityProtocol -bor 3072; "
            "iex ((New-Object System.Net.WebClient).DownloadString('https://community.chocolatey.org/install.ps1')) "
            "}\n"
            f"choco install {shlex.quote(target)} -y --no-progress\n"
        )
    elif method == "command":
        script = target
    else:
        return DeploymentResult(False, f"méthode '{method}' non prise en charge sur Windows.")

    return _run_proxmox_windows_script(provider, machine, script)


def _windows_winget_or_known_installer(target: str) -> str:
    normalized = target.strip().lower()
    known_firefox = normalized in {"firefox", "mozilla.firefox", "mozilla firefox"}
    fallback = ""
    if known_firefox:
        fallback = r"""
$installer = "$env:TEMP\FirefoxSetup.exe"
Invoke-WebRequest -Uri "https://download.mozilla.org/?product=firefox-latest-ssl&os=win64&lang=fr" -OutFile $installer
Start-Process -FilePath $installer -ArgumentList "/S" -Wait
Start-Sleep -Seconds 5
"""
    else:
        fallback = f"throw 'winget introuvable et aucun installateur connu pour {target}'\n"
    return (
        "$ErrorActionPreference = 'Stop'\n"
        "if (Get-Command winget.exe -ErrorAction SilentlyContinue) {\n"
        f"  winget install --id {target} -e --silent --accept-package-agreements --accept-source-agreements\n"
        "} else {\n"
        f"{fallback}"
        "}\n"
        f"{_windows_verification_script(normalized)}\n"
    )


def _windows_verification_script(normalized_target: str) -> str:
    if normalized_target in {"firefox", "mozilla.firefox", "mozilla firefox"}:
        return r"""
$paths = @("C:\Program Files\Mozilla Firefox\firefox.exe", "C:\Program Files (x86)\Mozilla Firefox\firefox.exe")
foreach ($path in $paths) {
  if (Test-Path $path) {
    Write-Output "Firefox detected at $path"
    exit 0
  }
}
throw "Firefox executable not found after install"
"""
    return (
        "if ($LASTEXITCODE -ne $null -and $LASTEXITCODE -ne 0) {\n"
        "  throw \"Installer returned exit code $LASTEXITCODE\"\n"
        "}\n"
    )


def _run_proxmox_windows_script(provider: Provider, machine: Machine, script: str) -> DeploymentResult:
    session_result = _connect(provider)
    if not session_result.success or session_result.session is None:
        return DeploymentResult(False, session_result.message)
    vmid_result = find_vmid_by_name(provider, machine.name)
    if not vmid_result.success:
        return DeploymentResult(False, vmid_result.message)

    session = session_result.session
    node = _node(provider)
    encoded_script = base64.b64encode(script.strip().encode("utf-16le")).decode()
    input_data = f"powershell.exe -NoProfile -ExecutionPolicy Bypass -EncodedCommand {encoded_script}\r\nexit\r\n"
    payload = [
        ("command", r"C:\Windows\System32\cmd.exe"),
        ("input-data", input_data),
    ]
    request = Request(
        f"{session.base_url}/nodes/{node}/qemu/{vmid_result.value}/agent/exec",
        data=urlencode(payload).encode(),
        method="POST",
    )
    for key, value in session.headers.items():
        request.add_header(key, value)
    request.add_header("Content-Type", "application/x-www-form-urlencoded")
    context = ssl._create_unverified_context()
    try:
        with urlopen(request, timeout=30, context=context) as response:
            pid = json.loads(response.read().decode())["data"]["pid"]
    except Exception as exc:
        return DeploymentResult(False, f"agent Proxmox impossible: {exc}")

    for _ in range(900):
        status_request = Request(
            f"{session.base_url}/nodes/{node}/qemu/{vmid_result.value}/agent/exec-status?pid={pid}",
            method="GET",
        )
        for key, value in session.headers.items():
            status_request.add_header(key, value)
        try:
            with urlopen(status_request, timeout=30, context=context) as response:
                status = json.loads(response.read().decode())["data"]
        except Exception as exc:
            return DeploymentResult(False, f"lecture statut agent impossible: {exc}")
        if status.get("exited"):
            if status.get("exitcode") == 0:
                return DeploymentResult(True, "OK")
            output = (status.get("err-data") or status.get("out-data") or "").strip()
            return DeploymentResult(False, output[-700:] or f"code retour {status.get('exitcode')}")
        time.sleep(1)
    return DeploymentResult(False, "commande Windows trop longue.")


def _run_ssh_command(*, hostname: str, username: str, password: str, command: str) -> DeploymentResult:
    if not hostname:
        return DeploymentResult(False, "IP manquante.")
    with tempfile.TemporaryDirectory() as temp_dir:
        askpass_path = os.path.join(temp_dir, "askpass.sh")
        with open(askpass_path, "w", encoding="utf-8") as askpass:
            askpass.write("#!/bin/sh\n")
            askpass.write("cat <<'EOF'\n")
            askpass.write(password)
            askpass.write("\nEOF\n")
        os.chmod(askpass_path, stat.S_IRWXU)

        env = os.environ.copy()
        env.update(
            {
                "DISPLAY": "openlabs",
                "SSH_ASKPASS": askpass_path,
                "SSH_ASKPASS_REQUIRE": "force",
            }
        )
        ssh_command = [
            "setsid",
            "ssh",
            "-o",
            "BatchMode=no",
            "-o",
            "ConnectTimeout=10",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "UserKnownHostsFile=/tmp/openlabs_known_hosts",
            f"{username}@{hostname}",
            command,
        ]
        try:
            completed = subprocess.run(
                ssh_command,
                input=f"{password}\n",
                text=True,
                capture_output=True,
                timeout=900,
                env=env,
            )
        except subprocess.TimeoutExpired:
            return DeploymentResult(False, "commande trop longue.")
        if completed.returncode != 0:
            output = (completed.stderr or completed.stdout or "").strip()
            return DeploymentResult(False, output[-700:] or f"code retour {completed.returncode}")
        return DeploymentResult(True, "OK")


def _clean_ip(ip_address: str | None) -> str:
    return (ip_address or "").strip().split("/", 1)[0]
