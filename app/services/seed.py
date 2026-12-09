from datetime import timedelta
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import clock
from app.models import (
    Bid,
    Category,
    Conversation,
    Listing,
    ListingCategory,
    ListingFavorite,
    ListingImage,
    Lot,
    LotImage,
    Message,
    User,
    WatchItem,
)
from app.security import hash_password, normalize_text, slugify
from app.services.admin_account import admin_email, admin_password, sync_admin
from app.services.avatars import initials_jpeg
from app.services.images import clear_upload_dir, cover_png, write_image_bytes
from app.services.listing_seed import LISTING_FAVORITES, LISTING_TREE, LISTINGS

USERS = (
    ("admin@test.local", "", "Администратор", "admin", False),
    ("user1@test.local", "User12345", "Анна Ковалёва", "user", False),
    ("user2@test.local", "User12345", "Борис Левин", "user", False),
    ("blocked@test.local", "User12345", "Глеб Морозов", "user", True),
    ("seller1@test.local", "User12345", "Виктор Орлов", "user", False),
    ("seller2@test.local", "User12345", "Марина Соколова", "user", False),
    ("seller3@test.local", "User12345", "Павел Чернов", "user", False),
    ("seller4@test.local", "User12345", "Ольга Белова", "user", False),
    ("seller5@test.local", "User12345", "Игорь Сафонов", "user", False),
    ("seller6@test.local", "User12345", "Елена Крылова", "user", False),
    ("seller7@test.local", "User12345", "Сергей Волков", "user", False),
    ("seller8@test.local", "User12345", "Наталья Ершова", "user", False),
)

PHONES = {
    "admin@test.local": "+74951230001",
    "user1@test.local": "+79031234567",
    "user2@test.local": "+79211234567",
    "blocked@test.local": "+79030000000",
    "seller1@test.local": "+79171234567",
    "seller2@test.local": "+74957654321",
    "seller3@test.local": "+79037654321",
    "seller4@test.local": "+78431234567",
    "seller5@test.local": "+73431234567",
    "seller6@test.local": "+79161234567",
    "seller7@test.local": "+79051234567",
    "seller8@test.local": "+79061234567",
}

# Цветные инициалы в Postgres. Остальные аккаунты без аватара — для проверки запасного кружка.
AVATAR_COLORS = {
    "user1@test.local": (27, 39, 68),
    "user2@test.local": (29, 107, 82),
    "seller1@test.local": (176, 96, 32),
    "seller3@test.local": (48, 72, 140),
    "seller7@test.local": (128, 48, 64),
}

# Индекс в USERS: 1 Анна, 2 Борис, 4–11 seller1–seller8.
# Ставки и избранное сида не должны попадать на собственный лот или объявление.
LOT_OWNERS = {
    1: 1,
    2: 6,
    3: 9,
    4: 4,
    5: 8,
    6: 1,
    7: 9,
    8: 6,
    9: 8,
    10: 7,
    11: 9,
    12: 6,
    13: 2,
    14: 2,
    15: 2,
    16: 1,
}
LISTING_OWNERS = {
    1: 1,
    2: 4,
    3: 4,
    4: 4,
    5: 4,
    6: 5,
    7: 5,
    8: 5,
    9: 5,
    10: 6,
    11: 6,
    12: 2,
    13: 6,
    14: 6,
    15: 1,
    16: 7,
    17: 2,
    18: 7,
    19: 8,
    20: 8,
    21: 1,
    22: 8,
    23: 9,
    24: 9,
    25: 9,
    26: 9,
    27: 9,
    28: 10,
    29: 10,
    30: 2,
    31: 10,
    32: 11,
    33: 11,
    34: 11,
    35: 11,
    36: 11,
}

CATEGORIES = (
    "Электроника",
    "Коллекционирование",
    "Дом и сад",
    "Одежда",
    "Спорт",
    "Искусство",
)

# title, owner index (0 admin, 1 user1, 2 user2), category index, start, step,
# duration hours, ends delta from seed moment, status, description
LOTS = (
    (
        "Зенит-Е с объективом",
        1,
        1,
        5000,
        250,
        120,
        timedelta(days=5),
        "active",
        "Плёночный фотоаппарат в рабочем состоянии, объектив в комплекте, корпус с честной потёртостью.",
    ),
    (
        "Беспроводные наушники Nox",
        1,
        0,
        1500,
        50,
        2,
        timedelta(hours=2),
        "active",
        "Накладные наушники с блютуз, держат заряд около суток, амбушюры без разрывов.",
    ),
    (
        "Керамическая ваза ручной работы",
        1,
        5,
        800,
        50,
        168,
        timedelta(days=7),
        "active",
        "Ваза ручной работы, светлая глина и матовая глазурь, высота около тридцати сантиметров.",
    ),
    (
        "Горный велосипед Trail 29",
        1,
        4,
        12000,
        500,
        240,
        timedelta(days=10),
        "active",
        "Горный велосипед Trail 29, алюминиевая рама, недавно обслужены тормоза и трансмиссия.",
    ),
    (
        "Шерстяной плед «Север»",
        1,
        2,
        2000,
        100,
        96,
        timedelta(days=4),
        "active",
        "Тёплый шерстяной плед «Север», размер полуторный, без дыр и катышков.",
    ),
    (
        "Кожаная куртка, размер M",
        1,
        3,
        7000,
        200,
        144,
        timedelta(days=6),
        "active",
        "Кожаная куртка размера M, натуральная кожа, молния исправна, подкладка целая.",
    ),
    (
        "Кляссер с марками СССР",
        1,
        1,
        300,
        20,
        72,
        timedelta(days=3),
        "active",
        "Кляссер с марками СССР, часть серий полная, страницы без плесени.",
    ),
    (
        "Смарт-часы Pulse S",
        1,
        0,
        4000,
        100,
        1,
        timedelta(minutes=45),
        "active",
        "Смарт-часы Pulse S, ремешок сменный, экран без сколов, зарядка в комплекте.",
    ),
    (
        "Лампа настольная из латуни",
        1,
        2,
        1500,
        100,
        192,
        timedelta(days=8),
        "active",
        "Настольная лампа из латуни, патрон рабочий, провод в тканевой оплётке.",
    ),
    (
        "Кроссовки для бега, 42 размер",
        1,
        4,
        3500,
        100,
        48,
        timedelta(days=2),
        "active",
        "Беговые кроссовки 42 размера, подошва живая, верх без протёртостей.",
    ),
    (
        "Картина «Набережная»",
        1,
        5,
        25000,
        1000,
        288,
        timedelta(days=12),
        "active",
        "Картина маслом «Набережная», холст на подрамнике, подпись автора в углу.",
    ),
    (
        "Игровая приставка RetroBox",
        1,
        0,
        18000,
        500,
        216,
        timedelta(days=9),
        "active",
        "Игровая приставка RetroBox с двумя геймпадами и пачкой картриджей.",
    ),
    (
        "Фарфоровый сервиз на 6 персон",
        2,
        2,
        6000,
        200,
        120,
        timedelta(days=5),
        "active",
        "Фарфоровый сервиз на шесть персон, без сколов, рисунок по краю тарелки.",
    ),
    (
        "Пальто демисезонное, размер L",
        2,
        3,
        9000,
        300,
        336,
        timedelta(days=14),
        "active",
        "Демисезонное пальто размера L, шерсть с шёлком, пуговицы на месте.",
    ),
    (
        "Акустическая гитара Cedar",
        2,
        5,
        11000,
        400,
        480,
        timedelta(days=20),
        "active",
        "Акустическая гитара Cedar, верхняя дека целая, в комплекте чехол.",
    ),
    (
        "Карманные часы 1954",
        1,
        1,
        4500,
        100,
        24,
        timedelta(days=-1),
        "finished",
        "Карманные часы 1954 года, механизм заводится, стекло без трещины.",
    ),
)

# lot number (1-based), user index, amount
BIDS = (
    (1, 2, 5250),
    (1, 0, 5750),
    (4, 2, 12500),
    (7, 2, 320),
    (7, 0, 400),
    (8, 2, 4200),
    (11, 2, 26000),
    (11, 0, 28000),
    (13, 1, 6200),
    (16, 2, 4600),
)

SEED_DIR = Path(__file__).resolve().parents[2] / "static" / "seed"


def seed_photo_paths(kind: str, number: int) -> list[Path]:
    folder = SEED_DIR / kind
    stem = f"{number:02d}"
    paths: list[Path] = []
    main = folder / f"{stem}.jpg"
    if main.is_file():
        paths.append(main)
    for extra in range(2, 5):
        extra_path = folder / f"{stem}-{extra}.jpg"
        if extra_path.is_file():
            paths.append(extra_path)
    return paths


IMAGE_LOTS = {
    1: (92, 64, 48),
    4: (36, 92, 78),
    11: (140, 72, 54),
    15: (78, 58, 42),
}


def database_is_seeded(db: Session) -> bool:
    return db.query(User).count() > 0


def seed(db: Session) -> None:
    if database_is_seeded(db):
        return
    moment = clock.now()
    users: list[User] = []
    for email, password, name, role, blocked in USERS:
        if role == "admin":
            email = admin_email()
            password = admin_password()
        color = AVATAR_COLORS.get(email)
        avatar = initials_jpeg(name, color) if color else None
        user = User(
            email=email,
            password_hash=hash_password(password),
            display_name=name,
            role=role,
            is_blocked=blocked,
            phone=PHONES.get(email),
            avatar_content_type="image/jpeg" if avatar else None,
            avatar_bytes=avatar,
            created_at=moment,
        )
        db.add(user)
        users.append(user)
    db.flush()
    categories: list[Category] = []
    for name in CATEGORIES:
        category = Category(
            name=name,
            name_norm=normalize_text(name),
            slug=slugify(name),
            is_active=True,
            created_at=moment,
        )
        db.add(category)
        categories.append(category)
    db.flush()
    lots: list[Lot] = []
    for index, row in enumerate(LOTS, start=1):
        title, _owner_index, category_index, start, step, hours, ends_in, status, description = row
        owner_index = LOT_OWNERS[index]
        price = start
        count = 0
        for lot_no, _user_index, amount in BIDS:
            if lot_no == index:
                price = amount
                count += 1
        created = moment - timedelta(minutes=(16 - index))
        lot = Lot(
            owner_id=users[owner_index].id,
            category_id=categories[category_index].id,
            title=title,
            title_norm=normalize_text(title),
            description=description,
            description_norm=normalize_text(description),
            start_price=start,
            bid_step=step,
            current_price=price,
            bids_count=count,
            duration_hours=hours,
            ends_at=moment + ends_in,
            status=status,
            created_at=created,
            updated_at=created,
        )
        db.add(lot)
        lots.append(lot)
    db.flush()
    for offset, (lot_no, user_index, amount) in enumerate(BIDS, start=1):
        db.add(
            Bid(
                lot_id=lots[lot_no - 1].id,
                user_id=users[user_index].id,
                amount=amount,
                created_at=moment - timedelta(hours=2) + timedelta(minutes=offset),
            )
        )
    for lot_no in range(1, len(lots) + 1):
        photos = seed_photo_paths("lots", lot_no)
        if photos:
            photo = photos[0]
            db.add(
                LotImage(
                    lot_id=lots[lot_no - 1].id,
                    stored_name=f"seed/lots/{photo.name}",
                    content_type="image/jpeg",
                    size_bytes=photo.stat().st_size,
                    created_at=moment,
                )
            )
        else:
            stored, size = write_image_bytes(cover_png(lot_no + 20), "image/png")
            db.add(
                LotImage(
                    lot_id=lots[lot_no - 1].id,
                    stored_name=stored,
                    content_type="image/png",
                    size_bytes=size,
                    created_at=moment,
                )
            )
    db.add(WatchItem(user_id=users[1].id, lot_id=lots[14].id, created_at=moment))
    db.add(WatchItem(user_id=users[2].id, lot_id=lots[1].id, created_at=moment))
    db.add(WatchItem(user_id=users[2].id, lot_id=lots[7].id, created_at=moment))
    categories_by_slug: dict[str, ListingCategory] = {}
    order = 0
    for parent_name, children in LISTING_TREE:
        order += 10
        parent = ListingCategory(
            name=parent_name,
            name_norm=normalize_text(parent_name),
            slug=slugify(parent_name),
            is_active=True,
            sort_order=order,
            created_at=moment,
        )
        db.add(parent)
        db.flush()
        categories_by_slug[parent.slug] = parent
        for child_offset, child_name in enumerate(children, start=1):
            child = ListingCategory(
                parent_id=parent.id,
                name=child_name,
                name_norm=normalize_text(child_name),
                slug=slugify(child_name),
                is_active=True,
                sort_order=order + child_offset,
                created_at=moment,
            )
            db.add(child)
            db.flush()
            categories_by_slug[child.slug] = child
    listings: list[Listing] = []
    for index, row in enumerate(LISTINGS, start=1):
        title, description, _owner_index, category_slug, price, city, condition, status, _photo = row
        owner_index = LISTING_OWNERS[index]
        created = moment - timedelta(minutes=(len(LISTINGS) + 1 - index))
        listing = Listing(
            owner_id=users[owner_index].id,
            category_id=categories_by_slug[category_slug].id,
            title=title,
            title_norm=normalize_text(title),
            description=description,
            description_norm=normalize_text(description),
            price=price,
            city=city,
            city_norm=normalize_text(city),
            condition=condition,
            status=status,
            created_at=created,
            updated_at=created,
        )
        db.add(listing)
        listings.append(listing)
    db.flush()
    for index, _row in enumerate(LISTINGS, start=1):
        photos = seed_photo_paths("listings", index)
        if not photos:
            stored, size = write_image_bytes(cover_png(index), "image/png")
            db.add(
                ListingImage(
                    listing_id=listings[index - 1].id,
                    stored_name=stored,
                    content_type="image/png",
                    size_bytes=size,
                    position=1,
                    created_at=moment,
                )
            )
            continue
        for position, photo in enumerate(photos, start=1):
            db.add(
                ListingImage(
                    listing_id=listings[index - 1].id,
                    stored_name=f"seed/listings/{photo.name}",
                    content_type="image/jpeg",
                    size_bytes=photo.stat().st_size,
                    position=position,
                    created_at=moment,
                )
            )
    for user_index, listing_numbers in LISTING_FAVORITES:
        for listing_no in listing_numbers:
            db.add(
                ListingFavorite(
                    user_id=users[user_index].id,
                    listing_id=listings[listing_no - 1].id,
                    created_at=moment,
                )
            )
    corgi = listings[27]
    corgi_chat = Conversation(
        listing_id=corgi.id,
        buyer_id=users[1].id,
        seller_id=corgi.owner_id,
        created_at=moment - timedelta(hours=6),
        updated_at=moment - timedelta(hours=3),
    )
    db.add(corgi_chat)
    db.flush()
    db.add(
        Message(
            conversation_id=corgi_chat.id,
            sender_id=users[1].id,
            body="Здравствуйте! Щенок корги ещё продаётся? Можно посмотреть на выходных.",
            created_at=moment - timedelta(hours=5),
            read_at=moment - timedelta(hours=4),
        )
    )
    db.add(
        Message(
            conversation_id=corgi_chat.id,
            sender_id=corgi.owner_id,
            body="Да, три месяца, прививки есть. Напишите, когда удобно приехать в Москву.",
            created_at=moment - timedelta(hours=3),
            read_at=None,
        )
    )
    painting = lots[10]
    lot_chat = Conversation(
        lot_id=painting.id,
        buyer_id=users[2].id,
        seller_id=painting.owner_id,
        created_at=moment - timedelta(hours=2),
        updated_at=moment - timedelta(hours=1),
    )
    db.add(lot_chat)
    db.flush()
    db.add(
        Message(
            conversation_id=lot_chat.id,
            sender_id=users[2].id,
            body="Добрый день! Подскажите размеры картины «Набережная» до ставки.",
            created_at=moment - timedelta(hours=1),
            read_at=None,
        )
    )
    db.commit()


def clear_all(db: Session, *, keep_admin_files: bool = False) -> None:
    """Сброс стенда не трогает admin_files: это хранилище администратора, не сид.

    Внешнего ключа на users нет, иначе TRUNCATE users CASCADE стёр бы файлы.
    """

    clear_upload_dir()
    tables = [
        "messages",
        "conversations",
        "listing_favorites",
        "listing_images",
        "listings",
        "listing_categories",
        "watchlist",
        "bids",
        "lot_images",
        "lots",
        "login_attempts",
        "sessions",
        "categories",
        "users",
    ]
    if not keep_admin_files:
        tables.insert(0, "admin_folders")
        tables.insert(0, "admin_files")
        tables.insert(0, "admin_file_chunks")
    bind = db.get_bind()
    if bind.dialect.name == "sqlite":
        for table in tables:
            db.execute(text(f"DELETE FROM {table}"))
        exists = db.execute(text("SELECT name FROM sqlite_master WHERE name='sqlite_sequence'")).first()
        if exists:
            if keep_admin_files:
                db.execute(
                    text(
                        "DELETE FROM sqlite_sequence WHERE name NOT IN "
                        "('admin_files', 'admin_folders', 'admin_file_chunks')"
                    )
                )
            else:
                db.execute(text("DELETE FROM sqlite_sequence"))
        db.commit()
    else:
        db.execute(text("TRUNCATE TABLE " + ", ".join(tables) + " RESTART IDENTITY CASCADE"))
        db.commit()


def reset_database(db: Session) -> None:
    clear_all(db, keep_admin_files=True)
    seed(db)
    sync_admin(db)
