from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    BigInteger,
    Integer,
    LargeBinary,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base
from app.formatting import as_utc


class UTCDateTime(TypeDecorator):
    """Хранит наивный UTC, наружу отдаёт aware datetime."""

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value, dialect):  # noqa: ANN001
        if value is None:
            return None
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        return as_utc(value).replace(tzinfo=None)

    def process_result_value(self, value, dialect):  # noqa: ANN001
        if value is None:
            return None
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return as_utc(value)


def _utcnow_type():
    from datetime import timezone

    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    display_name: Mapped[str] = mapped_column(String(50))
    role: Mapped[str] = mapped_column(String(16), default="user")
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    phone: Mapped[str | None] = mapped_column(String(16))
    contact_email: Mapped[str | None] = mapped_column(String(254))
    avatar_content_type: Mapped[str | None] = mapped_column(String(40))
    avatar_bytes: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)

    lots: Mapped[list["Lot"]] = relationship(back_populates="owner")
    bids: Mapped[list["Bid"]] = relationship(back_populates="user")


class UserSession(Base):
    __tablename__ = "sessions"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)

    user: Mapped[User] = relationship()


class LoginAttempt(Base):
    __tablename__ = "login_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    email: Mapped[str] = mapped_column(String(254), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)


class Category(Base):
    __tablename__ = "categories"
    __table_args__ = (UniqueConstraint("name_norm", name="uq_categories_name_norm"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(40))
    name_norm: Mapped[str] = mapped_column(String(40))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)

    lots: Mapped[list["Lot"]] = relationship(back_populates="category")


class Lot(Base):
    __tablename__ = "lots"
    __table_args__ = (
        CheckConstraint("start_price >= 1 AND start_price <= 10000000", name="ck_lot_start_price"),
        CheckConstraint("bid_step >= 1 AND bid_step <= 1000000", name="ck_lot_bid_step"),
        CheckConstraint("bid_step <= start_price", name="ck_lot_step_vs_price"),
        CheckConstraint("duration_hours >= 1 AND duration_hours <= 720", name="ck_lot_duration"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id"), index=True)
    title: Mapped[str] = mapped_column(String(100))
    title_norm: Mapped[str] = mapped_column(String(100), index=True)
    description: Mapped[str] = mapped_column(Text)
    description_norm: Mapped[str] = mapped_column(Text)
    start_price: Mapped[int] = mapped_column(Integer)
    bid_step: Mapped[int] = mapped_column(Integer)
    current_price: Mapped[int] = mapped_column(Integer)
    bids_count: Mapped[int] = mapped_column(Integer, default=0)
    duration_hours: Mapped[int] = mapped_column(Integer)
    ends_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)

    owner: Mapped[User] = relationship(back_populates="lots")
    category: Mapped[Category] = relationship(back_populates="lots")
    bids: Mapped[list["Bid"]] = relationship(back_populates="lot")
    image: Mapped["LotImage | None"] = relationship(back_populates="lot", uselist=False)


class Bid(Base):
    __tablename__ = "bids"
    __table_args__ = (CheckConstraint("amount >= 1 AND amount <= 100000000", name="ck_bid_amount"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lot_id: Mapped[int] = mapped_column(ForeignKey("lots.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    amount: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), index=True)

    lot: Mapped[Lot] = relationship(back_populates="bids")
    user: Mapped[User] = relationship(back_populates="bids")


class LotImage(Base):
    __tablename__ = "lot_images"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    lot_id: Mapped[int] = mapped_column(ForeignKey("lots.id", ondelete="CASCADE"), unique=True)
    stored_name: Mapped[str] = mapped_column(String(80))
    content_type: Mapped[str] = mapped_column(String(40))
    size_bytes: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)

    lot: Mapped[Lot] = relationship(back_populates="image")


class WatchItem(Base):
    __tablename__ = "watchlist"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    lot_id: Mapped[int] = mapped_column(ForeignKey("lots.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)

    user: Mapped[User] = relationship()
    lot: Mapped[Lot] = relationship()


class ListingCategory(Base):
    __tablename__ = "listing_categories"
    __table_args__ = (UniqueConstraint("name_norm", name="uq_listing_categories_name_norm"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("listing_categories.id"), index=True)
    name: Mapped[str] = mapped_column(String(40))
    name_norm: Mapped[str] = mapped_column(String(40))
    slug: Mapped[str] = mapped_column(String(80), unique=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)

    parent: Mapped["ListingCategory | None"] = relationship(
        "ListingCategory",
        remote_side="ListingCategory.id",
        foreign_keys=[parent_id],
    )


class Listing(Base):
    __tablename__ = "listings"
    __table_args__ = (
        CheckConstraint("price >= 1 AND price <= 10000000", name="ck_listing_price"),
        CheckConstraint("condition IN ('new', 'used')", name="ck_listing_condition"),
        CheckConstraint("status IN ('active', 'sold', 'archived')", name="ck_listing_status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("listing_categories.id"), index=True)
    title: Mapped[str] = mapped_column(String(100))
    title_norm: Mapped[str] = mapped_column(String(100), index=True)
    description: Mapped[str] = mapped_column(Text)
    description_norm: Mapped[str] = mapped_column(Text)
    price: Mapped[int] = mapped_column(Integer, index=True)
    city: Mapped[str] = mapped_column(String(40))
    city_norm: Mapped[str] = mapped_column(String(40), index=True)
    condition: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type, index=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)

    owner: Mapped[User] = relationship()
    category: Mapped[ListingCategory] = relationship()
    images: Mapped[list["ListingImage"]] = relationship(back_populates="listing")


class ListingImage(Base):
    __tablename__ = "listing_images"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listings.id", ondelete="CASCADE"), index=True)
    stored_name: Mapped[str] = mapped_column(String(80))
    content_type: Mapped[str] = mapped_column(String(40))
    size_bytes: Mapped[int] = mapped_column(Integer)
    position: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)

    listing: Mapped[Listing] = relationship(back_populates="images")


class ListingFavorite(Base):
    __tablename__ = "listing_favorites"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    listing_id: Mapped[int] = mapped_column(ForeignKey("listings.id", ondelete="CASCADE"), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)

    user: Mapped[User] = relationship()
    listing: Mapped[Listing] = relationship()


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        CheckConstraint(
            "(listing_id IS NOT NULL AND lot_id IS NULL) OR (listing_id IS NULL AND lot_id IS NOT NULL)",
            name="ck_conversation_one_item",
        ),
        Index(
            "uq_conversations_listing_buyer",
            "listing_id",
            "buyer_id",
            unique=True,
            sqlite_where=text("listing_id IS NOT NULL"),
            postgresql_where=text("listing_id IS NOT NULL"),
        ),
        Index(
            "uq_conversations_lot_buyer",
            "lot_id",
            "buyer_id",
            unique=True,
            sqlite_where=text("lot_id IS NOT NULL"),
            postgresql_where=text("lot_id IS NOT NULL"),
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    listing_id: Mapped[int | None] = mapped_column(ForeignKey("listings.id", ondelete="CASCADE"), index=True)
    lot_id: Mapped[int | None] = mapped_column(ForeignKey("lots.id", ondelete="CASCADE"), index=True)
    buyer_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    seller_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type, index=True)

    listing: Mapped["Listing | None"] = relationship()
    lot: Mapped["Lot | None"] = relationship()
    buyer: Mapped[User] = relationship(foreign_keys=[buyer_id])
    seller: Mapped[User] = relationship(foreign_keys=[seller_id])
    messages: Mapped[list["Message"]] = relationship(back_populates="conversation")


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    sender_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    body: Mapped[str] = mapped_column("text", Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type, index=True)
    read_at: Mapped[datetime | None] = mapped_column(UTCDateTime())

    conversation: Mapped[Conversation] = relationship(back_populates="messages")
    sender: Mapped[User] = relationship()


class AdminFolder(Base):
    """Папка хранилища. parent_id пустой — это корень «Мои файлы»."""

    __tablename__ = "admin_folders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("admin_folders.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type)
    created_by: Mapped[int | None] = mapped_column(Integer, nullable=True)


class AdminFile(Base):
    """Файл администратора. Байты лежат кусками в admin_file_chunks, не одним bytea.

    folder_id пустой — файл в корне. ready=False — загрузка ещё не закончена,
    такой файл не показывается, но его size уже занимает квоту.
    """

    __tablename__ = "admin_files"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    original_name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(127))
    size: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=_utcnow_type, index=True)
    uploaded_by: Mapped[int | None] = mapped_column(Integer, nullable=True)
    folder_id: Mapped[int | None] = mapped_column(ForeignKey("admin_folders.id", ondelete="CASCADE"), index=True)
    ready: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("1"))
    received: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    next_seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class AdminFileChunk(Base):
    """Кусок файла около 4 МиБ. Удаляется вместе с файлом."""

    __tablename__ = "admin_file_chunks"

    file_id: Mapped[int] = mapped_column(ForeignKey("admin_files.id", ondelete="CASCADE"), primary_key=True)
    seq: Mapped[int] = mapped_column(Integer, primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)
