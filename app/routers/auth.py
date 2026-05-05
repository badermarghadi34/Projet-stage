import hmac

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.db.session import get_db
from app.models.user import User, UserRole

router = APIRouter()
templates = Jinja2Templates(directory="app/templates")


def is_trainer_logged_in(request: Request) -> bool:
    return bool(request.session.get("trainer_logged_in") or request.session.get("role") == UserRole.trainer.value)


def is_student_logged_in(request: Request) -> bool:
    return bool(request.session.get("role") == UserRole.student.value and request.session.get("user_id"))


def require_trainer(request: Request) -> RedirectResponse | None:
    if not is_trainer_logged_in(request):
        return RedirectResponse(url="/login", status_code=303)
    return None


def require_student(request: Request) -> RedirectResponse | None:
    if not is_student_logged_in(request):
        return RedirectResponse(url="/login", status_code=303)
    return None


@router.get("/", include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse(url="/trainer", status_code=303)


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request) -> HTMLResponse:
    return templates.TemplateResponse("login.html", {"request": request, "error": None})


@router.post("/login", response_class=HTMLResponse)
def login(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
) -> Response:
    username_ok = hmac.compare_digest(username, settings.trainer_username)
    password_ok = hmac.compare_digest(password, settings.trainer_password)
    if username_ok and password_ok:
        request.session["trainer_logged_in"] = True
        request.session["trainer_username"] = username
        request.session["role"] = UserRole.trainer.value
        return RedirectResponse(url="/trainer", status_code=303)

    user = db.scalar(select(User).where(User.username == username))
    if user is not None and hmac.compare_digest(password, user.password):
        request.session["user_id"] = user.id
        request.session["username"] = user.username
        request.session["role"] = user.role.value
        if user.role == UserRole.student:
            return RedirectResponse(url="/student/dashboard", status_code=303)
        request.session["trainer_logged_in"] = True
        request.session["trainer_username"] = user.username
        return RedirectResponse(url="/trainer", status_code=303)

    return templates.TemplateResponse(
        "login.html",
        {"request": request, "error": "Identifiants incorrects."},
        status_code=401,
    )


@router.post("/logout")
def logout(request: Request) -> RedirectResponse:
    request.session.clear()
    return RedirectResponse(url="/login", status_code=303)
