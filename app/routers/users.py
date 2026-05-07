from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.lab import Lab
from app.models.user import LabUser, User, UserRole
from app.routers.auth import require_trainer
from app.routers.providers import pop_flash

router = APIRouter(prefix="/trainer/users", tags=["users"])
templates = Jinja2Templates(directory="app/templates")


@router.get("", response_class=HTMLResponse)
def list_users(request: Request, db: Session = Depends(get_db)) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    users = db.scalars(select(User).order_by(User.role, User.username)).all()
    labs = db.scalars(select(Lab).order_by(Lab.name)).all()
    lab_links = db.scalars(select(LabUser)).all()
    labs_by_user: dict[int, list[Lab]] = {user.id: [] for user in users}
    labs_by_id = {lab.id: lab for lab in labs}
    for link in lab_links:
        lab = labs_by_id.get(link.lab_id)
        if lab is not None:
            labs_by_user.setdefault(link.user_id, []).append(lab)
    return templates.TemplateResponse(
        "users/list.html",
        {
            "request": request,
            "users": users,
            "labs": labs,
            "labs_by_user": labs_by_user,
            **pop_flash(request),
        },
    )


@router.post("")
def create_user(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    role: UserRole = Form(...),
    lab_ids: list[int] | None = Form(None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    clean_username = username.strip()
    clean_password = password.strip()
    if not clean_username or not clean_password:
        request.session["flash_error"] = "Utilisateur et mot de passe sont obligatoires."
        return RedirectResponse(url="/trainer/users", status_code=303)
    existing = db.scalar(select(User).where(User.username == clean_username))
    if existing is not None:
        request.session["flash_error"] = "Ce nom d'utilisateur existe déjà."
        return RedirectResponse(url="/trainer/users", status_code=303)

    user = User(username=clean_username, password=clean_password, role=role)
    db.add(user)
    db.flush()
    _replace_lab_assignments(db, user, lab_ids or [])
    db.commit()
    request.session["flash_message"] = "Utilisateur créé."
    return RedirectResponse(url="/trainer/users", status_code=303)


@router.get("/{user_id}/edit", response_class=HTMLResponse)
def edit_user_form(user_id: int, request: Request, db: Session = Depends(get_db)) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    user = db.get(User, user_id)
    if user is None:
        request.session["flash_error"] = "Utilisateur introuvable."
        return RedirectResponse(url="/trainer/users", status_code=303)
    labs = db.scalars(select(Lab).order_by(Lab.name)).all()
    assigned_lab_ids = {
        link.lab_id for link in db.scalars(select(LabUser).where(LabUser.user_id == user.id)).all()
    }
    return templates.TemplateResponse(
        "users/edit.html",
        {
            "request": request,
            "user": user,
            "labs": labs,
            "assigned_lab_ids": assigned_lab_ids,
            "error": None,
        },
    )


@router.post("/{user_id}/edit")
def update_user(
    user_id: int,
    request: Request,
    username: str = Form(...),
    password: str | None = Form(None),
    role: UserRole = Form(...),
    lab_ids: list[int] | None = Form(None),
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    user = db.get(User, user_id)
    if user is None:
        request.session["flash_error"] = "Utilisateur introuvable."
        return RedirectResponse(url="/trainer/users", status_code=303)

    clean_username = username.strip()
    existing = db.scalar(select(User).where(User.username == clean_username, User.id != user.id))
    if existing is not None:
        request.session["flash_error"] = "Ce nom d'utilisateur existe déjà."
        return RedirectResponse(url=f"/trainer/users/{user.id}/edit", status_code=303)
    if not clean_username:
        request.session["flash_error"] = "Le nom d'utilisateur est obligatoire."
        return RedirectResponse(url=f"/trainer/users/{user.id}/edit", status_code=303)

    user.username = clean_username
    if (password or "").strip():
        user.password = (password or "").strip()
    user.role = role
    _replace_lab_assignments(db, user, lab_ids or [])
    db.commit()
    request.session["flash_message"] = "Utilisateur modifié."
    return RedirectResponse(url="/trainer/users", status_code=303)


@router.post("/{user_id}/delete")
def delete_user(user_id: int, request: Request, db: Session = Depends(get_db)) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    user = db.get(User, user_id)
    if user is None:
        request.session["flash_error"] = "Utilisateur introuvable."
        return RedirectResponse(url="/trainer/users", status_code=303)
    if user.id == request.session.get("user_id"):
        request.session["flash_error"] = "Impossible de supprimer votre propre compte connecté."
        return RedirectResponse(url="/trainer/users", status_code=303)
    db.delete(user)
    db.commit()
    request.session["flash_message"] = "Utilisateur supprimé."
    return RedirectResponse(url="/trainer/users", status_code=303)


def _replace_lab_assignments(db: Session, user: User, lab_ids: list[int]) -> None:
    existing_links = db.scalars(select(LabUser).where(LabUser.user_id == user.id)).all()
    for link in existing_links:
        db.delete(link)
    db.flush()
    if user.role != UserRole.student:
        return
    clean_lab_ids = set(lab_ids)
    if not clean_lab_ids:
        return
    labs = db.scalars(select(Lab).where(Lab.id.in_(clean_lab_ids))).all()
    for lab in labs:
        db.add(LabUser(lab_id=lab.id, user_id=user.id))
