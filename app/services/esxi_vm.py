import ssl
import os
import subprocess
import tempfile
import time
import base64
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import quote

from app.models.domain import Provider


@dataclass(frozen=True)
class VMRequest:
    vm_name: str
    datastore: str
    network: str
    cpu: int
    ram_mb: int
    template_name: str = ""
    disk_gb: int = 20
    iso_path: str = ""
    ip_address: str | None = None
    gateway: str | None = None
    dns: str | None = None
    os_type: str = "linux"
    access_type: str = "ssh"
    username: str = ""
    password: str = ""


@dataclass(frozen=True)
class VMResult:
    success: bool
    message: str


def clone_template(provider: Provider, request: VMRequest) -> VMResult:
    try:
        from pyVim.connect import Disconnect, SmartConnect
        from pyVmomi import vim
    except ImportError:
        return VMResult(False, "pyVmomi n'est pas installé. Impossible de cloner la VM.")

    service_instance = None
    source_urls = None
    try:
        context = ssl._create_unverified_context()
        service_instance = SmartConnect(
            host=provider.host,
            user=provider.username,
            pwd=provider.password,
            port=provider.port,
            sslContext=context,
            connectionPoolTimeout=15,
        )
        content = service_instance.RetrieveContent()

        template = _find_object(content, vim.VirtualMachine, request.template_name)
        if template is None:
            return VMResult(False, f"Template ESXi introuvable : {request.template_name}")
        source_urls = _source_vi_urls(provider, request.template_name, template)
        if not template.config.template and template.runtime.powerState != vim.VirtualMachinePowerState.poweredOff:
            return VMResult(
                False,
                f"La VM modèle '{request.template_name}' doit être éteinte si ESXi ne la marque pas comme template.",
            )

        datastore = _find_object(content, vim.Datastore, request.datastore)
        if datastore is None:
            return VMResult(False, f"Datastore ESXi introuvable : {request.datastore}")

        network = _find_object(content, vim.Network, request.network)
        if network is None:
            return VMResult(False, f"Réseau ESXi introuvable : {request.network}")

        relocate_spec = vim.vm.RelocateSpec()
        relocate_spec.datastore = datastore
        if template.resourcePool is not None:
            relocate_spec.pool = template.resourcePool

        config_spec = vim.vm.ConfigSpec()
        config_spec.numCPUs = request.cpu
        config_spec.memoryMB = request.ram_mb
        _attach_network(config_spec, template, network, request.network, vim)
        _attach_guestinfo(config_spec, request)

        clone_spec = vim.vm.CloneSpec()
        clone_spec.location = relocate_spec
        clone_spec.config = config_spec
        clone_spec.powerOn = True
        clone_spec.template = False

        task = template.CloneVM_Task(folder=template.parent, name=request.vm_name, spec=clone_spec)
        task_result = _wait_for_task(task, vim)
        if not task_result.success:
            fallback = fallback_ovftool(provider, request, source_urls=source_urls)
            if fallback.success:
                return fallback
            return VMResult(False, f"{task_result.message} Fallback ovftool : {fallback.message}")
        source_kind = "template" if template.config.template else "VM modèle"
        return VMResult(True, f"VM '{request.vm_name}' clonée et démarrée depuis {source_kind} '{request.template_name}'.")
    except Exception as exc:
        fallback = fallback_ovftool(provider, request, source_urls=source_urls)
        if fallback.success:
            return fallback
        return VMResult(False, f"Erreur ESXi pendant le clonage : {exc}. Fallback ovftool : {fallback.message}")
    finally:
        if service_instance is not None:
            Disconnect(service_instance)


def create_vm_basic(provider: Provider, request: VMRequest) -> VMResult:
    try:
        from pyVim.connect import Disconnect, SmartConnect
        from pyVmomi import vim
    except ImportError:
        return VMResult(False, "pyVmomi n'est pas installé. Impossible de créer la VM depuis ISO.")

    service_instance = None
    try:
        context = ssl._create_unverified_context()
        service_instance = SmartConnect(
            host=provider.host,
            user=provider.username,
            pwd=provider.password,
            port=provider.port,
            sslContext=context,
            connectionPoolTimeout=15,
        )
        content = service_instance.RetrieveContent()

        datastore = _find_object(content, vim.Datastore, request.datastore)
        if datastore is None:
            return VMResult(False, f"Datastore ESXi introuvable : {request.datastore}")

        network = _find_object(content, vim.Network, request.network)
        if network is None:
            return VMResult(False, f"Réseau ESXi introuvable : {request.network}")

        datacenter = _first_object(content, vim.Datacenter)
        if datacenter is None:
            return VMResult(False, "Datacenter ESXi introuvable.")

        resource_pool = _first_resource_pool(content, vim)
        if resource_pool is None:
            return VMResult(False, "Resource pool ESXi introuvable.")

        config_spec = vim.vm.ConfigSpec(
            name=request.vm_name,
            memoryMB=request.ram_mb,
            numCPUs=request.cpu,
            guestId="windows9_64Guest" if request.os_type == "windows" else "otherLinux64Guest",
            files=vim.vm.FileInfo(vmPathName=f"[{request.datastore}]"),
            deviceChange=_iso_device_specs(datastore, network, request, vim),
        )
        _attach_guestinfo(config_spec, request)

        task = datacenter.vmFolder.CreateVM_Task(config=config_spec, pool=resource_pool)
        task_result = _wait_for_task(task, vim)
        if not task_result.success:
            return task_result

        vm = _find_object(content, vim.VirtualMachine, request.vm_name)
        if vm is not None:
            power_task = vm.PowerOnVM_Task()
            power_result = _wait_for_task(power_task, vim)
            if not power_result.success:
                return VMResult(False, f"VM créée mais démarrage échoué : {power_result.message}")

        return VMResult(True, f"VM '{request.vm_name}' créée depuis ISO et démarrée.")
    except Exception as exc:
        return VMResult(False, f"Erreur ESXi pendant la création depuis ISO : {exc}")
    finally:
        if service_instance is not None:
            Disconnect(service_instance)


def mark_vm_as_template(provider: Provider, vm_name: str) -> VMResult:
    try:
        from pyVim.connect import Disconnect, SmartConnect
        from pyVmomi import vim
    except ImportError:
        return VMResult(False, "pyVmomi n'est pas installé. Impossible de convertir en template.")

    service_instance = None
    try:
        context = ssl._create_unverified_context()
        service_instance = SmartConnect(
            host=provider.host,
            user=provider.username,
            pwd=provider.password,
            port=provider.port,
            sslContext=context,
            connectionPoolTimeout=15,
        )
        content = service_instance.RetrieveContent()
        vm = _find_object(content, vim.VirtualMachine, vm_name)
        if vm is None:
            return VMResult(False, f"VM ESXi introuvable : {vm_name}")
        if vm.runtime.powerState != vim.VirtualMachinePowerState.poweredOff:
            return VMResult(False, "La VM doit être éteinte sur ESXi avant conversion en template.")
        try:
            vm.MarkAsTemplate()
            return VMResult(True, f"VM '{vm_name}' convertie en template ESXi.")
        except Exception as exc:
            if "not supported" in str(exc).lower() or "notsupported" in exc.__class__.__name__.lower():
                return VMResult(
                    True,
                    f"ESXi standalone ne supporte pas MarkAsTemplate ; VM '{vm_name}' enregistrée comme template applicatif.",
                )
            raise
    except Exception as exc:
        return VMResult(False, f"Conversion en template échouée : {exc}")
    finally:
        if service_instance is not None:
            Disconnect(service_instance)


def power_on_vm(provider: Provider, vm_name: str) -> VMResult:
    try:
        from pyVim.connect import Disconnect, SmartConnect
        from pyVmomi import vim
    except ImportError:
        return VMResult(False, "pyVmomi n'est pas installé. Impossible d'allumer la VM sur ESXi.")

    service_instance = None
    try:
        context = ssl._create_unverified_context()
        service_instance = SmartConnect(
            host=provider.host,
            user=provider.username,
            pwd=provider.password,
            port=provider.port,
            sslContext=context,
            connectionPoolTimeout=15,
        )
        content = service_instance.RetrieveContent()
        vm = _find_object(content, vim.VirtualMachine, vm_name)
        if vm is None:
            return VMResult(False, f"VM ESXi introuvable : {vm_name}")
        if vm.config.template:
            return VMResult(False, "Cette machine est un template ESXi.")
        if vm.runtime.powerState == vim.VirtualMachinePowerState.poweredOn:
            return VMResult(True, f"VM '{vm_name}' déjà allumée sur ESXi.")
        power_result = _wait_for_task(vm.PowerOnVM_Task(), vim)
        if not power_result.success:
            return power_result
        return VMResult(True, f"VM '{vm_name}' allumée sur ESXi.")
    except Exception as exc:
        return VMResult(False, f"Allumage ESXi échoué : {exc}")
    finally:
        if service_instance is not None:
            Disconnect(service_instance)


def power_off_vm(provider: Provider, vm_name: str) -> VMResult:
    try:
        from pyVim.connect import Disconnect, SmartConnect
        from pyVmomi import vim
    except ImportError:
        return VMResult(False, "pyVmomi n'est pas installé. Impossible d'éteindre la VM sur ESXi.")

    service_instance = None
    try:
        context = ssl._create_unverified_context()
        service_instance = SmartConnect(
            host=provider.host,
            user=provider.username,
            pwd=provider.password,
            port=provider.port,
            sslContext=context,
            connectionPoolTimeout=15,
        )
        content = service_instance.RetrieveContent()
        vm = _find_object(content, vim.VirtualMachine, vm_name)
        if vm is None:
            return VMResult(False, f"VM ESXi introuvable : {vm_name}")
        if vm.config.template:
            return VMResult(False, "Cette machine est un template ESXi.")
        if vm.runtime.powerState == vim.VirtualMachinePowerState.poweredOff:
            return VMResult(True, f"VM '{vm_name}' déjà éteinte sur ESXi.")
        power_result = _wait_for_task(vm.PowerOffVM_Task(), vim)
        if not power_result.success:
            return power_result
        return VMResult(True, f"VM '{vm_name}' éteinte sur ESXi.")
    except Exception as exc:
        return VMResult(False, f"Extinction ESXi échouée : {exc}")
    finally:
        if service_instance is not None:
            Disconnect(service_instance)


def destroy_vm(provider: Provider, vm_name: str) -> VMResult:
    try:
        from pyVim.connect import Disconnect, SmartConnect
        from pyVmomi import vim
    except ImportError:
        return VMResult(False, "pyVmomi n'est pas installé. Impossible de supprimer la VM sur ESXi.")

    service_instance = None
    try:
        context = ssl._create_unverified_context()
        service_instance = SmartConnect(
            host=provider.host,
            user=provider.username,
            pwd=provider.password,
            port=provider.port,
            sslContext=context,
            connectionPoolTimeout=15,
        )
        content = service_instance.RetrieveContent()
        vm = _find_object(content, vim.VirtualMachine, vm_name)
        if vm is None:
            return VMResult(False, f"VM ESXi introuvable : {vm_name}")
        if vm.config.template:
            return VMResult(False, "Suppression refusée : cette VM est un template ESXi.")
        if vm.runtime.powerState == vim.VirtualMachinePowerState.poweredOn:
            power_task = vm.PowerOffVM_Task()
            power_result = _wait_for_task(power_task, vim)
            if not power_result.success:
                return VMResult(False, f"Extinction impossible avant suppression : {power_result.message}")
        destroy_task = vm.Destroy_Task()
        destroy_result = _wait_for_task(destroy_task, vim)
        if not destroy_result.success:
            return destroy_result
        return VMResult(True, f"VM '{vm_name}' supprimée sur ESXi.")
    except Exception as exc:
        return VMResult(False, f"Suppression ESXi échouée : {exc}")
    finally:
        if service_instance is not None:
            Disconnect(service_instance)


def prepare_guest_remote_access(
    provider: Provider,
    *,
    vm_name: str,
    os_type: str,
    username: str,
    password: str,
) -> VMResult:
    try:
        from pyVim.connect import Disconnect, SmartConnect
        from pyVmomi import vim
    except ImportError:
        return VMResult(False, "pyVmomi n'est pas installé. Impossible de préparer l'accès invité.")

    service_instance = None
    try:
        context = ssl._create_unverified_context()
        service_instance = SmartConnect(
            host=provider.host,
            user=provider.username,
            pwd=provider.password,
            port=provider.port,
            sslContext=context,
            connectionPoolTimeout=15,
        )
        content = service_instance.RetrieveContent()
        vm = _find_object(content, vim.VirtualMachine, vm_name)
        if vm is None:
            return VMResult(False, f"VM ESXi introuvable : {vm_name}")
        if vm.runtime.powerState != vim.VirtualMachinePowerState.poweredOn:
            return VMResult(False, "La VM doit être allumée pour préparer l'accès distant.")
        if vm.guest.toolsRunningStatus != "guestToolsRunning":
            return VMResult(False, "VMware Tools doit être installé et démarré dans la VM.")

        guest_auth = vim.vm.guest.NamePasswordAuthentication(
            username=username,
            password=password,
            interactiveSession=False,
        )
        process_manager = content.guestOperationsManager.processManager
        if os_type == "windows":
            program = "C:\\Windows\\System32\\WindowsPowerShell\\v1.0\\powershell.exe"
            arguments = (
                "-ExecutionPolicy Bypass -Command "
                "\"Set-ItemProperty -Path 'HKLM:\\System\\CurrentControlSet\\Control\\Terminal Server' "
                "-Name 'fDenyTSConnections' -Value 0; "
                "Enable-NetFirewallRule -DisplayGroup 'Remote Desktop'\""
            )
        else:
            program = "/bin/sh"
            arguments = (
                "-lc \""
                "if command -v apt-get >/dev/null 2>&1; then "
                "echo '%s' | sudo -S apt-get update && echo '%s' | sudo -S apt-get install -y openssh-server; "
                "elif command -v dnf >/dev/null 2>&1; then "
                "echo '%s' | sudo -S dnf install -y openssh-server; "
                "elif command -v yum >/dev/null 2>&1; then "
                "echo '%s' | sudo -S yum install -y openssh-server; "
                "fi; "
                "echo '%s' | sudo -S systemctl enable ssh 2>/dev/null || echo '%s' | sudo -S systemctl enable sshd 2>/dev/null || true; "
                "echo '%s' | sudo -S systemctl restart ssh 2>/dev/null || echo '%s' | sudo -S systemctl restart sshd 2>/dev/null || true"
                "\""
            ) % ((password,) * 8)

        spec = vim.vm.guest.ProcessManager.ProgramSpec(programPath=program, arguments=arguments)
        pid = process_manager.StartProgramInGuest(vm, guest_auth, spec)
        return VMResult(True, f"Préparation de l'accès distant lancée dans la VM (PID {pid}).")
    except Exception as exc:
        return VMResult(False, f"Préparation de l'accès distant échouée : {exc}")
    finally:
        if service_instance is not None:
            Disconnect(service_instance)


def fallback_ovftool(provider: Provider, request: VMRequest, source_urls: list[str] | None = None) -> VMResult:
    source_candidates = source_urls or _source_vi_urls(provider, request.template_name)
    destination_candidates = _destination_vi_urls(provider)
    direct_errors = []

    for source in source_candidates:
        for destination in destination_candidates:
            command = [
                "ovftool",
                "--acceptAllEulas",
                "--noSSLVerify",
                "--noImageFiles",
                f"--name={request.vm_name}",
                f"--datastore={request.datastore}",
                f"--net:{request.network}={request.network}",
                source,
                destination,
            ]
            result = _run_ovftool(command, provider)
            if result.success:
                return VMResult(True, f"VM '{request.vm_name}' créée avec ovftool.")
            direct_errors.append(_format_ovftool_attempt_error(source, destination, result.message, provider))

    export_result = _fallback_ovftool_export_import(provider, request, source_candidates, destination_candidates)
    if export_result.success:
        return export_result
    return VMResult(False, f"clone direct : {' | '.join(direct_errors)} export/import : {export_result.message}")


def _fallback_ovftool_export_import(
    provider: Provider,
    request: VMRequest,
    source_candidates: list[str],
    destination_candidates: list[str],
) -> VMResult:
    with tempfile.TemporaryDirectory(prefix="afpa-ovf-") as temp_dir:
        temp_path = Path(temp_dir)
        last_error = ""
        for source in source_candidates:
            export_command = [
                "ovftool",
                "--acceptAllEulas",
                "--noSSLVerify",
                "--noImageFiles",
                source,
                str(temp_path),
            ]
            export_result = _run_ovftool(export_command, provider)
            if not export_result.success:
                last_error = export_result.message
                continue

            ovf_files = sorted(temp_path.glob("*.ovf"))
            if not ovf_files:
                return VMResult(False, "export OVF terminé mais aucun fichier .ovf trouvé.")

            for destination in destination_candidates:
                import_command = [
                    "ovftool",
                    "--acceptAllEulas",
                    "--noSSLVerify",
                    "--noImageFiles",
                    f"--name={request.vm_name}",
                    f"--datastore={request.datastore}",
                    f"--net:{request.network}={request.network}",
                    str(ovf_files[0]),
                    destination,
                ]
                import_result = _run_ovftool(import_command, provider)
                if import_result.success:
                    return VMResult(True, f"VM '{request.vm_name}' exportée puis importée avec ovftool.")
                last_error = import_result.message
        return VMResult(False, last_error or "aucune source ovftool valide.")


def _run_ovftool(command: list[str], provider: Provider) -> VMResult:
    try:
        env = os.environ.copy()
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        completed = subprocess.run(command, capture_output=True, text=True, timeout=1800, check=False, env=env)
    except FileNotFoundError:
        return VMResult(False, "ovftool introuvable sur le serveur FastAPI.")
    except subprocess.TimeoutExpired:
        return VMResult(False, "ovftool a dépassé le délai maximum de 30 minutes.")

    output = (completed.stdout + "\n" + completed.stderr).strip()
    if completed.returncode == 0:
        return VMResult(True, "ovftool terminé.")
    return VMResult(False, f"ovftool a échoué avec le code {completed.returncode}. Logs : {_sanitize_ovftool_output(output, provider)}")


def _find_object(content, vim_type, name: str):
    view = content.viewManager.CreateContainerView(content.rootFolder, [vim_type], True)
    try:
        for item in view.view:
            if item.name == name:
                return item
    finally:
        view.Destroy()
    return None


def _first_object(content, vim_type):
    view = content.viewManager.CreateContainerView(content.rootFolder, [vim_type], True)
    try:
        return view.view[0] if view.view else None
    finally:
        view.Destroy()


def _first_resource_pool(content, vim):
    compute_resource = _first_object(content, vim.ComputeResource)
    if compute_resource is None:
        return None
    return compute_resource.resourcePool


def _wait_for_task(task, vim) -> VMResult:
    while task.info.state not in (vim.TaskInfo.State.success, vim.TaskInfo.State.error):
        time.sleep(1)
    if task.info.state == vim.TaskInfo.State.success:
        return VMResult(True, "Tâche ESXi terminée.")
    error = task.info.error
    message = error.msg if error and getattr(error, "msg", None) else str(error)
    return VMResult(False, f"CloneVM_Task a échoué : {message}")


def _iso_device_specs(datastore, network, request: VMRequest, vim):
    controller = vim.vm.device.VirtualLsiLogicController()
    controller.key = 1000
    controller.busNumber = 0
    controller.sharedBus = vim.vm.device.VirtualSCSIController.Sharing.noSharing

    controller_spec = vim.vm.device.VirtualDeviceSpec()
    controller_spec.operation = vim.vm.device.VirtualDeviceSpec.Operation.add
    controller_spec.device = controller

    ide_controller = vim.vm.device.VirtualIDEController()
    ide_controller.key = 200
    ide_controller.busNumber = 0

    ide_controller_spec = vim.vm.device.VirtualDeviceSpec()
    ide_controller_spec.operation = vim.vm.device.VirtualDeviceSpec.Operation.add
    ide_controller_spec.device = ide_controller

    disk = vim.vm.device.VirtualDisk()
    disk.key = 0
    disk.controllerKey = 1000
    disk.unitNumber = 0
    disk.capacityInKB = int(request.disk_gb or 20) * 1024 * 1024
    disk.backing = vim.vm.device.VirtualDisk.FlatVer2BackingInfo()
    disk.backing.fileName = f"[{request.datastore}]"
    disk.backing.diskMode = "persistent"
    disk.backing.thinProvisioned = True

    disk_spec = vim.vm.device.VirtualDeviceSpec()
    disk_spec.operation = vim.vm.device.VirtualDeviceSpec.Operation.add
    disk_spec.fileOperation = vim.vm.device.VirtualDeviceSpec.FileOperation.create
    disk_spec.device = disk

    nic = vim.vm.device.VirtualE1000()
    nic.key = 0
    nic.backing = vim.vm.device.VirtualEthernetCard.NetworkBackingInfo()
    nic.backing.network = network
    nic.backing.deviceName = request.network
    nic.connectable = vim.vm.device.VirtualDevice.ConnectInfo(
        startConnected=True,
        allowGuestControl=True,
        connected=True,
    )

    nic_spec = vim.vm.device.VirtualDeviceSpec()
    nic_spec.operation = vim.vm.device.VirtualDeviceSpec.Operation.add
    nic_spec.device = nic

    cdrom = vim.vm.device.VirtualCdrom()
    cdrom.key = 0
    cdrom.controllerKey = 200
    cdrom.unitNumber = 0
    cdrom.backing = vim.vm.device.VirtualCdrom.IsoBackingInfo()
    cdrom.backing.fileName = _normalize_iso_path(request.datastore, request.iso_path)
    cdrom.connectable = vim.vm.device.VirtualDevice.ConnectInfo(
        startConnected=True,
        allowGuestControl=True,
        connected=True,
    )

    cdrom_spec = vim.vm.device.VirtualDeviceSpec()
    cdrom_spec.operation = vim.vm.device.VirtualDeviceSpec.Operation.add
    cdrom_spec.device = cdrom

    return [controller_spec, ide_controller_spec, disk_spec, nic_spec, cdrom_spec]


def _normalize_iso_path(datastore_name: str, iso_path: str) -> str:
    clean_path = iso_path.strip()
    if clean_path.startswith("["):
        return clean_path
    return f"[{datastore_name}] {clean_path}"


def _attach_network(config_spec, template, network, network_name: str, vim) -> None:
    for device in template.config.hardware.device:
        if isinstance(device, vim.vm.device.VirtualEthernetCard):
            backing = vim.vm.device.VirtualEthernetCard.NetworkBackingInfo()
            backing.network = network
            backing.deviceName = network_name

            device.backing = backing
            device.connectable = vim.vm.device.VirtualDevice.ConnectInfo(
                startConnected=True,
                allowGuestControl=True,
                connected=True,
            )

            device_spec = vim.vm.device.VirtualDeviceSpec()
            device_spec.operation = vim.vm.device.VirtualDeviceSpec.Operation.edit
            device_spec.device = device
            config_spec.deviceChange = [device_spec]
            return


def _attach_guestinfo(config_spec, request: VMRequest) -> None:
    options = []
    for key, value in {
        "guestinfo.afpa.ip": request.ip_address,
        "guestinfo.afpa.gateway": request.gateway,
        "guestinfo.afpa.dns": request.dns,
    }.items():
        if value:
            options.append({"key": key, "value": value})
    if request.os_type == "linux" and request.username and request.password:
        options.extend(_cloud_init_guestinfo_options(request))
    if not options:
        return

    from pyVmomi import vim

    config_spec.extraConfig = [vim.option.OptionValue(key=item["key"], value=item["value"]) for item in options]


def _cloud_init_guestinfo_options(request: VMRequest) -> list[dict[str, str]]:
    user_data = f"""#cloud-config
ssh_pwauth: true
disable_root: false
users:
  - name: {request.username}
    sudo: ALL=(ALL) NOPASSWD:ALL
    shell: /bin/bash
    lock_passwd: false
chpasswd:
  expire: false
  users:
    - name: {request.username}
      password: {request.password}
      type: text
packages:
  - openssh-server
  - open-vm-tools
runcmd:
  - systemctl enable ssh || systemctl enable sshd
  - systemctl restart ssh || systemctl restart sshd
  - systemctl enable open-vm-tools || true
  - systemctl restart open-vm-tools || true
"""
    meta_data = f"""instance-id: {request.vm_name}
local-hostname: {request.vm_name}
"""
    return [
        {"key": "guestinfo.userdata", "value": base64.b64encode(user_data.encode()).decode()},
        {"key": "guestinfo.userdata.encoding", "value": "base64"},
        {"key": "guestinfo.metadata", "value": base64.b64encode(meta_data.encode()).decode()},
        {"key": "guestinfo.metadata.encoding", "value": "base64"},
    ]


def _source_vi_urls(provider: Provider, vm_name: str, vm_object=None) -> list[str]:
    encoded_vm_name = quote(vm_name, safe="")
    candidates = [f"{_vi_root_url(provider)}{encoded_vm_name}"]

    inventory_path = _inventory_path(vm_object)
    if inventory_path and inventory_path[:2] != ["ha-datacenter", "vm"]:
        candidates.append(f"{_vi_base_url(provider)}/{_quote_vi_path(inventory_path)}")

    if provider.datacenter and provider.datacenter != "ha-datacenter":
        candidates.append(f"{_vi_base_url(provider)}/{quote(provider.datacenter, safe='')}/vm/{encoded_vm_name}")
    return _dedupe(candidates)


def _destination_vi_urls(provider: Provider) -> list[str]:
    return [_vi_root_url(provider)]


def _inventory_path(vm_object) -> list[str]:
    if vm_object is None:
        return []

    parts = []
    current = vm_object
    while current is not None:
        name = getattr(current, "name", None)
        parent = getattr(current, "parent", None)
        if name and parent is not None:
            parts.append(name)
        current = parent
    parts.reverse()
    return parts


def _quote_vi_path(parts: list[str]) -> str:
    return "/".join(quote(part, safe="") for part in parts)


def _dedupe(values: list[str]) -> list[str]:
    seen = set()
    result = []
    for value in values:
        if value in seen:
            continue
        seen.add(value)
        result.append(value)
    return result


def _format_ovftool_attempt_error(source: str, destination: str, message: str, provider: Provider) -> str:
    sanitized_source = _sanitize_ovftool_output(source, provider)
    sanitized_destination = _sanitize_ovftool_output(destination, provider)
    return f"{sanitized_source} -> {sanitized_destination} : {message}"


def _vi_root_url(provider: Provider) -> str:
    return f"{_vi_base_url(provider)}/"


def _vi_base_url(provider: Provider) -> str:
    user = quote(provider.username, safe="")
    password = quote(provider.password, safe="")
    host = _host_with_port(provider)
    return f"vi://{user}:{password}@{host}"


def _host_with_port(provider: Provider) -> str:
    host = provider.host.strip()
    if ":" in host:
        return host
    if provider.port == 443:
        return host
    return f"{host}:{provider.port}"


def _sanitize_ovftool_output(output: str, provider: Provider) -> str:
    sanitized = output.replace(provider.password, "********")
    sanitized = sanitized.replace(quote(provider.password, safe=""), "********")
    return sanitized
