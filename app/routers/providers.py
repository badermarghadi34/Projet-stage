from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.domain import Provider, ProviderType
from app.models.machine import Machine
from app.routers.auth import require_trainer
from app.services.provider_service import test_provider_connection

router = APIRouter(prefix="/trainer/providers", tags=["providers"])
templates = Jinja2Templates(directory="app/templates")


def pop_flash(request: Request) -> dict[str, str | None]:
    return {
        "message": request.session.pop("flash_message", None),
        "error": request.session.pop("flash_error", None),
    }


@router.get("", response_class=HTMLResponse)
def list_providers(request: Request, db: Session = Depends(get_db)) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    providers = db.scalars(select(Provider).order_by(Provider.created_at.desc())).all()
    return templates.TemplateResponse(
        "providers/list.html",
        {"request": request, "providers": providers, **pop_flash(request)},
    )


@router.get("/new", response_class=HTMLResponse)
def new_provider_form(request: Request) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    return templates.TemplateResponse(
        "providers/form.html",
        {
            "request": request,
            "provider": None,
            "types": [item.value for item in ProviderType],
            "error": None,
        },
    )


@router.post("", response_class=HTMLResponse)
def create_provider(
    request: Request,
    name: str = Form(...),
    type: ProviderType = Form(...),
    custom_type: str | None = Form(None),
    host: str = Form(...),
    port: int = Form(...),
    username: str = Form(...),
    password: str = Form(...),
    datacenter: str | None = Form(None),
    node: str | None = Form(None),
    api_token_id: str | None = Form(None),
    api_token_secret: str | None = Form(None),
    db: Session = Depends(get_db),
) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect

    if type == ProviderType.other and not (custom_type or "").strip():
        return templates.TemplateResponse(
            "providers/form.html",
            {
                "request": request,
                "provider": None,
                "types": [item.value for item in ProviderType],
                "error": "Vous devez indiquer le type personnalisé du provider.",
            },
        )

    provider = Provider(
        name=name.strip(),
        type=type,
        custom_type=(custom_type or "").strip() or None,
        host=host.strip(),
        port=port,
        username=username.strip(),
        password=password,
        datacenter=(datacenter or "").strip() or None,
        node=(node or "").strip() or None,
        api_token_id=(api_token_id or "").strip() or None,
        api_token_secret=api_token_secret or None,
    )
    db.add(provider)
    db.commit()
    db.refresh(provider)
    request.session["flash_message"] = "Provider ajouté."
    return RedirectResponse(url=f"/trainer/providers/{provider.id}", status_code=303)


@router.get("/{provider_id}", response_class=HTMLResponse)
def provider_detail(
    provider_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    provider = db.get(Provider, provider_id)
    if provider is None:
        request.session["flash_error"] = "Provider introuvable."
        return RedirectResponse(url="/trainer/providers", status_code=303)
    return templates.TemplateResponse(
        "providers/detail.html",
        {"request": request, "provider": provider, **pop_flash(request)},
    )


@router.get("/{provider_id}/edit", response_class=HTMLResponse)
def edit_provider_form(
    provider_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    provider = db.get(Provider, provider_id)
    if provider is None:
        request.session["flash_error"] = "Provider introuvable."
        return RedirectResponse(url="/trainer/providers", status_code=303)
    return templates.TemplateResponse(
        "providers/form.html",
        {
            "request": request,
            "provider": provider,
            "types": [item.value for item in ProviderType],
            "error": None,
        },
    )


@router.post("/{provider_id}/edit", response_class=HTMLResponse)
def update_provider(
    provider_id: int,
    request: Request,
    name: str = Form(...),
    type: ProviderType = Form(...),
    custom_type: str | None = Form(None),
    host: str = Form(...),
    port: int = Form(...),
    username: str = Form(...),
    password: str | None = Form(None),
    datacenter: str | None = Form(None),
    node: str | None = Form(None),
    api_token_id: str | None = Form(None),
    api_token_secret: str | None = Form(None),
    db: Session = Depends(get_db),
) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    provider = db.get(Provider, provider_id)
    if provider is None:
        request.session["flash_error"] = "Provider introuvable."
        return RedirectResponse(url="/trainer/providers", status_code=303)
    if type == ProviderType.other and not (custom_type or "").strip():
        return templates.TemplateResponse(
            "providers/form.html",
            {
                "request": request,
                "provider": provider,
                "types": [item.value for item in ProviderType],
                "error": "Vous devez indiquer le type personnalisé du provider.",
            },
        )

    provider.name = name.strip()
    provider.type = type
    provider.custom_type = (custom_type or "").strip() or None
    provider.host = host.strip()
    provider.port = port
    provider.username = username.strip()
    if password:
        provider.password = password
    provider.datacenter = (datacenter or "").strip() or None
    provider.node = (node or "").strip() or None
    provider.api_token_id = (api_token_id or "").strip() or None
    if api_token_secret:
        provider.api_token_secret = api_token_secret
    provider.last_status = None
    provider.last_error = None
    provider.last_checked_at = None
    db.commit()
    request.session["flash_message"] = "Provider modifié. Vous pouvez retester la connexion."
    return RedirectResponse(url=f"/trainer/providers/{provider.id}", status_code=303)


@router.post("/{provider_id}/test")
def test_provider(
    provider_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    provider = db.get(Provider, provider_id)
    if provider is None:
        request.session["flash_error"] = "Provider introuvable."
        return RedirectResponse(url="/trainer/providers", status_code=303)

    result = test_provider_connection(provider)
    db.commit()
    if result.success:
        request.session["flash_message"] = result.message
    else:
        request.session["flash_error"] = result.message
    return RedirectResponse(url=f"/trainer/providers/{provider.id}", status_code=303)


@router.post("/{provider_id}/delete")
def delete_provider(
    provider_id: int,
    request: Request,
    db: Session = Depends(get_db),
) -> RedirectResponse:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    provider = db.get(Provider, provider_id)
    if provider is None:
        request.session["flash_error"] = "Provider introuvable."
        return RedirectResponse(url="/trainer/providers", status_code=303)

    machine = db.scalar(select(Machine).where(Machine.provider_id == provider.id).limit(1))
    if machine is not None:
        request.session["flash_error"] = "Suppression impossible : des VM utilisent encore ce provider."
        return RedirectResponse(url=f"/trainer/providers/{provider.id}", status_code=303)

    db.delete(provider)
    db.commit()
    request.session["flash_message"] = "Provider supprimé."
    return RedirectResponse(url="/trainer/providers", status_code=303)
