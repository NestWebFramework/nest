"""The gallery module's tables: galleries (an album is a gallery of galleries) and photos."""

from __future__ import annotations

from datetime import datetime

from nest_db import model_base, text_table
from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

Base = model_base("gallery")


class Collection(Base):
    """A gallery of photos, or an album whose children are galleries."""

    __tablename__ = "gallery_collection"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    slug: Mapped[str] = mapped_column(String(200), unique=True)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text, default="")
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("gallery_collection.id", ondelete="SET NULL"), nullable=True, index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    cover: Mapped[str] = mapped_column(String(500), default="")
    published: Mapped[bool] = mapped_column(Boolean, default=True)
    # the site's page whose photos it holds (a visitor's photo of a village, published):
    # a path on the site, "" for a gallery of its own
    page: Mapped[str] = mapped_column(String(300), default="", index=True)
    # its places were said (by an editor, or by the setting "places", once): an editor who
    # takes the last one away is not given it again
    placed: Mapped[bool] = mapped_column(Boolean, default=False)


class Place(Base):
    """A place a gallery's photos show, by a reference that does not change
    (``settlement:33257``): the sites about that place show them (/places.json)."""

    __tablename__ = "gallery_place"
    __table_args__ = (UniqueConstraint("collection_id", "ref"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    collection_id: Mapped[int] = mapped_column(
        ForeignKey("gallery_collection.id", ondelete="CASCADE"), index=True
    )
    ref: Mapped[str] = mapped_column(String(100), index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    detail: Mapped[str] = mapped_column(String(200), default="")
    position: Mapped[int] = mapped_column(Integer, default=0)


class Photo(Base):
    __tablename__ = "gallery_photo"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    collection_id: Mapped[int] = mapped_column(
        ForeignKey("gallery_collection.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    key: Mapped[str] = mapped_column(String(500))
    thumb: Mapped[str] = mapped_column(String(500), default="")
    caption: Mapped[str] = mapped_column(Text, default="")
    alt: Mapped[str] = mapped_column(String(300), default="")
    # whose photo it is, said under it (a visitor who sent it: "Ana Pop"); "" when the site's
    credit: Mapped[str] = mapped_column(String(200), default="")
    # who uploaded it in the admin panel, and when (an imported photo has neither)
    uploaded_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Alias(Base):
    """What a collection was called before: a plugin's gallery or shortcode id."""

    __tablename__ = "gallery_alias"
    __table_args__ = (UniqueConstraint("source", "legacy_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source: Mapped[str] = mapped_column(String(40))
    legacy_id: Mapped[int] = mapped_column(Integer)
    collection_id: Mapped[int] = mapped_column(
        ForeignKey("gallery_collection.id", ondelete="CASCADE")
    )


# Their words in each language of the site, one row per language, the default one's
# mirroring the records' own (written with them). A photo has a row only when it has real
# words (not a file name, not a camera's record): nothing else is worth translating.
CollectionText = text_table(Base, Collection, title=String(300), description=Text)
PhotoText = text_table(Base, Photo, caption=Text, alt=String(300))
