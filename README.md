# Subscription Tracker Bot

Личный Telegram-бот для учёта подписок. Показывает ближайшие списания и группирует расходы по валюте и периодичности. Работает в личном чате с одним пользователем.

## Запуск через Docker Compose

```sh
git clone https://github.com/BIackFIame/subscription-tracker-bot.git
cd subscription-tracker-bot
cp example.env .env
mkdir -p secrets data
```

1. Запишите свой числовой идентификатор Telegram в `ALLOWED_USER_ID` в файле `.env`.
2. Создайте `secrets/BOT_TOKEN` и запишите в него только токен от [@BotFather](https://t.me/BotFather). Compose подключает его как `/run/secrets/bot_token`.
3. Запустите контейнер и проверьте журнал.

```sh
docker compose up -d --build
docker compose logs -f subscription-tracker-bot
```

SQLite хранит данные в `./data/subscriptions.db`. Для резервной копии остановите бота и скопируйте каталог `data`.

## Пример

Отправьте `/add`, введите название, сумму `9,99`, выберите EUR, укажите дату в формате `YYYY-MM-DD` и выберите `monthly`. Затем отправьте `/upcoming 3`.

| Команда | Действие |
| --- | --- |
| `/start`, `/help` | Справка |
| `/add`, `/cancel` | Начать или прервать добавление |
| `/list` | Показать подписки и их ID |
| `/upcoming [N]` | Показать до N ближайших списаний, включая сегодняшние. По умолчанию 10, максимум 50 |
| `/summary` | Сгруппировать суммы по валюте и частоте без конвертации |
| `/delete 3` | Удалить подписку с ID 3 |

Поддерживаются USD, EUR, BYN и RUB. Периоды — день, неделя, месяц и год. Для подписки с 31 января февральское списание приходится на последний день февраля, мартовское — снова на 31-е.

## Локальный запуск и тесты

В окружении Python 3.11 выполните следующие команды.

```sh
python -m pip install -r requirements.txt
python -m unittest -v
```

[Тесты](test_main.py) используют временную базу SQLite. Для запуска через `python main.py` передайте переменные окружения `BOT_TOKEN`, `ALLOWED_USER_ID` и `SUBS_DB=./data/subscriptions.db`. При запуске без Compose программа не читает `.env` автоматически.
