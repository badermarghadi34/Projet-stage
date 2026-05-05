from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from app.routers.auth import require_trainer

router = APIRouter(prefix="/trainer", tags=["trainer"])
templates = Jinja2Templates(directory="app/templates")


@router.get("", response_class=HTMLResponse)
def dashboard(request: Request) -> Response:
    redirect = require_trainer(request)
    if redirect:
        return redirect
    return templates.TemplateResponse("trainer_dashboard.html", {"request": request})
