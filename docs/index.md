# Gaze

Gaze — персональная система учёта времени использования приложений и сайтов. Сейчас реализованы сервер, веб-интерфейс и Windows-агент. Android-приложение и расширение браузера предусмотрены требованиями, но ещё не реализованы.

## Разделы документации

- [Описание продукта](product/description.md) — назначение и замысел Gaze.
- Use Cases — сценарии для [сервера](requirements/use_cases/server.md), [клиентов](requirements/use_cases/clients.md), [Windows-агента](requirements/use_cases/windows_agent.md), [учётной записи](requirements/use_cases/account.md) и [истории активности](requirements/use_cases/history.md).
- [SRS](requirements/srs.md) — требования к поведению и свойствам системы.
- [[C4] Контекст](architecture/c4_context.md) — взаимодействие пользователя с системой.
- [[C4] Контейнеры](architecture/c4_containers.md) — основной обзор устройства системы: клиенты, Backend, хранилища и потоки данных.
- [[ER] Хранилище авторизации](architecture/er_auth_storage.md) — структура учётной записи и сессий.
- [[ER] Хранилище активности](architecture/er_activity_storage.md) — структура интервалов активности и ограничения полей.
- [Backend API](architecture/backend_api.md) — HTTP-контракт в Swagger: авторизация, смена пароля, приём и чтение активности.
