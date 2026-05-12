import enum
from datetime import datetime, timezone

from sqlalchemy import DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class MachineStatus(str, enum.Enum):
    creating = "creating"
    running = "running"
    stopped = "stopped"
    error = "error"


class OSType(str, enum.Enum):
    linux = "linux"
    windows = "windows"


class AccessType(str, enum.Enum):
    ssh = "ssh"
    rdp = "rdp"


class CreationMode(str, enum.Enum):
    template = "template"
    iso = "iso"


class Machine(Base):
    __tablename__ = "machines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    lab_id: Mapped[int] = mapped_column(ForeignKey("labs.id", ondelete="CASCADE"), nullable=False, index=True)
    provider_id: Mapped[int] = mapped_column(ForeignKey("providers.id"), nullable=False, index=True)
    status: Mapped[MachineStatus] = mapped_column(Enum(MachineStatus), default=MachineStatus.creating, nullable=False)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    gateway: Mapped[str | None] = mapped_column(String(64), nullable=True)
    dns: Mapped[str | None] = mapped_column(String(255), nullable=True)
    os_type: Mapped[OSType] = mapped_column(Enum(OSType), nullable=False)
    os_variant: Mapped[str | None] = mapped_column(String(120), nullable=True)
    access_type: Mapped[AccessType] = mapped_column(Enum(AccessType), nullable=False)
    username: Mapped[str] = mapped_column(String(255), nullable=False)
    password: Mapped[str] = mapped_column(Text, nullable=False)
    creation_mode: Mapped[str] = mapped_column(String(32), default=CreationMode.template.value, nullable=False)
    template_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    iso_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    datastore: Mapped[str | None] = mapped_column(String(255), nullable=True)
    network: Mapped[str | None] = mapped_column(String(255), nullable=True)
    cpu: Mapped[int | None] = mapped_column(Integer, nullable=True)
    ram_mb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    disk_gb: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_template_candidate: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    is_template: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    lab: Mapped["Lab"] = relationship(back_populates="machines")
