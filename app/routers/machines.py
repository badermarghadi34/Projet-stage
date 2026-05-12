from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.domain import Provider, ProviderStatus, ProviderType
from app.models.lab import Lab
from app.models.machine import AccessType, CreationMode, Machine, OSType
from app.routers.auth import require_trainer
from app.services.vm_service import (
    convert_machine_to_template,
    create_vm,
    delete_machine_from_provider_and_db,
    power_machine,
    prepare_machine_access,
    sync_remote_access,
    update_machine_metadata,
)
from app.services.proxmox_vm import upload_iso

router = APIRouter(prefix="/trainer/labs/{lab_id}/machines", tags=["machines"])
templates = Jinja2Templates(directory="app/templates")
OS_VARIANTS = {
    "linux": ["Debian 11", "Debian 12", "Debian 13", "Ubuntu 22.04", "Ubuntu 24.04", "Ubuntu"],
    "windows": ["Windows Server 2025", "Windows Server 2022", "Windows Server 2019", "Windows 11", "Windows 10", "Windows 7"],
}


@router.get("/new", response_class=HTMLResponse)
def new_machine_form(lab_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    lab = db.get(Lab, lab_id)
    if lab is None:
        request.session["flash_error"] = "Lab introuvable."
        return RedirectResponse(url="/trainer/labs", status_code=303)
    providers = _connected_vm_providers(db)
    return templates.TemplateResponse(
        "machines/form.html",
        {
            "request": request,
            "lab": lab,
            "machine": None,
            "providers": providers,
            "os_types": [item.value for item in OSType],
            "os_variants": OS_VARIANTS,
            "access_types": [item.value for item in AccessType],
            "creation_modes": [item.value for item in CreationMode],
            "error": None,
        },
    )


@router.post("", response_class=HTMLResponse)
def create_machine(
    lab_id: int,
    request: Request,
    name: str = Form(...),
    provider_id: int = Form(...),
    creation_mode: CreationMode = Form(...),
    template_name: str | None = Form(None),
    iso_path: str | None = Form(None),
    iso_upload_storage: str | None = Form(None),
    iso_file: UploadFile | None = File(None),
    disk_gb: int | None = Form(None),
    is_template_candidate: str | None = Form(None),
    cpu: int = Form(...),
    ram_mb: int = Form(...),
    datastore: str = Form(...),
    network: str = Form(...),
    ip_address: str | None = Form(None),
    gateway: str | None = Form(None),
    dns: str | None = Form(None),
    os_type: OSType = Form(...),
    os_variant: str | None = Form(None),
    access_type: AccessType = Form(...),
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect

    lab = db.get(Lab, lab_id)
    provider = db.get(Provider, provider_id)
    if lab is None:
        request.session["flash_error"] = "Lab introuvable."
        return RedirectResponse(url="/trainer/labs", status_code=303)
    if provider is None:
        request.session["flash_error"] = "Provider introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab.id}/machines/new", status_code=303)
    if provider.type not in (ProviderType.esxi, ProviderType.proxmox) or provider.last_status != ProviderStatus.success:
        request.session["flash_error"] = "Sélectionnez un provider connecté avant de créer une VM."
        return RedirectResponse(url=f"/trainer/labs/{lab.id}/machines/new", status_code=303)
    if os_type == OSType.windows and not _valid_windows_password(password):
        request.session["flash_error"] = _windows_password_message()
        return RedirectResponse(url=f"/trainer/labs/{lab.id}/machines/new", status_code=303)
    duplicate = _find_machine_by_ip(db, ip_address)
    if duplicate is not None:
        request.session["flash_error"] = f"IP déjà utilisée par {duplicate.name}. Choisissez une autre IP."
        return RedirectResponse(url=f"/trainer/labs/{lab.id}/machines/new", status_code=303)
    if creation_mode == CreationMode.template and not (template_name or "").strip():
        request.session["flash_error"] = "Le nom du template est obligatoire pour créer depuis template."
        return RedirectResponse(url=f"/trainer/labs/{lab.id}/machines/new", status_code=303)
    uploaded_iso_path = None
    if provider.type == ProviderType.proxmox and creation_mode == CreationMode.iso and iso_file and iso_file.filename:
        upload_result = upload_iso(
            provider,
            storage=(iso_upload_storage or "local").strip() or "local",
            fileobj=iso_file.file,
            filename=iso_file.filename,
        )
        if not upload_result.success:
            request.session["flash_error"] = f"Upload ISO Proxmox échoué : {upload_result.message}"
            return RedirectResponse(url=f"/trainer/labs/{lab.id}/machines/new", status_code=303)
        uploaded_iso_path = upload_result.message

    if creation_mode == CreationMode.iso and not (uploaded_iso_path or iso_path or "").strip():
        request.session["flash_error"] = "Le chemin ISO est obligatoire pour créer depuis ISO."
        return RedirectResponse(url=f"/trainer/labs/{lab.id}/machines/new", status_code=303)

    machine = Machine(
        name=name.strip(),
        lab_id=lab.id,
        provider_id=provider.id,
        creation_mode=creation_mode.value,
        template_name=(template_name or "").strip() or None,
        iso_path=uploaded_iso_path or (iso_path or "").strip() or None,
        disk_gb=disk_gb or 20,
        is_template_candidate=1 if is_template_candidate else 0,
        cpu=cpu,
        ram_mb=ram_mb,
        datastore=datastore.strip(),
        network=network.strip(),
        ip_address=(ip_address or "").strip() or None,
        gateway=(gateway or "").strip() or None,
        dns=(dns or "").strip() or None,
        os_type=os_type,
        os_variant=_clean_os_variant(os_type, os_variant),
        access_type=access_type,
        username=username.strip(),
        password=password,
    )
    machine = create_vm(db, machine, provider)
    if machine.status.value == "error" and machine.last_error:
        request.session["flash_error"] = f"VM enregistrée mais création en erreur : {machine.last_error}"
    elif machine.last_error:
        request.session["flash_message"] = machine.last_error
    elif machine.creation_mode == CreationMode.iso.value and machine.is_template_candidate:
        request.session["flash_message"] = "VM créée depuis ISO. Installez l'OS, éteignez la VM, puis convertissez-la en template depuis le site."
    else:
        request.session["flash_message"] = f"VM créée depuis {provider.type.value.upper()}."
    return RedirectResponse(url=f"/trainer/labs/{lab.id}", status_code=303)


@router.get("/{machine_id}/edit", response_class=HTMLResponse)
def edit_machine_form(
    lab_id: int,
    machine_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    lab = db.get(Lab, lab_id)
    machine = db.get(Machine, machine_id)
    if lab is None:
        request.session["flash_error"] = "Lab introuvable."
        return RedirectResponse(url="/trainer/labs", status_code=303)
    if machine is None or machine.lab_id != lab.id:
        request.session["flash_error"] = "Machine introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab.id}", status_code=303)
    providers = _connected_vm_providers(db)
    return templates.TemplateResponse(
        "machines/edit.html",
        {
            "request": request,
            "lab": lab,
            "machine": machine,
            "providers": providers,
            "os_types": [item.value for item in OSType],
            "os_variants": OS_VARIANTS,
            "access_types": [item.value for item in AccessType],
            "error": None,
        },
    )


@router.post("/{machine_id}/edit", response_class=HTMLResponse)
def update_machine(
    lab_id: int,
    machine_id: int,
    request: Request,
    ip_address: str | None = Form(None),
    gateway: str | None = Form(None),
    dns: str | None = Form(None),
    os_type: OSType = Form(...),
    os_variant: str | None = Form(None),
    access_type: AccessType = Form(...),
    username: str = Form(...),
    password: str | None = Form(None),
    is_template_candidate: str | None = Form(None),
    db: Session = Depends(get_db),
) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    machine = db.get(Machine, machine_id)
    if machine is None or machine.lab_id != lab_id:
        request.session["flash_error"] = "Machine introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)
    if os_type == OSType.windows and (password or "").strip() and not _valid_windows_password(password):
        request.session["flash_error"] = _windows_password_message()
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)
    duplicate = _find_machine_by_ip(db, ip_address, exclude_machine_id=machine.id)
    if duplicate is not None:
        request.session["flash_error"] = f"IP déjà utilisée par {duplicate.name}. Choisissez une autre IP."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)
    update_machine_metadata(
        db,
        machine,
        ip_address=(ip_address or "").strip() or None,
        gateway=(gateway or "").strip() or None,
        dns=(dns or "").strip() or None,
        os_type=os_type,
        os_variant=_clean_os_variant(os_type, os_variant),
        access_type=access_type,
        username=username.strip(),
        password=(password or "").strip() or None,
        is_template_candidate=bool(is_template_candidate),
    )
    request.session["flash_message"] = "VM modifiée."
    return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)


def _clean_os_variant(os_type: OSType, os_variant: str | None) -> str | None:
    value = (os_variant or "").strip()
    if value in OS_VARIANTS[os_type.value]:
        return value
    return OS_VARIANTS[os_type.value][0]


def _find_machine_by_ip(db: Session, ip_address: str | None, exclude_machine_id: int | None = None) -> Machine | None:
    normalized = _normalize_ip(ip_address)
    if not normalized:
        return None
    machines = db.scalars(select(Machine).where(Machine.ip_address.is_not(None))).all()
    for machine in machines:
        if exclude_machine_id is not None and machine.id == exclude_machine_id:
            continue
        if _normalize_ip(machine.ip_address) == normalized:
            return machine
    return None


def _normalize_ip(ip_address: str | None) -> str:
    return (ip_address or "").strip().split("/", 1)[0]


def _valid_windows_password(password: str | None) -> bool:
    value = password or ""
    return (
        len(value) >= 8
        and any(character.islower() for character in value)
        and any(character.isupper() for character in value)
        and any(character.isdigit() for character in value)
        and any(not character.isalnum() for character in value)
    )


def _windows_password_message() -> str:
    return "Mot de passe Windows trop faible : utilisez au moins 8 caractères avec majuscule, minuscule, chiffre et symbole. Exemple : Afpa1234!"


def _connected_vm_providers(db: Session) -> list[Provider]:
    return list(
        db.scalars(
            select(Provider)
            .where(
                Provider.type.in_([ProviderType.esxi, ProviderType.proxmox]),
                Provider.last_status == ProviderStatus.success,
            )
            .order_by(Provider.name)
        ).all()
    )


@router.post("/{machine_id}/delete")
def delete_machine(
    lab_id: int,
    machine_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    machine = db.get(Machine, machine_id)
    if machine is None or machine.lab_id != lab_id:
        request.session["flash_error"] = "Machine introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)

    provider = db.get(Provider, machine.provider_id)
    if provider is None:
        request.session["flash_error"] = "Provider introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)
    success, message = delete_machine_from_provider_and_db(db, machine, provider)
    if success:
        request.session["flash_message"] = message
    else:
        request.session["flash_error"] = message
    return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)


@router.post("/{machine_id}/power/{action}")
def change_machine_power(
    lab_id: int,
    machine_id: int,
    action: str,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    if action not in {"start", "stop"}:
        request.session["flash_error"] = "Action d'alimentation inconnue."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)

    machine = db.get(Machine, machine_id)
    if machine is None or machine.lab_id != lab_id:
        request.session["flash_error"] = "Machine introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)
    provider = db.get(Provider, machine.provider_id)
    if provider is None:
        request.session["flash_error"] = "Provider introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)

    success, message = power_machine(db, machine, provider, action)
    if success:
        request.session["flash_message"] = message
    else:
        request.session["flash_error"] = message
    return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)


@router.post("/{machine_id}/sync-guacamole")
def sync_machine_guacamole(
    lab_id: int,
    machine_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    machine = db.get(Machine, machine_id)
    if machine is None or machine.lab_id != lab_id:
        request.session["flash_error"] = "Machine introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)
    if not machine.ip_address:
        request.session["flash_error"] = "Impossible de synchroniser Guacamole : IP manquante sur la VM."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)

    remote_access = sync_remote_access(db, machine)
    if remote_access and remote_access.guacamole_connection_id:
        request.session["flash_message"] = "Connexion Guacamole synchronisée."
    else:
        request.session["flash_error"] = machine.last_error or "Connexion Guacamole non créée."
    return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)


@router.post("/{machine_id}/prepare-access")
def prepare_machine_remote_access(
    lab_id: int,
    machine_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    machine = db.get(Machine, machine_id)
    if machine is None or machine.lab_id != lab_id:
        request.session["flash_error"] = "Machine introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)
    provider = db.get(Provider, machine.provider_id)
    if provider is None:
        request.session["flash_error"] = "Provider introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)
    success, message = prepare_machine_access(db, machine, provider)
    if success:
        request.session["flash_message"] = message
    else:
        request.session["flash_error"] = message
    return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)


@router.post("/{machine_id}/mark-template")
def mark_machine_template(
    lab_id: int,
    machine_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect

    machine = db.get(Machine, machine_id)
    if machine is None or machine.lab_id != lab_id:
        request.session["flash_error"] = "Machine introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)
    provider = db.get(Provider, machine.provider_id)
    if provider is None:
        request.session["flash_error"] = "Provider introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)

    machine = convert_machine_to_template(db, machine, provider)
    if machine.last_error:
        request.session["flash_error"] = machine.last_error
    else:
        request.session["flash_message"] = f"{machine.name} est maintenant un template ESXi."
    return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)
