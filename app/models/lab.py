from datetime import datetime, timezone

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.session import Base


class Lab(Base):
    __tablename__ = "labs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    owner_id: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    machines: Mapped[list["Machine"]] = relationship(
        back_populates="lab",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
    applications: Mapped[list["LabApplication"]] = relationship(
        back_populates="lab",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )
