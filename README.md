# Gaze

Gaze показывает, сколько времени вы провели в каждом приложении Windows. История хранится на вашем сервере.

## 1. Установите сервер

Подключитесь по SSH к серверу Linux с Docker и Docker Compose. Выполните команду с правами администратора.

```bash
curl -fsSL https://raw.githubusercontent.com/shamukhametovrk/Gaze/main/deploy/install.sh | sudo bash
```

Выберите порт и задайте пароль. [Настройте домен и HTTPS](https://shamukhametovrk.github.io/Gaze/guide/server/). Веб-интерфейс уже входит в установку.

## 2. Подключите Windows

[Скачать Gaze для Windows x64](https://github.com/shamukhametovrk/Gaze/releases/download/agent-v0.5.0/Gaze-Setup-0.5.0-x64.exe) · [Как установить](https://shamukhametovrk.github.io/Gaze/guide/windows/)

Откройте Gaze после установки. Нажмите **Разрешить**, чтобы записывать названия приложений и время работы. Введите адрес сайта (например, `https://gaze.example.org`) и пароль.

![Окно Gaze после подключения к серверу](docs/assets/product/windows-agent.png)

## 3. Посмотрите свой день

Переключитесь между двумя приложениями. [Войдите на свой сайт](https://shamukhametovrk.github.io/Gaze/guide/web/) и откройте **Мой день**. После отправки данных обновите страницу. Выберите отрезок на шкале, чтобы увидеть его длительность.

![Шкала дня и время работы в приложениях](docs/assets/product/my-day.png)

[Как читать шкалу и сравнивать приложения →](https://shamukhametovrk.github.io/Gaze/guide/usage/) · [Документация](https://shamukhametovrk.github.io/Gaze/)
