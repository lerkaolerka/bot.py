import logging
import sqlite3
import asyncio
from datetime import datetime, timedelta
from typing import List, Dict
import requests
from bs4 import BeautifulSoup
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    filters,
    ContextTypes
)
from telegram.constants import ParseMode

# Отключаем логирование от httpx (убираем спам в консоли)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

# Настройка логирования только для нашего бота
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# Конфигурация
TOKEN = "8520151217:AAEjgzb06F6bct3dCc4Uxc-m3qUpkVmLJdg"  # Ваш токен
ADMIN_IDS = [1488714859]  # Ваш ID

# Константы для статусов посещаемости
ATTENDANCE_STATUS = {
    "Н": "Отсутствовал",
    "+": "Присутствовал",
    "Б": "Болеет",
    "З": "Заявление",
    "УП": "Уважительная причина",
    "О": "Опоздал"
}

# Символы для отображения статусов
STATUS_SYMBOLS = {
    "Н": "❌",
    "+": "✅",
    "Б": "🤒",
    "З": "📋",
    "УП": "⚠️",
    "О": "⏰",
    "?": "❓"
}


# Инициализация базы данных
def init_db():
    conn = sqlite3.connect('school_bot.db')
    c = conn.cursor()

    c.execute('''CREATE TABLE IF NOT EXISTS admins
                 (user_id INTEGER PRIMARY KEY, username TEXT, added_by INTEGER, added_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)''')

    c.execute('''CREATE TABLE IF NOT EXISTS students
                 (id INTEGER PRIMARY KEY AUTOINCREMENT,
                  name TEXT NOT NULL,
                  short_name TEXT UNIQUE NOT NULL)''')

    # Обновленная таблица для посещаемости с поддержкой 5 статусов (по одному на пару)
    c.execute('''CREATE TABLE IF NOT EXISTS attendance
                 (date TEXT NOT NULL,
                  student_id INTEGER,
                  pair_number INTEGER,  -- номер пары (1-5)
                  status TEXT NOT NULL,
                  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  updated_by INTEGER,
                  PRIMARY KEY (date, student_id, pair_number),
                  FOREIGN KEY (student_id) REFERENCES students (id))''')

    c.execute('''CREATE TABLE IF NOT EXISTS schedule
                 (date TEXT PRIMARY KEY,
                  schedule TEXT NOT NULL,
                  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  updated_by INTEGER)''')

    c.execute('''CREATE TABLE IF NOT EXISTS homework
                 (date TEXT PRIMARY KEY,
                  homework TEXT NOT NULL,
                  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  updated_by INTEGER)''')

    c.execute('''CREATE TABLE IF NOT EXISTS muted_users
                 (user_id INTEGER PRIMARY KEY,
                  muted_by INTEGER,
                  muted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  reason TEXT)''')

    # Таблица для хранения пар на конкретную дату
    c.execute('''CREATE TABLE IF NOT EXISTS daily_pairs
                 (date TEXT PRIMARY KEY,
                  pairs TEXT NOT NULL,
                  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                  updated_by INTEGER)''')

    # Добавляем начальных учеников
    default_students = [
        (1, "А.А"),
        (2, "А.Б"),
        (3, "А.У")
    ]
    for student_id, name in default_students:
        try:
            c.execute("INSERT OR IGNORE INTO students (id, name, short_name) VALUES (?, ?, ?)",
                      (student_id, name, name))
        except Exception as e:
            logger.error(f"Error adding student {name}: {e}")

    conn.commit()
    conn.close()
    logger.info("Database initialized successfully")


# Функции для работы с календарем
def fetch_calendar_dates() -> List[str]:
    """Получает даты из интернет-календаря"""
    dates = []
    for i in range(30):
        date = datetime.now() + timedelta(days=i)
        dates.append(date.strftime('%Y-%m-%d'))
    return dates


def is_admin(user_id: int) -> bool:
    """Проверяет, является ли пользователь администратором"""
    if user_id in ADMIN_IDS:
        return True

    try:
        conn = sqlite3.connect('school_bot.db')
        c = conn.cursor()
        c.execute("SELECT user_id FROM admins WHERE user_id = ?", (user_id,))
        result = c.fetchone()
        conn.close()
        return result is not None
    except Exception as e:
        logger.error(f"Error checking admin status: {e}")
        return False


def is_muted(user_id: int) -> bool:
    """Проверяет, забанен ли пользователь"""
    try:
        conn = sqlite3.connect('school_bot.db')
        c = conn.cursor()
        c.execute("SELECT user_id FROM muted_users WHERE user_id = ?", (user_id,))
        result = c.fetchone()
        conn.close()
        return result is not None
    except Exception as e:
        logger.error(f"Error checking mute status: {e}")
        return False


# Команда старт
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user = update.effective_user
    logger.info(f"User {user.id} started the bot")

    if is_muted(user.id):
        await update.message.reply_text("❌ Вы забанены и не можете использовать бота.")
        return

    # Очищаем состояние редактирования
    if 'editing_mode' in context.user_data:
        del context.user_data['editing_mode']

    await show_calendar(update, context)


async def show_calendar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Показывает календарь с датами"""
    dates = fetch_calendar_dates()

    keyboard = []
    row = []
    for i, date_str in enumerate(dates):
        date_obj = datetime.strptime(date_str, '%Y-%m-%d')
        button_text = date_obj.strftime('%d.%m')
        row.append(InlineKeyboardButton(button_text, callback_data=f"date_{date_str}"))

        if (i + 1) % 5 == 0:
            keyboard.append(row)
            row = []

    if row:
        keyboard.append(row)

    reply_markup = InlineKeyboardMarkup(keyboard)

    text = "📅 Выберите дату:"

    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=reply_markup)
    else:
        await update.message.reply_text(text, reply_markup=reply_markup)


# Обработчик выбора даты
async def date_selected(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    date_str = query.data.replace('date_', '')
    context.user_data['selected_date'] = date_str
    logger.info(f"User {query.from_user.id} selected date {date_str}")

    # Получаем данные для этой даты
    conn = sqlite3.connect('school_bot.db')
    c = conn.cursor()

    c.execute("SELECT schedule FROM schedule WHERE date = ?", (date_str,))
    schedule_result = c.fetchone()

    c.execute("SELECT homework FROM homework WHERE date = ?", (date_str,))
    homework_result = c.fetchone()

    c.execute("SELECT pairs FROM daily_pairs WHERE date = ?", (date_str,))
    pairs_result = c.fetchone()

    conn.close()

    # Создаем клавиатуру с действиями
    keyboard = [
        [InlineKeyboardButton("📊 Посещаемость", callback_data="action_attendance")],
        [InlineKeyboardButton("📅 Расписание", callback_data="action_schedule")],
        [InlineKeyboardButton("📚 Домашнее задание", callback_data="action_homework")]
    ]

    if is_admin(query.from_user.id):
        keyboard.append([InlineKeyboardButton("⚙️ Администрирование", callback_data="action_admin")])

    keyboard.append([InlineKeyboardButton("🔙 Назад к календарю", callback_data="back_to_calendar")])

    reply_markup = InlineKeyboardMarkup(keyboard)

    info_text = f"📅 Дата: {date_str}\n\n"
    if pairs_result:
        info_text += f"📚 Пары: {pairs_result[0]}\n\n"
    if schedule_result:
        info_text += f"📅 Расписание: {schedule_result[0][:50]}...\n"
    if homework_result:
        info_text += f"📚 ДЗ: {homework_result[0][:50]}...\n"

    await query.edit_message_text(
        f"{info_text}\nВыберите действие:",
        reply_markup=reply_markup
    )


# Обработчик действий
async def action_selected(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    action = query.data.replace('action_', '')
    date_str = context.user_data.get('selected_date')

    if action == "attendance":
        await show_attendance(update, context, date_str)
    elif action == "schedule":
        await show_schedule(update, context, date_str)
    elif action == "homework":
        await show_homework(update, context, date_str)
    elif action == "admin":
        await show_admin_menu(update, context)


async def show_attendance(update: Update, context: ContextTypes.DEFAULT_TYPE, date_str: str):
    query = update.callback_query

    conn = sqlite3.connect('school_bot.db')
    c = conn.cursor()

    # Получаем список учеников
    c.execute("SELECT id, name, short_name FROM students ORDER BY id")
    students = c.fetchall()

    # Получаем пары на эту дату
    c.execute("SELECT pairs FROM daily_pairs WHERE date = ?", (date_str,))
    pairs_result = c.fetchone()
    pairs_text = pairs_result[0] if pairs_result else "Пары не заданы"

    # Разбиваем пары на список
    pairs_list = pairs_text.split('\n') if pairs_text != "Пары не заданы" else []

    # Получаем все статусы для этой даты
    attendance_data = {}
    c.execute("SELECT student_id, pair_number, status FROM attendance WHERE date = ?", (date_str,))
    for student_id, pair_number, status in c.fetchall():
        if student_id not in attendance_data:
            attendance_data[student_id] = {}
        attendance_data[student_id][pair_number] = status

    conn.close()

    # Формируем заголовок с парами
    text = f"📊 Посещаемость на {date_str}\n\n"

    if pairs_list:
        text += "📚 Пары:\n"
        for i, pair in enumerate(pairs_list, 1):
            text += f"  {i}. {pair}\n"
        text += "\n"

    # Формируем таблицу посещаемости
    text += "Ученик    "
    for i in range(1, len(pairs_list) + 1):
        text += f"| {i} "
    text += "\n" + "-" * (10 + 4 * len(pairs_list)) + "\n"

    keyboard = []

    for student_id, name, short_name in students:
        # Добавляем строку с учеником и его статусами
        text += f"{short_name:<9}"
        student_statuses = attendance_data.get(student_id, {})

        for pair_num in range(1, len(pairs_list) + 1):
            status = student_statuses.get(pair_num, '?')
            symbol = STATUS_SYMBOLS.get(status, '❓')
            text += f"| {symbol} "
        text += "\n"

        # Для администраторов добавляем кнопки редактирования
        if is_admin(update.effective_user.id):
            # Кнопка для выбора пары для этого ученика
            keyboard.append([
                InlineKeyboardButton(
                    f"✏️ {short_name}",
                    callback_data=f"select_student_pair_{student_id}"
                )
            ])

    if is_admin(update.effective_user.id):
        keyboard.append([InlineKeyboardButton("➕ Задать пары", callback_data="edit_pairs")])

    keyboard.append([InlineKeyboardButton("🔙 Назад к действиям", callback_data="back_to_actions")])

    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(text, reply_markup=reply_markup)


async def select_student_pair(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Выбор пары для ученика"""
    query = update.callback_query
    await query.answer()

    student_id = int(query.data.split('_')[-1])
    context.user_data['editing_student'] = student_id
    date_str = context.user_data.get('selected_date')

    # Получаем список пар на эту дату
    conn = sqlite3.connect('school_bot.db')
    c = conn.cursor()
    c.execute("SELECT pairs FROM daily_pairs WHERE date = ?", (date_str,))
    pairs_result = c.fetchone()
    conn.close()

    pairs_list = pairs_result[0].split('\n') if pairs_result else []

    if not pairs_list:
        await query.edit_message_text("❌ Сначала задайте пары на этот день!")
        return

    # Создаем кнопки для выбора пары
    keyboard = []
    for i, pair in enumerate(pairs_list, 1):
        keyboard.append([
            InlineKeyboardButton(f"Пара {i}: {pair[:20]}", callback_data=f"edit_pair_num_{i}")
        ])

    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="back_to_attendance")])

    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(
        f"Выберите пару для ученика:",
        reply_markup=reply_markup
    )


async def edit_student_pair(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Редактирование статуса для конкретной пары ученика"""
    query = update.callback_query
    await query.answer()

    pair_num = int(query.data.split('_')[-1])
    context.user_data['editing_pair'] = pair_num

    # Клавиатура со статусами
    keyboard = []
    row = []
    for i, (status, description) in enumerate(ATTENDANCE_STATUS.items()):
        row.append(InlineKeyboardButton(f"{status}", callback_data=f"set_student_status_{status}"))
        if (i + 1) % 3 == 0:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)

    keyboard.append([InlineKeyboardButton("🔙 Назад", callback_data="back_to_attendance")])

    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(
        f"Выберите статус для пары {pair_num}:",
        reply_markup=reply_markup
    )


async def set_student_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Установка статуса для конкретной пары ученика"""
    query = update.callback_query
    await query.answer()

    status = query.data.replace('set_student_status_', '')
    student_id = context.user_data.get('editing_student')
    pair_num = context.user_data.get('editing_pair')
    date_str = context.user_data.get('selected_date')
    user_id = update.effective_user.id

    if not is_admin(user_id):
        await query.edit_message_text("❌ У вас нет прав администратора.")
        return

    conn = sqlite3.connect('school_bot.db')
    c = conn.cursor()

    # Сохраняем статус для конкретной пары
    c.execute('''INSERT OR REPLACE INTO attendance (date, student_id, pair_number, status, updated_by)
                 VALUES (?, ?, ?, ?, ?)''',
              (date_str, student_id, pair_num, status, user_id))

    conn.commit()
    conn.close()

    await query.edit_message_text(f"✅ Статус для пары {pair_num} обновлен!")
    await asyncio.sleep(1)
    await show_attendance(update, context, date_str)


async def edit_pairs(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Редактирование списка пар на день"""
    query = update.callback_query
    await query.answer()

    if not is_admin(update.effective_user.id):
        await query.edit_message_text("❌ У вас нет прав администратора.")
        return

    context.user_data['editing_mode'] = 'pairs'
    logger.info(f"User {update.effective_user.id} set editing mode to 'pairs'")

    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="📝 Введите список пар на этот день (каждая пара с новой строки, максимум 5 пар):\n"
             "Например:\n"
             "1. Математика\n"
             "2. Физика\n"
             "3. История\n"
             "4. Химия\n"
             "5. Биология\n\n"
             "📌 Просто отправьте сообщение с парами или /cancel для отмены."
    )

    await query.edit_message_text(
        text="⏳ Режим редактирования пар активирован. Отправьте список пар в чат.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Отмена", callback_data="back_to_actions")]])
    )


async def save_pairs(update: Update, context: ContextTypes.DEFAULT_TYPE, pairs_text: str) -> bool:
    """Сохранение списка пар"""
    date_str = context.user_data.get('selected_date')
    user_id = update.effective_user.id

    logger.info(f"Saving pairs for date {date_str} by user {user_id}")

    if not is_admin(user_id):
        await update.message.reply_text("❌ У вас нет прав администратора.")
        return False

    if not date_str:
        await update.message.reply_text("❌ Дата не выбрана. Начните с /start")
        return False

    try:
        conn = sqlite3.connect('school_bot.db')
        c = conn.cursor()

        # Сохраняем пары
        c.execute('''INSERT OR REPLACE INTO daily_pairs (date, pairs, updated_by)
                     VALUES (?, ?, ?)''', (date_str, pairs_text, user_id))

        conn.commit()
        conn.close()

        await update.message.reply_text("✅ Пары успешно сохранены!")
        logger.info(f"Pairs saved successfully for date {date_str}")

        await show_calendar(update, context)
        return True

    except Exception as e:
        logger.error(f"Error saving pairs: {e}")
        await update.message.reply_text(f"❌ Ошибка при сохранении: {e}")
        return False


async def show_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE, date_str: str):
    query = update.callback_query

    conn = sqlite3.connect('school_bot.db')
    c = conn.cursor()
    c.execute("SELECT schedule FROM schedule WHERE date = ?", (date_str,))
    result = c.fetchone()
    conn.close()

    schedule_text = result[0] if result else "Расписание не заполнено"

    keyboard = []
    if is_admin(update.effective_user.id):
        keyboard.append([InlineKeyboardButton("✏️ Редактировать", callback_data="edit_schedule")])

    keyboard.append([InlineKeyboardButton("🔙 Назад к действиям", callback_data="back_to_actions")])

    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        f"📅 Расписание на {date_str}:\n\n{schedule_text}",
        reply_markup=reply_markup
    )


async def show_homework(update: Update, context: ContextTypes.DEFAULT_TYPE, date_str: str):
    query = update.callback_query

    conn = sqlite3.connect('school_bot.db')
    c = conn.cursor()
    c.execute("SELECT homework FROM homework WHERE date = ?", (date_str,))
    result = c.fetchone()
    conn.close()

    homework_text = result[0] if result else "Домашнее задание не задано"

    keyboard = []
    keyboard.append([InlineKeyboardButton("✏️ Редактировать", callback_data="edit_homework")])
    keyboard.append([InlineKeyboardButton("🔙 Назад к действиям", callback_data="back_to_actions")])

    reply_markup = InlineKeyboardMarkup(keyboard)

    await query.edit_message_text(
        f"📚 Домашнее задание на {date_str}:\n\n{homework_text}",
        reply_markup=reply_markup
    )


async def show_admin_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query

    keyboard = [
        [InlineKeyboardButton("➕ Добавить администратора", callback_data="admin_add")],
        [InlineKeyboardButton("🔇 Замутить пользователя", callback_data="admin_mute")],
        [InlineKeyboardButton("📢 Пинг всех", callback_data="admin_ping")],
        [InlineKeyboardButton("🔙 Назад к действиям", callback_data="back_to_actions")]
    ]

    reply_markup = InlineKeyboardMarkup(keyboard)
    await query.edit_message_text(
        "⚙️ Меню администратора:",
        reply_markup=reply_markup
    )


# Обработчики для остальных функций
async def edit_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not is_admin(update.effective_user.id):
        await query.edit_message_text("❌ У вас нет прав администратора.")
        return

    context.user_data['editing_mode'] = 'schedule'
    logger.info(f"User {update.effective_user.id} set editing mode to 'schedule'")

    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="📝 Введите расписание на этот день (каждый урок с новой строки):\n"
             "Например:\n"
             "1. Математика (8:00-8:45)\n"
             "2. Физика (8:55-9:40)\n"
             "3. История (9:50-10:35)\n\n"
             "📌 Просто отправьте сообщение с расписанием или /cancel для отмены."
    )

    await query.edit_message_text(
        text="⏳ Режим редактирования расписания активирован. Отправьте расписание в чат.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Отмена", callback_data="back_to_actions")]])
    )


async def edit_homework(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    context.user_data['editing_mode'] = 'homework'
    logger.info(f"User {update.effective_user.id} set editing mode to 'homework'")

    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="📝 Введите домашнее задание на этот день:\n\n"
             "📌 Просто отправьте сообщение с заданием или /cancel для отмены."
    )

    await query.edit_message_text(
        text="⏳ Режим редактирования домашнего задания активирован. Отправьте задание в чат.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Отмена", callback_data="back_to_actions")]])
    )


async def add_admin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not is_admin(update.effective_user.id):
        await query.edit_message_text("❌ У вас нет прав администратора.")
        return

    context.user_data['editing_mode'] = 'add_admin'
    logger.info(f"User {update.effective_user.id} set editing mode to 'add_admin'")

    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="➕ Введите Telegram ID пользователя, которого хотите сделать администратором:\n"
             "Чтобы узнать ID, используйте @userinfobot\n\n"
             "📌 Отправьте ID цифрами или /cancel для отмены."
    )

    await query.edit_message_text(
        text="⏳ Режим добавления администратора активирован. Отправьте ID в чат.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Отмена", callback_data="back_to_actions")]])
    )


async def mute_user(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not is_admin(update.effective_user.id):
        await query.edit_message_text("❌ У вас нет прав администратора.")
        return

    context.user_data['editing_mode'] = 'mute'
    logger.info(f"User {update.effective_user.id} set editing mode to 'mute'")

    await context.bot.send_message(
        chat_id=update.effective_chat.id,
        text="🔇 Введите Telegram ID пользователя для мута (бана):\n\n"
             "📌 Отправьте ID цифрами или /cancel для отмены."
    )

    await query.edit_message_text(
        text="⏳ Режим бана пользователя активирован. Отправьте ID в чат.",
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton("🔙 Отмена", callback_data="back_to_actions")]])
    )


async def save_schedule(update: Update, context: ContextTypes.DEFAULT_TYPE, schedule_text: str) -> bool:
    date_str = context.user_data.get('selected_date')
    user_id = update.effective_user.id

    if not is_admin(user_id):
        await update.message.reply_text("❌ У вас нет прав администратора.")
        return False

    if not date_str:
        await update.message.reply_text("❌ Дата не выбрана. Начните с /start")
        return False

    try:
        conn = sqlite3.connect('school_bot.db')
        c = conn.cursor()
        c.execute('''INSERT OR REPLACE INTO schedule (date, schedule, updated_by)
                     VALUES (?, ?, ?)''', (date_str, schedule_text, user_id))
        conn.commit()
        conn.close()

        await update.message.reply_text("✅ Расписание успешно сохранено!")
        logger.info(f"Schedule saved successfully for date {date_str}")

        await show_calendar(update, context)
        return True

    except Exception as e:
        logger.error(f"Error saving schedule: {e}")
        await update.message.reply_text(f"❌ Ошибка при сохранении: {e}")
        return False


async def save_homework(update: Update, context: ContextTypes.DEFAULT_TYPE, homework_text: str) -> bool:
    date_str = context.user_data.get('selected_date')
    user_id = update.effective_user.id

    if not date_str:
        await update.message.reply_text("❌ Дата не выбрана. Начните с /start")
        return False

    try:
        conn = sqlite3.connect('school_bot.db')
        c = conn.cursor()
        c.execute('''INSERT OR REPLACE INTO homework (date, homework, updated_by)
                     VALUES (?, ?, ?)''', (date_str, homework_text, user_id))
        conn.commit()
        conn.close()

        await update.message.reply_text("✅ Домашнее задание успешно сохранено!")
        logger.info(f"Homework saved successfully for date {date_str}")

        await show_calendar(update, context)
        return True

    except Exception as e:
        logger.error(f"Error saving homework: {e}")
        await update.message.reply_text(f"❌ Ошибка при сохранении: {e}")
        return False


async def save_admin(update: Update, context: ContextTypes.DEFAULT_TYPE, admin_id_str: str) -> bool:
    try:
        new_admin_id = int(admin_id_str.strip())
        admin_id = update.effective_user.id

        logger.info(f"Adding admin {new_admin_id} by user {admin_id}")

        conn = sqlite3.connect('school_bot.db')
        c = conn.cursor()

        username = update.message.from_user.username

        c.execute("INSERT OR IGNORE INTO admins (user_id, username, added_by) VALUES (?, ?, ?)",
                  (new_admin_id, username, admin_id))
        conn.commit()
        conn.close()

        await update.message.reply_text(f"✅ Пользователь {new_admin_id} добавлен в администраторы!")
        logger.info(f"Admin {admin_id} added new admin {new_admin_id}")

        await show_calendar(update, context)
        return True

    except ValueError:
        await update.message.reply_text("❌ Пожалуйста, введите корректный ID (только цифры).")
        return False
    except Exception as e:
        logger.error(f"Error adding admin: {e}")
        await update.message.reply_text("❌ Произошла ошибка при добавлении администратора.")
        return False


async def save_mute(update: Update, context: ContextTypes.DEFAULT_TYPE, mute_id_str: str) -> bool:
    try:
        mute_user_id = int(mute_id_str.strip())
        admin_id = update.effective_user.id

        logger.info(f"Muting user {mute_user_id} by admin {admin_id}")

        conn = sqlite3.connect('school_bot.db')
        c = conn.cursor()

        c.execute("INSERT OR IGNORE INTO muted_users (user_id, muted_by) VALUES (?, ?)",
                  (mute_user_id, admin_id))
        conn.commit()
        conn.close()

        await update.message.reply_text(f"✅ Пользователь {mute_user_id} забанен!")
        logger.info(f"Admin {admin_id} muted user {mute_user_id}")

        await show_calendar(update, context)
        return True

    except ValueError:
        await update.message.reply_text("❌ Пожалуйста, введите корректный ID (только цифры).")
        return False
    except Exception as e:
        logger.error(f"Error muting user: {e}")
        await update.message.reply_text("❌ Произошла ошибка при бане пользователя.")
        return False


async def ping_all(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if not is_admin(update.effective_user.id):
        await query.edit_message_text("❌ У вас нет прав администратора.")
        return

    chat = update.effective_chat

    if chat.type == "private":
        await query.edit_message_text("❌ Эта команда работает только в группах.")
        return

    try:
        admins = await chat.get_administrators()
        mentions = []
        for admin in admins:
            if not is_muted(admin.user.id):
                mentions.append(f"[{admin.user.first_name}](tg://user?id={admin.user.id})")

        ping_text = "🔔 Внимание всем!\n" + " ".join(mentions)

        await query.edit_message_text(
            ping_text,
            parse_mode=ParseMode.MARKDOWN
        )
    except Exception as e:
        logger.error(f"Error in ping_all: {e}")
        await query.edit_message_text("❌ Не удалось получить список участников.")


# Обработчик текстовых сообщений
async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    text = update.message.text
    editing_mode = context.user_data.get('editing_mode')

    logger.info(f"User {user_id} sent text: '{text[:50]}...', editing_mode: {editing_mode}")

    if not editing_mode:
        logger.info(f"User {user_id} not in editing mode, ignoring message")
        await update.message.reply_text("Используйте /start для начала работы или нажмите на кнопку в меню.")
        return

    success = False
    if editing_mode == 'pairs':
        success = await save_pairs(update, context, text)
    elif editing_mode == 'schedule':
        success = await save_schedule(update, context, text)
    elif editing_mode == 'homework':
        success = await save_homework(update, context, text)
    elif editing_mode == 'add_admin':
        success = await save_admin(update, context, text)
    elif editing_mode == 'mute':
        success = await save_mute(update, context, text)

    if success:
        logger.info(f"Clearing editing mode for user {user_id}")
        del context.user_data['editing_mode']


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id

    if 'editing_mode' in context.user_data:
        logger.info(f"User {user_id} cancelled editing mode {context.user_data['editing_mode']}")
        del context.user_data['editing_mode']
        await update.message.reply_text("❌ Действие отменено.")
    else:
        await update.message.reply_text("❌ Нет активного действия для отмены.")

    await show_calendar(update, context)


async def back_to_actions(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if 'editing_mode' in context.user_data:
        del context.user_data['editing_mode']

    date_str = context.user_data.get('selected_date')
    if date_str:
        await date_selected(update, context)


async def back_to_attendance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    date_str = context.user_data.get('selected_date')
    await show_attendance(update, context, date_str)


async def back_to_calendar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()

    if 'editing_mode' in context.user_data:
        del context.user_data['editing_mode']

    await show_calendar(update, context)


async def cleanup_old_data():
    while True:
        try:
            conn = sqlite3.connect('school_bot.db')
            c = conn.cursor()

            seven_days_ago = (datetime.now() - timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S')
            c.execute("DELETE FROM schedule WHERE created_at < ?", (seven_days_ago,))
            c.execute("DELETE FROM homework WHERE created_at < ?", (seven_days_ago,))
            c.execute("DELETE FROM daily_pairs WHERE created_at < ?", (seven_days_ago,))

            thirty_days_ago = (datetime.now() - timedelta(days=30)).strftime('%Y-%m-%d')
            c.execute("DELETE FROM attendance WHERE date < ?", (thirty_days_ago,))

            conn.commit()
            conn.close()

            logger.info("Cleanup completed successfully")
            await asyncio.sleep(86400)
        except Exception as e:
            logger.error(f"Error in cleanup: {e}")
            await asyncio.sleep(3600)


def main():
    # Инициализация БД
    init_db()

    # Создание приложения
    application = Application.builder().token(TOKEN).build()

    # Запуск задачи очистки в фоне
    async def run_cleanup():
        while True:
            await cleanup_old_data()
            await asyncio.sleep(86400)

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    loop.create_task(run_cleanup())

    # Обработчики команд
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("cancel", cancel))

    # Обработчики callback'ов
    application.add_handler(CallbackQueryHandler(date_selected, pattern="^date_"))
    application.add_handler(CallbackQueryHandler(action_selected, pattern="^action_"))
    application.add_handler(CallbackQueryHandler(select_student_pair, pattern="^select_student_pair_"))
    application.add_handler(CallbackQueryHandler(edit_student_pair, pattern="^edit_pair_num_"))
    application.add_handler(CallbackQueryHandler(set_student_status, pattern="^set_student_status_"))
    application.add_handler(CallbackQueryHandler(edit_pairs, pattern="^edit_pairs$"))
    application.add_handler(CallbackQueryHandler(edit_schedule, pattern="^edit_schedule$"))
    application.add_handler(CallbackQueryHandler(edit_homework, pattern="^edit_homework$"))
    application.add_handler(CallbackQueryHandler(add_admin, pattern="^admin_add$"))
    application.add_handler(CallbackQueryHandler(mute_user, pattern="^admin_mute$"))
    application.add_handler(CallbackQueryHandler(ping_all, pattern="^admin_ping$"))
    application.add_handler(CallbackQueryHandler(back_to_actions, pattern="^back_to_actions$"))
    application.add_handler(CallbackQueryHandler(back_to_attendance, pattern="^back_to_attendance$"))
    application.add_handler(CallbackQueryHandler(back_to_calendar, pattern="^back_to_calendar$"))

    # Обработчик текстовых сообщений
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    print("✅ Бот успешно запущен!")
    print(f"👤 Ваш ID администратора: {ADMIN_IDS[0] if ADMIN_IDS else 'Не указан'}")
    print("📅 Используйте /start для начала работы")
    print("❌ Используйте /cancel для отмены текущего действия")
    print("📊 В посещаемости можно ставить статусы для каждой пары отдельно!")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == '__main__':
    main()