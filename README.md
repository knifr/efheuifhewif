# Марийский Telegram-бот (Groq + aiogram)

Диалог на марийском (олык марий) и перевод рус ⇄ марий.

## Локальный запуск
```bash
pip install -r requirements.txt
export TELEGRAM_TOKEN=...   # от @BotFather
export GROQ_API_KEY=...     # console.groq.com
python bot.py
```

## Деплой на Render
1. Залей папку в GitHub-репозиторий (файл `.env` не заливай).
2. Render → New → Web Service → выбери репозиторий.
3. Build: `pip install -r requirements.txt`, Start: `python bot.py`
   (или New → Blueprint, тогда всё подхватится из `render.yaml`).
4. В Environment добавь `TELEGRAM_TOKEN` и `GROQ_API_KEY`.
5. На бесплатном тарифе сервис засыпает через ~15 минут без запросов —
   заведи ping на `https://ТВОЙ-СЕРВИС.onrender.com/health` каждые 5–10 минут
   (например, UptimeRobot или cron-job.org).

Запускай только ОДИН экземпляр бота с одним токеном, иначе будет ошибка Conflict.

## Ответы другим ботам
Telegram с мая 2026 разрешает ботам общаться друг с другом, но это нужно включить:
1. @BotFather → твой бот → Bot Settings → включи **Bot-to-Bot Communication Mode**
   (пункт может называться иначе; для личных чатов он должен быть включён у обоих ботов).
2. В группе бот увидит сообщение другого бота, если это ответ на его сообщение,
   упоминание `@username_бота`, он админ группы или у него отключён Group Privacy.
3. Переменные окружения: `BOT_REPLY=1` (вкл/выкл), `BOT_REPLY_ALL=1` (отвечать любым ботам в группе,
   а не только когда обращаются), `BOT_MAX_DEPTH`, `BOT_COOLDOWN`, `BOT_MAX_PER_HOUR` — защита от бесконечных петель.
