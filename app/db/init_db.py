from app.db.session import Base, engine
from app.models import domain  # noqa: F401
from sqlalchemy import inspect, select, text

from app.core.config import settings
from app.models import ansible, lab, machine, remote_access, user  # noqa: F401
from app.models.user import LabUser, User, UserRole
from app.db.session import SessionLocal

DEFAULT_STUDENT_USERNAMES = ("stagiaire", "Karim", "Yanis", "rani", "bader")


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    _add_machine_status_values()
    _add_missing_machine_columns()
    _add_missing_provider_columns()
    _add_missing_lab_application_columns()
    _seed_default_users()


def _add_machine_status_values() -> None:
    if engine.dialect.name != "postgresql":
        return
    with engine.begin() as connection:
        connection.execute(text("ALTER TYPE machinestatus ADD VALUE IF NOT EXISTS 'stopped'"))


def _add_missing_machine_columns() -> None:
    inspector = inspect(engine)
    if not inspector.has_table("machines"):
        return

    existing = {column["name"] for column in inspector.get_columns("machines")}
    migrations = {
        "creation_mode": "ALTER TABLE machines ADD COLUMN creation_mode VARCHAR(32) NOT NULL DEFAULT 'template'",
        "iso_path": "ALTER TABLE machines ADD COLUMN iso_path VARCHAR(500)",
        "disk_gb": "ALTER TABLE machines ADD COLUMN disk_gb INTEGER",
        "is_template_candidate": "ALTER TABLE machines ADD COLUMN is_template_candidate INTEGER NOT NULL DEFAULT 0",
        "is_template": "ALTER TABLE machines ADD COLUMN is_template INTEGER NOT NULL DEFAULT 0",
        "os_variant": "ALTER TABLE machines ADD COLUMN os_variant VARCHAR(120)",
    }
    with engine.begin() as connection:
        for column_name, statement in migrations.items():
            if column_name not in existing:
                connection.execute(text(statement))


def _add_missing_provider_columns() -> None:
    inspector = inspect(engine)
    if not inspector.has_table("providers"):
        return

    existing = {column["name"] for column in inspector.get_columns("providers")}
    migrations = {
        "custom_type": "ALTER TABLE providers ADD COLUMN custom_type VARCHAR(120)",
        "api_token_id": "ALTER TABLE providers ADD COLUMN api_token_id VARCHAR(255)",
        "api_token_secret": "ALTER TABLE providers ADD COLUMN api_token_secret TEXT",
    }
    with engine.begin() as connection:
        for column_name, statement in migrations.items():
            if column_name not in existing:
                connection.execute(text(statement))


def _add_missing_lab_application_columns() -> None:
    inspector = inspect(engine)
    if not inspector.has_table("lab_applications"):
        return

    existing = {column["name"] for column in inspector.get_columns("lab_applications")}
    migrations = {
        "target_machine_id": "ALTER TABLE lab_applications ADD COLUMN target_machine_id INTEGER",
    }
    with engine.begin() as connection:
        for column_name, statement in migrations.items():
            if column_name not in existing:
                connection.execute(text(statement))


def _seed_default_users() -> None:
    with SessionLocal() as db:
        trainer = db.scalar(select(User).where(User.username == settings.trainer_username))
        if trainer is None:
            db.add(User(username=settings.trainer_username, password=settings.trainer_password, role=UserRole.trainer))

        students = []
        for username in DEFAULT_STUDENT_USERNAMES:
            student = db.scalar(select(User).where(User.username == username))
            if student is None:
                student = User(username=username, password=settings.student_password, role=UserRole.student)
                db.add(student)
                db.flush()
            students.append(student)

        labs = db.scalars(select(lab.Lab)).all()
        for existing_lab in labs:
            for student in students:
                existing_link = db.scalar(
                    select(LabUser).where(LabUser.lab_id == existing_lab.id, LabUser.user_id == student.id)
                )
                if existing_link is None:
                    db.add(LabUser(lab_id=existing_lab.id, user_id=student.id))
        db.commit()
