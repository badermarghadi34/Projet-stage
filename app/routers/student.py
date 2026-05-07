from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.ansible import LabApplication
from app.models.lab import Lab
from app.models.machine import Machine
from app.models.remote_access import RemoteAccess
from app.models.user import LabUser
from app.routers.auth import require_student
from app.services.guacamole import GuacamoleClient

router = APIRouter(prefix="/student", tags=["student"])
templates = Jinja2Templates(directory="app/templates")


def _student_id(request: Request) -> int:
    return int(request.session["user_id"])


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(request: Request, db: Session = Depends(get_db)) -> Response:
    redirect = require_student(request)
    if redirect:
        return redirect
    labs = _student_labs(db, _student_id(request))
    return templates.TemplateResponse("student/dashboard.html", {"request": request, "labs": labs})


@router.get("/labs", response_class=HTMLResponse)
def labs(request: Request, db: Session = Depends(get_db)) -> Response:
    redirect = require_student(request)
    if redirect:
        return redirect
    labs = _student_labs(db, _student_id(request))
    return templates.TemplateResponse("student/labs.html", {"request": request, "labs": labs})


@router.get("/lab/{lab_id}", response_class=HTMLResponse)
def lab_detail(lab_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    redirect = require_student(request)
    if redirect:
        return redirect
    if not _student_has_lab(db, _student_id(request), lab_id):
        return RedirectResponse(url="/student/labs", status_code=303)
    lab = db.get(Lab, lab_id)
    machines = db.scalars(select(Machine).where(Machine.lab_id == lab_id).order_by(Machine.name)).all()
    remote_accesses = {
        item.machine_id: item for item in db.scalars(select(RemoteAccess).where(RemoteAccess.machine_id.in_([m.id for m in machines]))).all()
    } if machines else {}
    applications = db.scalars(
        select(LabApplication).where(LabApplication.lab_id == lab_id).order_by(LabApplication.os_family, LabApplication.name)
    ).all()
    return templates.TemplateResponse(
        "student/lab_detail.html",
        {
            "request": request,
            "lab": lab,
            "machines": machines,
            "remote_accesses": remote_accesses,
            "applications": applications,
        },
    )


@router.get("/machine/{machine_id}/console")
def open_console(machine_id: int, request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    redirect = require_student(request)
    if redirect:
        return redirect
    machine = db.get(Machine, machine_id)
    if machine is None or not _student_has_lab(db, _student_id(request), machine.lab_id):
        return RedirectResponse(url="/student/labs", status_code=303)
    remote_access = db.scalar(select(RemoteAccess).where(RemoteAccess.machine_id == machine.id))
    if remote_access is None or not remote_access.guacamole_connection_id:
        return RedirectResponse(url=f"/student/machine/{machine.id}/console-page", status_code=303)
    result = GuacamoleClient().authenticated_connection_url(remote_access.guacamole_connection_id)
    if not result.success:
        return RedirectResponse(url=f"/student/machine/{machine.id}/console-page", status_code=303)
    return RedirectResponse(url=result.message, status_code=303)


@router.get("/machine/{machine_id}/console-frame")
def console_frame(machine_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    redirect = require_student(request)
    if redirect:
        return redirect
    machine = db.get(Machine, machine_id)
    if machine is None or not _student_has_lab(db, _student_id(request), machine.lab_id):
        return PlainTextResponse("Machine introuvable.", status_code=404)
    remote_access = db.scalar(select(RemoteAccess).where(RemoteAccess.machine_id == machine.id))
    if remote_access is None or not remote_access.guacamole_connection_id:
        return PlainTextResponse("Connexion Guacamole non disponible pour cette VM.", status_code=404)
    result = GuacamoleClient().authenticated_connection_url(remote_access.guacamole_connection_id)
    if not result.success:
        return PlainTextResponse(f"Connexion automatique Guacamole impossible : {result.message}", status_code=503)
    return RedirectResponse(url=result.message, status_code=303)


@router.get("/machine/{machine_id}/console-page", response_class=HTMLResponse)
def console_page(machine_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    redirect = require_student(request)
    if redirect:
        return redirect
    machine = db.get(Machine, machine_id)
    if machine is None or not _student_has_lab(db, _student_id(request), machine.lab_id):
        return RedirectResponse(url="/student/labs", status_code=303)
    lab = db.get(Lab, machine.lab_id)
    machines = db.scalars(select(Machine).where(Machine.lab_id == machine.lab_id).order_by(Machine.name)).all()
    remote_accesses = {
        item.machine_id: item
        for item in db.scalars(
            select(RemoteAccess).where(RemoteAccess.machine_id.in_([item.id for item in machines]))
        ).all()
    } if machines else {}
    applications = db.scalars(
        select(LabApplication)
        .where(LabApplication.lab_id == machine.lab_id)
        .order_by(LabApplication.os_family, LabApplication.name)
    ).all()
    remote_access = db.scalar(select(RemoteAccess).where(RemoteAccess.machine_id == machine.id))
    return templates.TemplateResponse(
        "student/machine_console.html",
        {
            "request": request,
            "lab": lab,
            "machine": machine,
            "machines": machines,
            "remote_access": remote_access,
            "remote_accesses": remote_accesses,
            "applications": applications,
        },
    )


def _student_labs(db: Session, user_id: int) -> list[Lab]:
    return list(
        db.scalars(
            select(Lab)
            .join(LabUser, LabUser.lab_id == Lab.id)
            .where(LabUser.user_id == user_id)
            .order_by(Lab.created_at.desc())
        ).all()
    )


def _student_has_lab(db: Session, user_id: int, lab_id: int) -> bool:
    return db.scalar(select(LabUser).where(LabUser.user_id == user_id, LabUser.lab_id == lab_id)) is not None
