# [ER] Хранилище активности

Целевая модель ClickHouse. Сборщики хранятся в [SQLite](er_auth_storage.md). Связь по UUID проверяет сервер.

```mermaid
erDiagram
    direction LR

    COLLECTORS ||..o{ ACTIVITY_INTERVALS : "источник"

    COLLECTORS {
        UUID collector_id PK
        TEXT name
    }

    ACTIVITY_INTERVALS {
        UUID interval_id
        UInt64 revision
        UUID collector_id
        String source
        String target_type
        String target_id
        String measurement_basis
        DateTime64 started_at
        DateTime64 ended_at
        String end_reason
        DateTime64 received_at
    }
```

## Поля

- `interval_id` — UUIDv4 непрерывного интервала.
- `revision` — номер версии с единицы. Ноль зарезервирован для прежних записей без версий.
- `collector_id` — UUID сборщика из сессии. Имя в интервал не записывается.
- `target_id` — для Windows имя исполняемого файла без пути в нижнем регистре, для Android имя пакета, для браузера hostname в нижнем регистре с поддоменами, без пути, параметров и фрагмента.
- `started_at` и `ended_at` — время начала и конца интервала.
- `received_at` — время одного из приёмов события сервером.

## Ограничения

- При приёме `source` и `collector_id` должны совпадать с типом клиента и UUID сборщика в сессии.
- Одинаковые `(interval_id, revision)` с одинаковым содержимым подтверждаются повторно. Конфликт содержимого отклоняется.
- Версии одного интервала сохраняют все поля, кроме `revision`, `ended_at`, `end_reason` и серверного `received_at`. При росте версии окончание не убывает.
- Для версий с единицы `periodic_flush` означает промежуточную запись. Остальные причины завершают интервал, включая `day_boundary` в местную полночь. Окончание может совпасть с предыдущей отметкой.
- Записи версии 0 считаются завершёнными независимо от причины. Прежние минутные записи не объединяются автоматически.
- История хранится бессрочно. Завершение сессии и смена пароля её не удаляют.
- Времена хранятся в UTC.
- `started_at < ended_at`. Ограничение 60 секунд относится к периоду фиксации версии. Длительность вычисляется по фактическим границам в UTC.
- Интервалы разных экземпляров сборщиков независимы и могут пересекаться, в том числе на одном устройстве.

Допустимые сочетания источника, типа объекта и способа измерения:

| `source` | `target_type` | `measurement_basis` |
| --- | --- | --- |
| `android` | `application` | `android_app_foreground` |
| `browser_extension` | `website` | `active_tab_in_focused_window` |
| `windows_agent` | `application` | `windows_foreground_process` |

Причина завершения `end_reason` принимает одно из значений:

- `day_boundary` · `periodic_flush` · `target_changed` · `target_closed` · `browser_closed` · `focus_lost`
- `screen_off` · `device_locked` · `system_sleep`
- `session_ended` · `collector_stopped` · `permission_revoked`
- `unknown`
