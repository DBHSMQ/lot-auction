# Лот

Учебная доска объявлений с отдельным аукционом. Интерфейс на русском. Главная — поиск и разделы в духе Авито: фиксированная цена, город, состояние, фото и профиль продавца. Аукцион со ставками остаётся своим разделом. Рядом лежит REST API со схемой OpenAPI.

Правила с точными границами — в [PLAN.md](PLAN.md). На самом сайте они повторены на странице «Правила».

Playwright-тесты в репозиторий не входят: стенд для них готовится отдельно.

## Как устроено

- Backend: Python, FastAPI, SQLAlchemy, Alembic.
- Страницы: Jinja2 и немного JS. У интерактивных элементов стабильные `data-testid`.
- База: PostgreSQL в Docker или на хостинге. Для быстрого локального запуска есть SQLite.
- Деньги — целые рубли. В базе время в UTC, на страницах — Europe/Moscow.
- Сессия — cookie `lot_session` (HttpOnly, 7 суток) и строка в таблице `sessions`.
- CSRF: cookie `lot_csrf` и то же значение в поле `csrf_token` или заголовке `X-CSRF-Token`. Перед первым POST нужен любой GET, чтобы cookie появилась. Пути `/api/testing/*` от CSRF освобождены.

## Учётные записи после сида

| Email | Пароль | Роль |
| --- | --- | --- |
| admin@test.local | Admin12345 | администратор |
| user1@test.local | User12345 | Анна Ковалёва |
| user2@test.local | User12345 | Борис Левин |
| blocked@test.local | User12345 | заблокирован |

После сброса id начинаются с 1: администратор 1, Анна 2, Борис 3, Глеб 4. Категории аукциона 1–6: Электроника, Коллекционирование, Дом и сад, Одежда, Спорт, Искусство. Лотов 16, активных в каталоге аукциона 15, на странице 8.

Объявлений 36: 32 активных, 2 проданных, 2 в архиве. Разделы доски свои, иерархические: 8 корневых и 24 подраздела (Транспорт, Недвижимость, Электроника, Личные вещи, Для дома, Хобби, Животные, Услуги). Подробные таблицы — в PLAN.md.

## Локально на SQLite

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -m app.cli init
python -m app.cli serve
```

Сайт: http://127.0.0.1:8471  
Схема API: http://127.0.0.1:8471/docs  
Файл базы: `data/lot.db`

`init` создаёт таблицы и один раз наполняет пустую базу. Повторный запуск сид не затирает.

## Локально с PostgreSQL

Нужны Docker и Docker Compose.

```bash
docker compose up --build
```

Сайт на хосте: http://127.0.0.1:8471 (внутри контейнера приложение слушает 8080).  
Postgres на хосте: `localhost:54329`, база `lot`, пользователь `lot`, пароль `lot`.

```text
postgresql+psycopg://lot:lot@localhost:54329/lot
```

Только база, а приложение на своей машине:

```bash
docker compose up -d db
export DATABASE_URL=postgresql+psycopg://lot:lot@localhost:54329/lot
export ENABLE_TEST_ENDPOINTS=1
python -m app.cli init
python -m app.cli serve
```

Ссылки `postgres://` и `postgresql://` приложение само переписывает в `postgresql+psycopg://`.

## Переменные окружения

| Переменная | По умолчанию | Смысл |
| --- | --- | --- |
| `DATABASE_URL` | `sqlite:///./data/lot.db` | база |
| `SECRET_KEY` | dev-значение | запасной секрет; на хосте задайте длинную случайную строку |
| `PORT` | `8471` | порт HTTP. На Fly и в Docker-образе — 8080 |
| `ENABLE_TEST_ENDPOINTS` | `0` | `1` открывает сброс, expire и снимок базы |
| `SEED_ON_START` | `1` | при старте засеять пустую базу |
| `PROFILE_SAVE_DELAY_MS` | `1000` | искусственная пауза сохранения профиля |
| `UPLOAD_DIR` | `./data/uploads` | файлы фото |
| `BCRYPT_ROUNDS` | `12` | стоимость хеша пароля |
| `PAGE_SIZE` | `8` | размер страницы каталога |

Тестовые маршруты при выключенном флаге отвечают 404:

- `POST /api/testing/reset` — очистить и заново засеять
- `POST /api/testing/lots/{id}/expire` — закрыть лот, как будто время вышло
- `GET /api/testing/snapshot` — пользователи, категории, лоты, ставки, избранное лотов, разделы объявлений, объявления и избранное объявлений, без хешей паролей

Та же очистка из консоли, тоже только с флагом:

```bash
ENABLE_TEST_ENDPOINTS=1 python -m app.cli reset
```

На публичном стенде флаг лучше держать включённым, только если ссылкой пользуется команда: сброс доступен любому, кто знает URL. Это учебный стенд, не боевой аукцион.

Фото, которые загрузил пользователь, лежат на диске процесса. На Fly, Render и Railway диск эфемерный: после передеплоя эти файлы пропадают, строки в базе остаются. Картинки сида лежат в `static/seed/` и отдаются как `/static/seed/...`, поэтому переживают перезапуск. Источники и лицензии — в `static/seed/CREDITS.md`. Если файла сида нет, подставляется запасная обложка.

## Команды

```bash
python -m app.cli init      # миграции и сид, если база пустая
python -m app.cli upgrade   # только миграции
python -m app.cli seed      # сид, если пользователей ещё нет
python -m app.cli reset     # полная пересборка данных
python -m app.cli serve     # миграции, сид и сервер
pytest                      # короткие проверки API, без Playwright
```

При старте `serve` сам ждёт PostgreSQL, накатывает Alembic и при `SEED_ON_START=1` наполняет пустую базу. Отдельный демон закрытия лотов не нужен: просроченные лоты закрываются, когда их читают каталог, карточка или live-опрос.

## Схема базы

```text
users ||--o{ sessions : хранит
users ||--o{ lots : выставляет
users ||--o{ bids : делает
users ||--o{ watchlist : сохраняет
users ||--o{ listings : публикует
users ||--o{ listing_favorites : отмечает
categories ||--o{ lots : группирует
listing_categories ||--o{ listing_categories : делит на подразделы
listing_categories ||--o{ listings : группирует
lots ||--o{ bids : получает
lots ||--o| lot_images : иллюстрирует
lots ||--o{ watchlist : попадает
listings ||--o{ listing_images : иллюстрирует
listings ||--o{ listing_favorites : попадает
login_attempts не ссылается на users: неудачный вход возможен и для неизвестного email
```

- `users` — email в нижнем регистре, хеш пароля, имя, роль `user` или `admin`, флаг блокировки.
- `sessions` — токен сессии и срок.
- `login_attempts` — неудачные входы для лимита 5 попыток за 15 минут.
- `categories` — имя, нормализованное имя, slug, видимость.
- `lots` — цены, шаг, текущая цена, число ставок, `duration_hours`, `ends_at`, статус `active` или `finished`, нормализованные название и описание для поиска.
- `bids` — сумма и автор.
- `lot_images` — одно фото на лот: имя файла, тип, размер.
- `watchlist` — пара пользователь + лот.
- `listing_categories` — дерево разделов объявлений: имя, slug, родитель, порядок.
- `listings` — цена, город, состояние `new` или `used`, статус `active`, `sold` или `archived`, нормализованные название, описание и город.
- `listing_images` — до 8 фото на объявление.
- `listing_favorites` — пара пользователь + объявление.

Проверка из теста: подключиться по `DATABASE_URL` и сделать `SELECT`, либо взять `GET /api/testing/snapshot`, когда флаг включён.

## Публикация

Из этой среды выложить сайт на хостинг нельзя: нет аккаунта Fly, Railway или Render. Ниже путь без GitHub — Fly.io собирает образ из локальной папки. Репозиторий на GitHub для этого не обязателен.

Почему Fly: есть Dockerfile, деплой командой `fly deploy` с компьютера, и управляемый Postgres. На бесплатном плане организации один кластер Developer стоит $4 в месяц и входит в $5 ежемесячного кредита после привязки карты. Без карты даётся разовый кредит $1 на 7 дней — его хватит только посмотреть, что сайт открывается. Машину приложения лучше держать одну: `fly deploy --ha=false`.

1. Поставить [flyctl](https://fly.io/docs/flyctl/install/) версии не ниже 0.5.15 и войти: `fly auth signup` или `fly auth login`.
2. В каталоге проекта создать приложение, не деплоя его сразу. Если имя `lot-auction` занято, возьмите другое и поправьте `app` в `fly.toml`.

   ```bash
   fly apps create lot-auction
   ```

3. Создать Postgres плана Developer и привязать его к приложению. `fly mpg create` спросит имя и регион, затем напечатает id кластера. `attach` запишет секрет `DATABASE_URL`.

   ```bash
   fly mpg create --plan dev-256
   fly mpg attach <cluster-id> -a lot-auction
   ```

   Id также виден в `fly mpg list`. Нужен flyctl 0.5.15 или новее: `fly version upgrade`.
4. Задать секрет приложения. `DATABASE_URL` уже есть.

   ```bash
   fly secrets set SECRET_KEY="$(openssl rand -hex 32)" -a lot-auction
   ```

5. Выложить одну машину. `fly.toml` уже задаёт порт 8080, сид и тестовые маршруты.

   ```bash
   fly deploy --ha=false
   ```

6. Открыть адрес, который напечатает Fly, обычно `https://lot-auction.fly.dev`. Проверка: `/api/health` отвечает `{"status":"ok","database":"ok"}`, на главной видны разделы и свежие объявления, на `/auction` — лоты Анны и Бориса.

Кластер Developer засыпает через 15 минут без соединений и просыпается на следующем запросе, иногда до 25 секунд. У приложения таймаут соединения 30 секунд и маленький пул (3 + 2), потому что на этом плане не больше 20 соединений и нет PgBouncer.

Повторный деплой — снова `fly deploy --ha=false`. Сброс данных на уже запущенном стенде: `POST https://<адрес>/api/testing/reset`.

Если позже появится другой git-хостинг, тот же Dockerfile подхватывают Railway (`railway up` из папки проекта) и Render (Blueprint или Docker). Им тоже нужны `DATABASE_URL`, `SECRET_KEY` и `PORT`, который хост подставляет сам. Команда старта: `python -m app.cli serve`.
