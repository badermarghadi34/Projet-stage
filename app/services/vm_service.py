from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.domain import Provider, ProviderType
from app.models.machine import CreationMode, Machine, MachineStatus
from app.models.remote_access import RemoteAccess, RemoteProtocol
from app.services.guacamole import GuacamoleClient
from app.services.esxi_vm import (
    VMRequest,
    clone_template,
    create_vm_basic,
    destroy_vm,
    mark_vm_as_template,
    power_off_vm,
    power_on_vm,
    prepare_guest_remote_access,
)
from app.services import proxmox_vm


def get_lab_vms(db: Session, lab_id: int) -> list[Machine]:
    return list(db.scalars(select(Machine).where(Machine.lab_id == lab_id).order_by(Machine.created_at.desc())).all())


def create_vm(db: Session, machine: Machine, provider: Provider) -> Machine:
    machine.status = MachineStatus.creating
    machine.last_error = None
    db.add(machine)
    db.commit()
    db.refresh(machine)

    if provider.type not in (ProviderType.esxi, ProviderType.proxmox):
        machine.status = MachineStatus.error
        machine.last_error = "Création VM disponible uniquement pour ESXi et Proxmox."
        db.commit()
        db.refresh(machine)
        return machine

    request = VMRequest(
        vm_name=machine.name,
        template_name=machine.template_name or "",
        datastore=machine.datastore or "",
        network=machine.network or "",
        cpu=machine.cpu or 1,
        ram_mb=machine.ram_mb or 1024,
        disk_gb=machine.disk_gb or 20,
        iso_path=machine.iso_path or "",
        ip_address=machine.ip_address,
        gateway=machine.gateway,
        dns=machine.dns,
        os_type=machine.os_type.value,
        access_type=machine.access_type.value,
        username=machine.username,
        password=machine.password,
    )
    if provider.type == ProviderType.proxmox:
        if machine.creation_mode == CreationMode.iso.value:
            result = proxmox_vm.create_vm_from_iso(provider=provider, request=request)
        else:
            result = proxmox_vm.clone_template(provider=provider, request=request)
    elif machine.creation_mode == CreationMode.iso.value:
        result = create_vm_basic(provider=provider, request=request)
    else:
        result = clone_template(provider=provider, request=request)

    machine.status = MachineStatus.running if result.success else MachineStatus.error
    machine.last_error = None if result.success else result.message
    if result.success and provider.type == ProviderType.proxmox:
        machine.last_error = _extract_proxmox_vmid(result.message)
    db.commit()
    db.refresh(machine)
    if result.success:
        sync_remote_access(db, machine)
        if machine.last_error:
            machine.last_error = f"VM créée, mais connexion Guacamole non créée : {machine.last_error}"
            db.commit()
            db.refresh(machine)
    return machine


def convert_machine_to_template(db: Session, machine: Machine, provider: Provider) -> Machine:
    if provider.type not in (ProviderType.esxi, ProviderType.proxmox):
        machine.status = MachineStatus.error
        machine.last_error = "Conversion template disponible uniquement pour ESXi et Proxmox."
        db.commit()
        db.refresh(machine)
        return machine

    if provider.type == ProviderType.proxmox:
        proxmox_identifier = machine.last_error if machine.last_error and machine.last_error.isdigit() else machine.name
        result = proxmox_vm.mark_vm_as_template(provider, proxmox_identifier)
    else:
        result = mark_vm_as_template(provider, machine.name)
    if result.success:
        machine.is_template = 1
        machine.is_template_candidate = 0
        machine.status = MachineStatus.running
        machine.last_error = None
    else:
        machine.status = MachineStatus.error
        machine.last_error = result.message
    db.commit()
    db.refresh(machine)
    return machine


def _extract_proxmox_vmid(message: str) -> str | None:
    marker = "VMID "
    if marker not in message:
        return None
    value = message.split(marker, 1)[1].split(")", 1)[0].strip()
    return value if value.isdigit() else None


def update_machine_metadata(
    db: Session,
    machine: Machine,
    *,
    ip_address: str | None,
    gateway: str | None,
    dns: str | None,
    os_type,
    os_variant: str | None,
    access_type,
    username: str,
    password: str | None,
    is_template_candidate: bool,
) -> Machine:
    machine.ip_address = ip_address
    machine.gateway = gateway
    machine.dns = dns
    machine.os_type = os_type
    machine.os_variant = os_variant
    machine.access_type = access_type
    machine.username = username
    if password:
        machine.password = password
    machine.is_template_candidate = 1 if is_template_candidate else 0
    if machine.is_template:
        machine.is_template_candidate = 0
    db.commit()
    db.refresh(machine)
    sync_remote_access(db, machine)
    return machine


def delete_machine_record(db: Session, machine: Machine) -> None:
    db.delete(machine)
    db.commit()


def delete_machine_from_provider_and_db(db: Session, machine: Machine, provider: Provider) -> tuple[bool, str]:
    if provider.type == ProviderType.proxmox:
        proxmox_identifier = machine.last_error if machine.last_error and machine.last_error.isdigit() else machine.name
        result = proxmox_vm.destroy_vm(provider, proxmox_identifier)
        if not result.success:
            if "introuvable" in result.message.lower():
                _delete_machine_local_records(db, machine)
                return True, "VM absente sur Proxmox, entrée supprimée du site."
            machine.status = MachineStatus.error
            machine.last_error = result.message
            db.commit()
            return False, result.message
        _delete_machine_local_records(db, machine)
        return True, result.message

    result = destroy_vm(provider, machine.name)
    if not result.success:
        if result.message.startswith("VM ESXi introuvable"):
            _delete_machine_local_records(db, machine)
            return True, "VM absente sur ESXi, entrée supprimée du site."
        machine.status = MachineStatus.error
        machine.last_error = result.message
        db.commit()
        return False, result.message
    _delete_machine_local_records(db, machine)
    return True, result.message


def power_machine(db: Session, machine: Machine, provider: Provider, action: str) -> tuple[bool, str]:
    if machine.is_template:
        return False, "Action refusée : cette machine est un template."
    if provider.type not in (ProviderType.esxi, ProviderType.proxmox):
        return False, "Allumage/extinction disponible uniquement pour ESXi et Proxmox."

    if provider.type == ProviderType.proxmox:
        identifier = machine.last_error if machine.last_error and machine.last_error.isdigit() else machine.name
        result = proxmox_vm.power_on_vm(provider, identifier) if action == "start" else proxmox_vm.power_off_vm(provider, identifier)
    else:
        result = power_on_vm(provider, machine.name) if action == "start" else power_off_vm(provider, machine.name)

    if result.success:
        machine.status = MachineStatus.running if action == "start" else MachineStatus.stopped
        machine.last_error = None
        db.commit()
        db.refresh(machine)
        if action == "start" and machine.ip_address:
            sync_remote_access(db, machine)
        return True, result.message

    machine.last_error = result.message
    db.commit()
    return False, result.message


def _delete_machine_local_records(db: Session, machine: Machine) -> None:
    remote_access = db.scalar(select(RemoteAccess).where(RemoteAccess.machine_id == machine.id))
    if remote_access and remote_access.guacamole_connection_id:
        GuacamoleClient().delete_connection(remote_access.guacamole_connection_id)
    db.delete(machine)
    db.commit()


def prepare_machine_access(db: Session, machine: Machine, provider: Provider) -> tuple[bool, str]:
    if provider.type == ProviderType.proxmox:
        sync_remote_access(db, machine)
        if machine.last_error:
            return False, f"Guacamole : {machine.last_error}"
        return True, "Accès Proxmox prêt côté OPENLABS. Vérifiez que SSH/RDP répond dans la VM."

    result = prepare_guest_remote_access(
        provider,
        vm_name=machine.name,
        os_type=machine.os_type.value,
        username=machine.username,
        password=machine.password,
    )
    if result.success:
        sync_remote_access(db, machine)
        if machine.last_error:
            return False, f"{result.message} Guacamole : {machine.last_error}"
    else:
        machine.last_error = result.message
        db.commit()
    return result.success, result.message


def sync_remote_access(db: Session, machine: Machine) -> RemoteAccess | None:
    if not machine.ip_address or machine.is_template:
        return None

    protocol = RemoteProtocol.rdp if machine.os_type.value == "windows" else RemoteProtocol.ssh
    port = 3389 if protocol == RemoteProtocol.rdp else 22
    hostname = _remote_hostname(machine.ip_address)
    connection_name = _remote_connection_name(machine)
    remote_access = db.scalar(select(RemoteAccess).where(RemoteAccess.machine_id == machine.id))
    if remote_access is None:
        remote_access = RemoteAccess(
            machine_id=machine.id,
            protocol=protocol,
            port=port,
            username=machine.username,
            password=machine.password,
        )
        db.add(remote_access)
        db.flush()
    else:
        remote_access.protocol = protocol
        remote_access.port = port
        remote_access.username = machine.username
        remote_access.password = machine.password

    client = GuacamoleClient()
    if remote_access.guacamole_connection_id:
        result = client.update_connection(
            connection_id=remote_access.guacamole_connection_id,
            name=connection_name,
            protocol=protocol.value,
            hostname=hostname,
            port=port,
            username=machine.username,
            password=machine.password,
        )
    else:
        result = client.create_connection(
            name=connection_name,
            protocol=protocol.value,
            hostname=hostname,
            port=port,
            username=machine.username,
            password=machine.password,
        )
    if result.success and result.connection_id:
        remote_access.guacamole_connection_id = result.connection_id
        machine.last_error = None
    elif not result.success:
        machine.last_error = result.message

    db.commit()
    db.refresh(remote_access)
    return remote_access


def _remote_hostname(ip_address: str) -> str:
    return (ip_address or "").strip().split("/", 1)[0]


def _remote_connection_name(machine: Machine) -> str:
    return f"{machine.name}-{machine.id}"
