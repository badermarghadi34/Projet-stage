import enum
from datetime import datetime, timezone

from sqlalchemy import DateTime, Enum, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class ProviderType(str, enum.Enum):
    esxi = "esxi"
    proxmox = "proxmox"
    other = "other"


class ProviderStatus(str, enum.Enum):
    success = "success"
    failed = "failed"


class Provider(Base):
    __tablename__ = "providers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    type: Mapped[ProviderType] = mapped_column(Enum(ProviderType), nullable=False)
    host: Mapped[str] = mapped_column(String(255), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    username: Mapped[str] = mapped_column(String(255), nullable=False)
    password: Mapped[str] = mapped_column(Text, nullable=False)
    datacenter: Mapped[str | None] = mapped_column(String(120), nullable=True)
    node: Mapped[str | None] = mapped_column(String(120), nullable=True)
    custom_type: Mapped[str | None] = mapped_column(String(120), nullable=True)
    api_token_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    api_token_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_status: Mapped[ProviderStatus | None] = mapped_column(Enum(ProviderStatus), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
