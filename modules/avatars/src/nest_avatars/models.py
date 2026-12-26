"""The motifs in use, and those held: given up, and nobody's for a while. One key for both, the motif, so that the
database itself refuses it to a second member. A motif held says nothing of whose it was."""

from __future__ import annotations

from datetime import date

from nest_db import model_base
from sqlalchemy import Date, Integer
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("avatars")


class Motif(Base):
    __tablename__ = "avatars_motif"

    motif: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)  # its stitches (draw.py)
    colour: Mapped[int] = mapped_column(Integer)  # which of draw.COLOURS
    user_id: Mapped[int | None] = mapped_column(Integer, unique=True)  # auth's account; None: held
    until: Mapped[date | None] = mapped_column(Date, index=True)  # held to the end of this day
    changed_on: Mapped[date | None] = mapped_column(Date)  # the last day its member took another...
    changes: Mapped[int] = mapped_column(Integer, default=0)  # ...and how many times on it


class Turn(Base):
    """One row, changed first by whoever gives a motif: the others wait for it, and see what was given."""

    __tablename__ = "avatars_turn"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    n: Mapped[int] = mapped_column(Integer, default=0)
