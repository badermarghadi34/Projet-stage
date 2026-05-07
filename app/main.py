from fastapi import FastAPI
from starlette.middleware.sessions import SessionMiddleware

from app.core.config import settings
from app.db.init_db import init_db
from app.routers import auth, labs, machines, providers, student, trainer, users


def create_app() -> FastAPI:
    app = FastAPI(title=settings.app_name)
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.secret_key,
        same_site="lax",
        https_only=False,
    )

    app.include_router(auth.router)
    app.include_router(trainer.router)
    app.include_router(providers.router)
    app.include_router(users.router)
    app.include_router(labs.router)
    app.include_router(machines.router)
    app.include_router(student.router)

    @app.on_event("startup")
    def on_startup() -> None:
        init_db()

    return app


app = create_app()
