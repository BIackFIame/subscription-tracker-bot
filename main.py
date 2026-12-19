import os
import sqlite3
import logging
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from telegram import Update
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    Application, CommandHandler, MessageHandler, ContextTypes, filters
)

# -------------------- Конфигурация и безопасность --------------------
DB_PATH = os.getenv("SUBS_DB", "/app/data/subscriptions.db")

def _load_bot_token() -> str:
    secret_path = "/run/secrets/bot_token"
    if os.path.exists(secret_path):
        with open(secret_path, "r", encoding="utf-8") as f:
            token = f.read().strip()
            if token:
                return token
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("Укажите BOT_TOKEN или docker secret bot_token.")
    return token

BOT_TOKEN = _load_bot_token()
ALLOWED_USER_ID = int(os.environ["ALLOWED_USER_ID"])

# Минимум логов
logging.basicConfig(level=logging.WARNING)

SUPPORTED_CURRENCIES = {"USD", "EUR", "BYN", "RUB"}
SUPPORTED_FREQUENCIES = {"daily", "weekly", "monthly", "yearly"}

MONTHS_IN_YEAR = Decimal("12")
AVG_WEEKS_IN_MONTH = Decimal("4.3482142857")  # 365/7/12
AVG_DAYS_IN_MONTH = Decimal("30.4375")        # 365/12

# -------------------- База --------------------
def init_db() -> None:
    directory = os.path.dirname(DB_PATH)
    if directory:
        os.makedirs(directory, mode=0o700, exist_ok=True)

    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            amount TEXT NOT NULL,
            currency TEXT NOT NULL,
            start_date TEXT NOT NULL,
            frequency TEXT NOT NULL CHECK (frequency IN ('daily','weekly','monthly','yearly')),
            created_at TEXT DEFAULT (DATE('now'))
        )
        """
    )
    conn.commit()
    conn.close()

    try:
        os.chmod(DB_PATH, 0o600)
    except Exception:
        pass

# -------------------- Утилиты --------------------
def to_decimal(val: str) -> Decimal:
    return Decimal(val.replace(",", ".").strip())

def parse_date(s: str) -> date:
    y, m, d = map(int, s.split("-"))
    return date(y, m, d)

def next_charge(start: date, freq: str, today: date) -> date:
    if today <= start:
        return start
    d = start
    if freq == "daily":
        return today
    if freq == "weekly":
        weeks = ((today - d).days + 6) // 7
        return d + timedelta(days=weeks * 7)
    if freq == "monthly":
        y, m = d.year, d.month
        while True:
            m += 1
            if m == 13:
                m, y = 1, y + 1
            try:
                cand = date(y, m, d.day)
            except ValueError:
                # последний день месяца
                cand = date(y, m + 1, 1) - timedelta(days=1) if m < 12 else date(y + 1, 1, 1) - timedelta(days=1)
            if cand >= today:
                return cand
    if freq == "yearly":
        y = d.year + 1
        while True:
            try:
                cand = date(y, d.month, d.day)
            except ValueError:
                cand = date(y, 3, 1) - timedelta(days=1)  # 28/29 feb fallback
            if cand >= today:
                return cand
            y += 1
    return start

# -------------------- DB helpers --------------------
def add_sub(user: int, name: str, amount: Decimal, currency: str, start: date, freq: str) -> int:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(
        "INSERT INTO subscriptions (user_id,name,amount,currency,start_date,frequency) VALUES (?,?,?,?,?,?)",
        (user, name, str(amount), currency, start.isoformat(), freq),
    )
    conn.commit()
    rid = cur.lastrowid
    conn.close()
    return rid

def list_subs(user: int):
    conn = sqlite3.connect(DB_PATH)
    rows = conn.execute(
        "SELECT id,name,amount,currency,start_date,frequency FROM subscriptions WHERE user_id=? ORDER BY id",
        (user,),
    ).fetchall()
    conn.close()
    return rows

def delete_sub(user: int, sub_id: int) -> bool:
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("DELETE FROM subscriptions WHERE user_id=? AND id=?", (user, sub_id))
    deleted = cur.rowcount > 0
    conn.commit()
    conn.close()
    return deleted

# ---------- Inline keyboards ----------

def currency_keyboard():
    rows = [[InlineKeyboardButton(c, callback_data=f"cur|{c}") for c in ("USD", "EUR")],
            [InlineKeyboardButton(c, callback_data=f"cur|{c}") for c in ("BYN", "RUB")]]
    return InlineKeyboardMarkup(rows)


def frequency_keyboard():
    rows = [[InlineKeyboardButton("daily",   callback_data="freq|daily"),
             InlineKeyboardButton("weekly",  callback_data="freq|weekly")],
            [InlineKeyboardButton("monthly", callback_data="freq|monthly"),
             InlineKeyboardButton("yearly",  callback_data="freq|yearly")]]
    return InlineKeyboardMarkup(rows)

# -------------------- Хэндлеры --------------------
HELP_TEXT = (
    "Приватный бот учёта подписок.\n\n"
    "Команды:\n"
    "  /add  — добавить подписку (диалог).\n"
    "  /list — список подписок.\n"
    "  /delete <ID> — удалить подписку.\n"
    "  /summary — расходы по валютам и частоте.\n"
    "  /upcoming [N] — ближайшие списания (по умолчанию 10).\n"
    "  /cancel — отменить текущий диалог.\n"
)

async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(HELP_TEXT)

cmd_help = cmd_start

# ---------- Диалог /add ----------
ADD_STEPS = [
    "Введите *название* подписки:",
    "Введите *сумму* (число):",
    "Выберите *валюту*:",
    "Введите *дату начала* YYYY-MM-DD:",
    "Выберите *частоту*:",
]

async def cmd_add(update: Update, context: ContextTypes.DEFAULT_TYPE):
    # сбрасываем состояние диалога
    context.user_data["add_state"] = {"step": 0}
    await update.message.reply_text(ADD_STEPS[0], parse_mode=ParseMode.MARKDOWN)

async def add_conversation(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if "add_state" not in context.user_data:
        return  # не в диалоге

    state = context.user_data["add_state"]
    step = state["step"]
    text = update.message.text.strip()

    try:
        if step == 0:
            state["name"] = text
            state["step"] = 1
            await update.message.reply_text(ADD_STEPS[1], parse_mode=ParseMode.MARKDOWN)
            return
        if step == 1:
            amount = to_decimal(text)
            if not amount.is_finite() or amount <= 0:
                raise ValueError
            state["amount"] = str(amount)
            state["step"] = 2
            await update.message.reply_text(ADD_STEPS[2], reply_markup=currency_keyboard(), parse_mode=ParseMode.MARKDOWN)
            return
        if step == 2:
            return
        if step == 3:
            start = parse_date(text)
            state["start"] = start.isoformat()
            state["step"] = 4
            await update.message.reply_text(ADD_STEPS[4], reply_markup=frequency_keyboard(), parse_mode=ParseMode.MARKDOWN)
            return
        if step == 4:
            return
    except (InvalidOperation, ValueError):
        await update.message.reply_text("Некорректный ввод, попробуйте ещё раз.")
        return

# ---------- Callback handlers ----------
async def cb_currency(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.from_user.id != ALLOWED_USER_ID:
        return
    data = query.data.split("|", 1)
    if len(data) != 2 or data[0] != "cur" or data[1] not in SUPPORTED_CURRENCIES:
        return
    state = context.user_data.get("add_state")
    if not state or state.get("step") != 2:
        await query.edit_message_text("Неожиданный выбор валюты.")
        return
    state["currency"] = data[1]
    state["step"] = 3
    await query.edit_message_text(f"Валюта выбрана: {data[1]}\n{ADD_STEPS[3]}")

async def cb_frequency(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    if query.from_user.id != ALLOWED_USER_ID:
        return
    data = query.data.split("|", 1)
    if len(data) != 2 or data[0] != "freq" or data[1] not in SUPPORTED_FREQUENCIES:
        return
    state = context.user_data.get("add_state")
    if not state or state.get("step") != 4:
        await query.edit_message_text("Неожиданный выбор частоты.")
        return
    state["freq"] = data[1]
    # завершаем добавление
    rid = add_sub(
        ALLOWED_USER_ID,
        state["name"],
        Decimal(state["amount"]),
        state["currency"],
        parse_date(state["start"]),
        state["freq"],
    )
    msg = (
        f"Добавлено: #{rid} {state['name']} {state['amount']} {state['currency']}\n"
        f"С {state['start']}, {state['freq']}."
    )
    await query.edit_message_text(msg)
    context.user_data.pop("add_state", None)

async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if context.user_data.pop("add_state", None):
        await update.message.reply_text("Диалог отменён.")
    else:
        await update.message.reply_text("Нет активного диалога.")

# ---------- Остальные команды ----------
async def cmd_list(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = list_subs(ALLOWED_USER_ID)
    if not rows:
        await update.message.reply_text("Подписок нет.")
        return
    lines = [f"#{rid} — {name} — {amount} {cur} — с {start} — {freq}" for rid, name, amount, cur, start, freq in rows]
    await update.message.reply_text("\n".join(lines))

async def cmd_delete(update: Update, context: ContextTypes.DEFAULT_TYPE):
    parts = update.message.text.split()
    if len(parts) != 2 or not parts[1].isdigit():
        await update.message.reply_text("Формат: /delete ID")
        return
    ok = delete_sub(ALLOWED_USER_ID, int(parts[1]))
    await update.message.reply_text("Удалено." if ok else "Не найдено или не ваше.")

async def cmd_summary(update: Update, context: ContextTypes.DEFAULT_TYPE):
    rows = list_subs(ALLOWED_USER_ID)
    if not rows:
        await update.message.reply_text("Подписок нет.")
        return

    # агрегируем по валюте и частоте
    totals = {cur: {f: Decimal("0") for f in SUPPORTED_FREQUENCIES} for cur in SUPPORTED_CURRENCIES}
    for _, _name, amount, cur, _start, freq in rows:
        totals[cur][freq] += Decimal(amount)

    lines = []
    for cur, inner in totals.items():
        if any(v > 0 for v in inner.values()):
            lines.append(f"*{cur}*:")
            for f in ("daily", "weekly", "monthly", "yearly"):
                if inner[f] > 0:
                    lines.append(f"  • {f}: {inner[f].quantize(Decimal('0.01'))}")
    await update.message.reply_text("\n".join(lines), parse_mode=ParseMode.MARKDOWN)

async def cmd_upcoming(update: Update, context: ContextTypes.DEFAULT_TYPE):
    parts = update.message.text.split()
    limit = 10
    if len(parts) == 2 and parts[1].isdigit():
        limit = min(50, max(1, int(parts[1])))

    rows = list_subs(ALLOWED_USER_ID)
    if not rows:
        await update.message.reply_text("Подписок нет.")
        return

    today = date.today()
    schedule = []
    for rid, name, amount, cur, start, freq in rows:
        nxt = next_charge(parse_date(start), freq, today)
        schedule.append((nxt, name, amount, cur, freq, rid))
    schedule.sort(key=lambda x: x[0])

    out = [
        f"{i}) {d.isoformat()} — #{rid} {name} — {amount} {cur} — {freq}"
        for i, (d, name, amount, cur, freq, rid) in enumerate(schedule[:limit], 1)
    ]
    text = "\n".join(out) if out else "Нет будущих списаний."
    await update.message.reply_text(text)

# -------------------- Неавторизованные --------------------
async def unauthorized(update: Update, context: ContextTypes.DEFAULT_TYPE):
    msg = update.effective_message
    if msg:
        await msg.reply_text("⛔ Приватный бот. Доступ запрещён.")

def main():
    init_db()
    app = Application.builder().token(BOT_TOKEN).build()

    # Разрешаем ТОЛЬКО приватный чат и ТОЛЬКО одного пользователя
    private_me = filters.ChatType.PRIVATE & filters.User(ALLOWED_USER_ID)

    # Всё остальное — отказ (раньше всех обработчиков)
    app.add_handler(MessageHandler(~private_me, unauthorized), group=0)

    # Команды
    app.add_handler(CommandHandler("start", cmd_start, filters=private_me, block=True))
    app.add_handler(CommandHandler("help", cmd_help, filters=private_me, block=True))
    app.add_handler(CommandHandler("add", cmd_add, filters=private_me, block=True))
    app.add_handler(CommandHandler("cancel", cmd_cancel, filters=private_me, block=True))
    app.add_handler(CommandHandler("list", cmd_list, filters=private_me, block=True))
    app.add_handler(CommandHandler("delete", cmd_delete, filters=private_me, block=True))
    app.add_handler(CommandHandler("summary", cmd_summary, filters=private_me, block=True))
    app.add_handler(CommandHandler("upcoming", cmd_upcoming, filters=private_me, block=True))

    # inline callback handlers
    app.add_handler(MessageHandler(private_me & filters.TEXT & (~filters.COMMAND), add_conversation), group=2)
    from telegram.ext import CallbackQueryHandler
    app.add_handler(CallbackQueryHandler(cb_currency,  pattern=r"^cur\|"))
    app.add_handler(CallbackQueryHandler(cb_frequency, pattern=r"^freq\|"))


    app.run_polling()

if __name__ == "__main__":
    main()
