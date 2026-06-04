# Аутентификация

Платформа поддерживает простую систему пользователей с двумя ролями: `admin` и `user`.

## Архитектура

- **Хеширование**: bcrypt через passlib
- **Токены**: JWT (HS256) через python-jose
- **Хранение**: HTTPOnly cookie `oati_token` (защищён от XSS)
- **Время жизни**: 8 часов (настраивается через `JWT_EXPIRE_MINUTES`)

## Режимы работы

Контролируется env-переменной `AUTH_REQUIRED`:

| Режим | Поведение |
|---|---|
| `AUTH_REQUIRED=false` (default, dev) | GET endpoints публичные. Защищены только импорт, удаление, пересчёт. |
| `AUTH_REQUIRED=true` (для прода) | Любой запрос (включая просмотр дашборда) требует логина. |

## Создание первого админа

После первого деплоя БД пустая — нужно создать админа через CLI:

```bash
# Локально через docker compose
docker compose exec backend python -m app.scripts.create_user \
    --username admin \
    --password "СтрогоНадёжныйПароль123" \
    --role admin \
    --full-name "Иванов Иван Иванович"
```

Или интерактивно (запрашивает пароль с клавиатуры, не показывая):

```bash
docker compose exec backend python -m app.scripts.create_user --username admin --role admin
```

После этого можно зайти через UI: кнопка 👤 в шапке справа → логин/пароль.

## Создание обычных пользователей

```bash
docker compose exec backend python -m app.scripts.create_user \
    --username petrov \
    --password "his-password" \
    --role user \
    --full-name "Петров П.П." \
    --email petrov@oati.ru
```

С привязкой к округу (для будущего ACL — пока влияет только на отображение в UI):
```bash
docker compose exec backend python -m app.scripts.create_user \
    --username vao_inspector \
    --password "..." \
    --role user \
    --district-code ВАО
```

## Сброс пароля

```bash
docker compose exec backend python -m app.scripts.create_user \
    --username petrov \
    --password "new-password" \
    --reset
```

## Конфигурация

| Env | Default | Что |
|---|---|---|
| `SECRET_KEY` | (dev fallback) | JWT secret. **Обязательно в проде!** Генерация: `python -c "import secrets; print(secrets.token_hex(32))"` |
| `JWT_EXPIRE_MINUTES` | `480` (8ч) | Время жизни токена |
| `AUTH_REQUIRED` | `false` | `true` = закрытый режим |
| `COOKIE_SECURE` | `false` | `true` = cookie только по HTTPS (для прода) |

В Render.com / Supabase / любом хостинге задаются в Environment Variables.

## Что защищено

| Endpoint | Требует |
|---|---|
| `POST /api/auth/login` | (никого) |
| `POST /api/auth/logout` | (никого) |
| `GET /api/auth/me` | user |
| `GET /api/auth/status` | (никого, но возвращает user) |
| `POST /api/import/file` | **admin** |
| `POST /api/import/demo` | **admin** |
| `POST /api/import/mos` | **admin** |
| `POST /api/objects/recompute-geo` | **admin** |
| `POST /api/objects/recompute-clusters` | **admin** |
| `DELETE /api/objects/` | **admin** |
| Все GET (`stats`, `geojson`, `agg/*`) | (зависит от `AUTH_REQUIRED`) |

## Frontend

Виджет пользователя справа в шапке:
- Не залогинен → кнопка 👤 (login)
- Залогинен → ФИО + роль + кнопка ⏻ (logout)

При получении 401 на любом запросе — автоматически открывается окно логина.

## Безопасность

✅ Пароли никогда не хранятся в plaintext (bcrypt с salt)
✅ Cookie HTTPOnly — недоступна для JS (защита от XSS-кражи)
✅ `samesite=lax` — защита от CSRF на cross-site навигации
✅ Одинаковое сообщение при неверном логине и неверном пароле — не разглашаем существование пользователя
✅ Failed logins логируются (для пост-инцидентного аудита)
✅ Rate limiting на `/login` — защита от перебора паролей

### Rate limiting

После `LOGIN_MAX_ATTEMPTS` неудачных попыток с одного IP за `LOGIN_WINDOW_SECONDS`
вход блокируется с кодом 429 и сообщением «Повторите через N сек».
Успешный вход сбрасывает счётчик. Лимит считается по IP (с учётом
`X-Forwarded-For` за прокси).

| Env | Default | Что |
|---|---|---|
| `LOGIN_MAX_ATTEMPTS` | `10` | Попыток за окно |
| `LOGIN_WINDOW_SECONDS` | `300` | Окно (5 минут) |

**Ограничение**: счётчик in-memory, не разделяется между воркерами. При
`gunicorn -w N` эффективный лимит × N. Для одного контейнера ОАТИ это ок.
Для масштабирования — Redis-backend через тот же интерфейс `check_rate_limit`.

⚠️ TODO для прода:
- 2FA через TOTP
- Восстановление пароля по email — нужен SMTP

## Что НЕ сделано

- **CSRF tokens** — формально нужны, но в текущей реализации защищает `samesite=lax`.
- **Refresh tokens** — пока один access-токен на 8 часов. После истечения нужен полный re-login.
- **2FA** — попозже.
- **OAuth через mos.ru** — у Мосгорпорта нет публичного OAuth-провайдера, делать смысла нет.
