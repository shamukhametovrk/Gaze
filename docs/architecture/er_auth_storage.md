# [ER] Хранилище авторизации

Целевая модель SQLite.

```mermaid
erDiagram
    direction LR
    OWNER_ACCOUNT ||--o{ COLLECTORS : "владеет"
    OWNER_ACCOUNT ||--o{ AUTH_SESSIONS : "имеет"
    COLLECTORS |o--o{ AUTH_SESSIONS : "использует"

    OWNER_ACCOUNT {
        INTEGER owner_id PK
        TEXT password_hash
        TEXT created_at
        TEXT password_changed_at
    }

    COLLECTORS {
        TEXT collector_id PK
        INTEGER owner_id FK
        TEXT collector_type
        TEXT name UK
    }

    AUTH_SESSIONS {
        TEXT session_id PK
        INTEGER owner_id FK
        TEXT token_hash UK
        TEXT client_type
        TEXT collector_id FK
        TEXT created_at
        TEXT last_used_at
        TEXT expires_at
        TEXT revoked_at
    }
```

## Ограничения

- Владелец один (`owner_id = 1`). Пароль и токены хранятся в виде хешей. Время указано в UTC.
- `collector_id` — постоянный UUID экземпляра. Имя уникально в учётной записи. Переименование сохраняет UUID. Завершение последней сессии сохраняет запись сборщика.
- При первом входе сервер предлагает имя по типу сборщика и порядковому номеру. При повторном входе использует сохранённое имя.
- Сессия сборщика относится к тому же владельцу, что и сборщик. Сессия веб-клиента не связана со сборщиком.
- `revoked_at` пусто до отзыва сессии.

| `collector_type` | `client_type` сессии | `collector_id` сессии |
|---|---|---|
| `windows_agent` | `windows_agent` | Обязателен |
| `android` | `android` | Обязателен |
| `chrome`, `edge` | `browser_extension` | Обязателен |
| — | `web` | `NULL` |
