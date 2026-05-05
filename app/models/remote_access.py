import enum

from sqlalchemy import Enum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.session import Base


class RemoteProtocol(str, enum.Enum):
    ssh = "ssh"
    rdp = "rdp"
    vnc = "vnc"


class RemoteAccess(Base):
    __tablename__ = "remote_accesses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    machine_id: Mapped[int] = mapped_column(ForeignKey("machines.id", ondelete="CASCADE"), unique=True, nullable=False)
    protocol: Mapped[RemoteProtocol] = mapped_column(Enum(RemoteProtocol), nullable=False)
    port: Mapped[int] = mapped_column(Integer, nullable=False)
    username: Mapped[str] = mapped_column(String(255), nullable=False)
    password: Mapped[str] = mapped_column(Text, nullable=False)
    guacamole_connection_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
