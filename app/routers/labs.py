from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.ansible import LabApplication
from app.models.lab import Lab
from app.models.domain import Provider
from app.models.machine import Machine
from app.models.user import LabUser, User, UserRole
from app.routers.auth import require_trainer
from app.routers.providers import pop_flash
from app.services.ansible_deploy import deploy_lab_applications
from app.services.vm_service import get_lab_vms

router = APIRouter(prefix="/trainer/labs", tags=["labs"])
templates = Jinja2Templates(directory="app/templates")


@router.get("", response_class=HTMLResponse)
def list_labs(request: Request, db: Session = Depends(get_db)) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    labs = db.scalars(select(Lab).order_by(Lab.created_at.desc())).all()
    return templates.TemplateResponse("labs/list.html", {"request": request, "labs": labs, **pop_flash(request)})


@router.get("/new", response_class=HTMLResponse)
def new_lab_form(request: Request) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    return templates.TemplateResponse("labs/form.html", {"request": request, "error": None})


@router.post("", response_class=HTMLResponse)
def create_lab(
    request: Request,
    name: str = Form(...),
    description: str | None = Form(None),
    db: Session = Depends(get_db),
) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect

    lab = Lab(
        name=name.strip(),
        description=(description or "").strip() or None,
        owner_id=request.session.get("trainer_username", "trainer"),
    )
    db.add(lab)
    db.flush()
    students = db.scalars(select(User).where(User.role == UserRole.student)).all()
    for student in students:
        db.add(LabUser(lab_id=lab.id, user_id=student.id))
    db.commit()
    db.refresh(lab)
    request.session["flash_message"] = "Lab créé."
    return RedirectResponse(url=f"/trainer/labs/{lab.id}", status_code=303)


@router.get("/{lab_id}", response_class=HTMLResponse)
def lab_detail(lab_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    lab = db.get(Lab, lab_id)
    if lab is None:
        request.session["flash_error"] = "Lab introuvable."
        return RedirectResponse(url="/trainer/labs", status_code=303)
    machines = get_lab_vms(db, lab.id)
    providers_by_id = {
        provider.id: provider
        for provider in db.scalars(
            select(Provider).where(Provider.id.in_({machine.provider_id for machine in machines}))
        ).all()
    } if machines else {}
    students = db.scalars(select(User).where(User.role == UserRole.student).order_by(User.username)).all()
    assigned_student_ids = {
        item.user_id for item in db.scalars(select(LabUser).where(LabUser.lab_id == lab.id)).all()
    }
    applications = db.scalars(
        select(LabApplication).where(LabApplication.lab_id == lab.id).order_by(LabApplication.os_family, LabApplication.name)
    ).all()
    machines_by_id = {machine.id: machine for machine in machines}
    return templates.TemplateResponse(
        "labs/detail.html",
        {
            "request": request,
            "lab": lab,
            "machines": machines,
            "providers_by_id": providers_by_id,
            "students": students,
            "assigned_student_ids": assigned_student_ids,
            "applications": applications,
            "machines_by_id": machines_by_id,
            **pop_flash(request),
        },
    )


@router.post("/{lab_id}/applications")
def add_lab_application(
    lab_id: int,
    request: Request,
    name: str = Form(...),
    os_family: str = Form("all"),
    target_machine_id: int = Form(0),
    package_name: str = Form(...),
    install_method: str = Form("package"),
    notes: str | None = Form(None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    lab = db.get(Lab, lab_id)
    if lab is None:
        request.session["flash_error"] = "Lab introuvable."
        return RedirectResponse(url="/trainer/labs", status_code=303)

    clean_name = name.strip()
    clean_package = package_name.strip()
    clean_os_family = os_family if os_family in {"all", "linux", "windows"} else "all"
    clean_method = install_method if install_method in {"package", "apt", "chocolatey", "winget", "role", "command"} else "package"
    clean_target_machine_id = target_machine_id if target_machine_id > 0 else None
    if clean_target_machine_id is not None:
        target_machine = db.get(Machine, clean_target_machine_id)
        if target_machine is None or target_machine.lab_id != lab.id:
            request.session["flash_error"] = "Machine cible introuvable dans ce lab."
            return RedirectResponse(url=f"/trainer/labs/{lab.id}", status_code=303)
    if not clean_name or not clean_package:
        request.session["flash_error"] = "Nom et paquet/commande Ansible sont obligatoires."
        return RedirectResponse(url=f"/trainer/labs/{lab.id}", status_code=303)

    db.add(
        LabApplication(
            lab_id=lab.id,
            target_machine_id=clean_target_machine_id,
            name=clean_name,
            os_family=clean_os_family,
            package_name=clean_package,
            install_method=clean_method,
            notes=(notes or "").strip() or None,
        )
    )
    db.commit()
    request.session["flash_message"] = "Application ajoutée au lab."
    return RedirectResponse(url=f"/trainer/labs/{lab.id}", status_code=303)


@router.post("/{lab_id}/applications/{application_id}/delete")
def delete_lab_application(
    lab_id: int,
    application_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    application = db.get(LabApplication, application_id)
    if application is None or application.lab_id != lab_id:
        request.session["flash_error"] = "Application introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)
    db.delete(application)
    db.commit()
    request.session["flash_message"] = "Application retirée du lab."
    return RedirectResponse(url=f"/trainer/labs/{lab_id}", status_code=303)


@router.post("/{lab_id}/ansible/deploy")
def deploy_ansible_applications(
    lab_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    lab = db.get(Lab, lab_id)
    if lab is None:
        request.session["flash_error"] = "Lab introuvable."
        return RedirectResponse(url="/trainer/labs", status_code=303)

    result = deploy_lab_applications(db, lab.id)
    if result.success:
        request.session["flash_message"] = f"Déploiement Ansible terminé :\n{result.message}"
    else:
        request.session["flash_error"] = f"Déploiement Ansible incomplet :\n{result.message}"
    return RedirectResponse(url=f"/trainer/labs/{lab.id}", status_code=303)


@router.post("/{lab_id}/students")
def assign_student(
    lab_id: int,
    request: Request,
    user_id: int = Form(...),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    lab = db.get(Lab, lab_id)
    student = db.get(User, user_id)
    if lab is None:
        request.session["flash_error"] = "Lab introuvable."
        return RedirectResponse(url="/trainer/labs", status_code=303)
    if student is None or student.role != UserRole.student:
        request.session["flash_error"] = "Stagiaire introuvable."
        return RedirectResponse(url=f"/trainer/labs/{lab.id}", status_code=303)
    existing = db.scalar(select(LabUser).where(LabUser.lab_id == lab.id, LabUser.user_id == student.id))
    if existing is None:
        db.add(LabUser(lab_id=lab.id, user_id=student.id))
        db.commit()
    request.session["flash_message"] = "Stagiaire assigné au lab."
    return RedirectResponse(url=f"/trainer/labs/{lab.id}", status_code=303)


@router.post("/{lab_id}/delete")
def delete_lab(lab_id: int, request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    lab = db.get(Lab, lab_id)
    if lab is None:
        request.session["flash_error"] = "Lab introuvable."
    else:
        db.delete(lab)
        db.commit()
        request.session["flash_message"] = "Lab supprimé."
    return RedirectResponse(url="/trainer/labs", status_code=303)
