"""How far each account has read each room. Who is here is never kept (nest_hub.live)."""

from __future__ import annotations

from nest_db import model_base
from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("hub")


class HubRead(Base):
    __tablename__ = "hub_read"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    room: Mapped[str] = mapped_column(String(60), primary_key=True)  # its slug
    last_read: Mapped[int] = mapped_column(Integer, default=0)  # the last message's number
