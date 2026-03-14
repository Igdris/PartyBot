import asyncio
import uuid
import os
from dotenv import load_dotenv
from collections import defaultdict

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import Message, CallbackQuery, InlineKeyboardMarkup, ReplyKeyboardMarkup, KeyboardButton
from aiogram.utils.keyboard import InlineKeyboardBuilder

# ===================== НАСТРОЙКИ =====================
load_dotenv()  # загружает .env если файл есть (локально)

TOKEN = os.getenv("BOT_TOKEN")
BOT_USERNAME = os.getenv("BOT_USERNAME", "To123siBosiBot")  # fallback на случай, если не указан

if not TOKEN:
    raise ValueError("❌ BOT_TOKEN не найден в .env или переменных окружения!")

bot = Bot(token=TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# Хранилище в памяти
sessions = {}                    # все сессии (активные + завершённые)
user_sessions = defaultdict(set) # какие сессии у пользователя

# ===================== СОСТОЯНИЯ =====================
class Form(StatesGroup):
    waiting_event = State()
    waiting_phone = State()
    waiting_bank = State()
    waiting_amount = State()


# ===================== КЛАВИАТУРЫ =====================
def get_main_reply_keyboard() -> ReplyKeyboardMarkup:
    """Главная reply-клавиатура с кнопками."""
    keyboard = ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="Создать сессию")],
            [KeyboardButton(text="Мои активные сессии")],
            [KeyboardButton(text="История сессий")],
            [KeyboardButton(text="Помощь")],
        ],
        resize_keyboard=True,
        input_field_placeholder="Выберите действие..."
    )
    return keyboard


def get_session_keyboard(session_id: str, user_id: int) -> InlineKeyboardMarkup:
    """Клавиатура для управления конкретной сессией."""
    session = sessions.get(session_id)
    if not session:
        builder = InlineKeyboardBuilder()
        builder.button(text="Меню", callback_data="main_menu")
        return builder.as_markup()

    builder = InlineKeyboardBuilder()
    is_payer = session.get("payer_id") == user_id
    status = session.get("status", "active")

    if status == "finished":
        # Завершённая сессия: всем доступны итоги и список долгов
        builder.button(text="Просмотреть итоги", callback_data=f"summary:{session_id}")
        builder.button(text="Список долгов", callback_data=f"list:{session_id}")
    else:
        # Активная сессия
        if session.get("payer_id") is None:
            builder.button(text="Стать плательщиком", callback_data=f"become_payer:{session_id}")
        else:
            if is_payer:
                builder.button(text="Список долгов", callback_data=f"list:{session_id}")
                builder.button(text="Разослать итоги", callback_data=f"send_summary:{session_id}")
                builder.button(text="Закончить сессию", callback_data=f"finish:{session_id}")
            else:
                builder.button(text="Вписать сумму", callback_data=f"set_amount:{session_id}")
                builder.button(text="Добавить в чек", callback_data=f"add_to_check:{session_id}")

    builder.button(text="Меню", callback_data="main_menu")
    builder.adjust(1)
    return builder.as_markup()


def format_debt_list(session) -> str:
    """Формирует текст со списком долгов (кто сколько должен плательщику)."""
    text = "📋 <b>Кто сколько должен:</b>\n\n"
    for uid, p in session["participants"].items():
        if uid == session["payer_id"]:
            continue
        text += f"@{p['display_name']} — {p['amount']} ₽\n"
    return text


def format_summary(session) -> str:
    """Формирует итоговую сводку по сессии."""
    event = session.get("event_name", "Сессия")
    payer = session.get("payer_username", "не указан")
    phone = session.get("phone", "не указан")
    bank = session.get("bank", "не указан")
    text = (
        f"📊 <b>Итоги сессии «{event}»</b>\n\n"
        f"Плательщик: @{payer}\n"
        f"Телефон: {phone}\n"
        f"Банк: {bank}\n\n"
        f"Долги:\n"
    )
    for uid, p in session["participants"].items():
        if uid == session["payer_id"]:
            continue
        text += f"@{p['display_name']} — {p['amount']} ₽\n"
    return text


# ===================== ПОКАЗ МЕНЮ СЕССИИ =====================
async def show_session_menu(message: Message, session_id: str):
    """Отправляет сообщение с информацией о сессии и клавиатурой управления."""
    session = sessions.get(session_id)
    if not session:
        await message.answer("Сессия не найдена", reply_markup=get_main_reply_keyboard())
        return

    keyboard = get_session_keyboard(session_id, message.from_user.id)
    event = session.get("event_name") or "Без названия"
    payer = session.get("payer_username") or "не выбран"
    status = "✅ Активна" if session.get("status") == "active" else "🏁 Завершена"

    text = (f"📋 <b>Сессия:</b> {event}\n"
            f"👤 Плательщик: @{payer}\n"
            f"Статус: {status}\n\n"
            f"Участников: {len(session['participants'])}")

    await message.answer(text, reply_markup=keyboard, parse_mode="HTML")


# ===================== ОБРАБОТЧИКИ =====================
@dp.message(Command("start"))
async def cmd_start(message: Message):
    args = message.text.split()

    # Присоединение по deep link
    if len(args) > 1:
        session_id = args[1]
        session = sessions.get(session_id)
        if session and session.get("status") == "active":
            user_id = message.from_user.id
            if user_id not in session["participants"]:
                display_name = message.from_user.username or message.from_user.first_name
                session["participants"][user_id] = {
                    "display_name": display_name,
                    "amount": 0.0
                }
                user_sessions[user_id].add(session_id)
            await message.answer("✅ Вы присоединились к сессии!")
            await show_session_menu(message, session_id)
        else:
            await message.answer("❌ Сессия не найдена или уже завершена.", reply_markup=get_main_reply_keyboard())
        return

    # Обычный /start
    await message.answer(
        "👋 Привет! Это бот для разделения счёта в ресторане.\n"
        "Создайте сессию и поделитесь ссылкой с друзьями.",
        reply_markup=get_main_reply_keyboard()
    )


@dp.message(F.text == "Создать сессию")
async def text_create_session(message: Message):
    session_id = str(uuid.uuid4())[:8]

    sessions[session_id] = {
        "id": session_id,
        "payer_id": None,
        "payer_username": None,
        "event_name": None,
        "phone": None,
        "bank": None,
        "participants": {},
        "status": "active"
    }

    user_id = message.from_user.id
    display_name = message.from_user.username or message.from_user.first_name
    sessions[session_id]["participants"][user_id] = {
        "display_name": display_name,
        "amount": 0.0
    }
    user_sessions[user_id].add(session_id)

    link = f"https://t.me/{BOT_USERNAME}?start={session_id}"

    await message.answer(
        f"✅ Сессия создана!\n\n"
        f"🔗 Ссылка для друзей:\n{link}\n\n"
        f"Кто будет платить — нажмёт кнопку «Стать плательщиком» и укажет телефон и банк.",
        reply_markup=get_session_keyboard(session_id, user_id)
    )


@dp.message(F.text.in_({"Мои активные сессии", "Мои сессии"}))
async def text_my_sessions(message: Message):
    user_id = message.from_user.id
    active_sids = [sid for sid in user_sessions[user_id] if sid in sessions and sessions[sid].get("status") == "active"]

    if not active_sids:
        await message.answer("У вас нет активных сессий.", reply_markup=get_main_reply_keyboard())
        return

    builder = InlineKeyboardBuilder()
    for sid in active_sids:
        name = sessions[sid].get("event_name") or f"Сессия {sid}"
        builder.button(text=name, callback_data=f"open_session:{sid}")

    builder.button(text="← Главное меню", callback_data="main_menu")
    builder.adjust(1)

    await message.answer("Активные сессии:", reply_markup=builder.as_markup())


@dp.message(F.text == "История сессий")
async def text_history(message: Message):
    user_id = message.from_user.id
    finished_sids = [sid for sid in user_sessions[user_id] if sid in sessions and sessions[sid].get("status") == "finished"]

    if not finished_sids:
        await message.answer("В истории пока ничего нет.", reply_markup=get_main_reply_keyboard())
        return

    builder = InlineKeyboardBuilder()
    for sid in finished_sids:
        name = sessions[sid].get("event_name") or f"Сессия {sid}"
        builder.button(text=name, callback_data=f"open_session:{sid}")

    builder.button(text="← Главное меню", callback_data="main_menu")
    builder.adjust(1)

    await message.answer("📖 История сессий:", reply_markup=builder.as_markup())


@dp.message(F.text == "Помощь")
async def text_help(message: Message):
    await message.answer(
        "Бот помогает разделить счёт в ресторане или кафе.\n\n"
        "Как пользоваться:\n"
        "1. Нажмите «Создать сессию»\n"
        "2. Отправьте друзьям ссылку-приглашение\n"
        "3. Каждый участник вписывает свою сумму\n"
        "4. Один человек становится плательщиком и указывает реквизиты\n"
        "5. Плательщик отправляет напоминания о переводах",
        reply_markup=get_main_reply_keyboard()
    )


# Inline-создание сессии (дублирует текстовую кнопку)
@dp.callback_query(F.data == "create_session")
async def create_session(callback: CallbackQuery):
    session_id = str(uuid.uuid4())[:8]

    sessions[session_id] = {
        "id": session_id,
        "payer_id": None,
        "payer_username": None,
        "event_name": None,
        "phone": None,
        "bank": None,
        "participants": {},
        "status": "active"
    }

    user_id = callback.from_user.id
    display_name = callback.from_user.username or callback.from_user.first_name
    sessions[session_id]["participants"][user_id] = {
        "display_name": display_name,
        "amount": 0.0
    }
    user_sessions[user_id].add(session_id)

    link = f"https://t.me/{BOT_USERNAME}?start={session_id}"

    await callback.message.answer(
        f"✅ Сессия создана!\n\n"
        f"🔗 Ссылка для друзей:\n{link}\n\n"
        f"Кто будет платить — нажмёт кнопку «Стать плательщиком» и укажет телефон и банк.",
        reply_markup=get_session_keyboard(session_id, user_id)
    )
    await callback.answer()


# Стать плательщиком
@dp.callback_query(F.data.startswith("become_payer:"))
async def become_payer(callback: CallbackQuery, state: FSMContext):
    session_id = callback.data.split(":")[1]
    session = sessions.get(session_id)
    if not session or session.get("payer_id") is not None:
        await callback.answer("❌ Плательщик уже выбран!")
        return

    user_id = callback.from_user.id
    session["payer_id"] = user_id
    session["payer_username"] = callback.from_user.username or callback.from_user.first_name

    await state.set_state(Form.waiting_event)
    await state.update_data(session_id=session_id)
    await callback.message.answer("Вы стали плательщиком!\n\nВведите название события (например: «Ужин в ресторане»)")
    await callback.answer()


@dp.message(Form.waiting_event)
async def set_event(message: Message, state: FSMContext):
    data = await state.get_data()
    session = sessions[data["session_id"]]
    session["event_name"] = message.text

    await state.set_state(Form.waiting_phone)
    await message.answer("Введите номер телефона для переводов (+7XXXXXXXXXX):")


@dp.message(Form.waiting_phone)
async def set_phone(message: Message, state: FSMContext):
    data = await state.get_data()
    session = sessions[data["session_id"]]
    session["phone"] = message.text

    await state.set_state(Form.waiting_bank)
    await message.answer("Введите название банка (Сбер, Тинькофф, Альфа и т.д.):")


@dp.message(Form.waiting_bank)
async def set_bank(message: Message, state: FSMContext):
    data = await state.get_data()
    session_id = data["session_id"]
    session = sessions[session_id]
    session["bank"] = message.text

    await state.clear()
    await message.answer("✅ Данные плательщика сохранены!", reply_markup=get_main_reply_keyboard())
    await show_session_menu(message, session_id)


# Ввод суммы (set_amount / add_to_check)
@dp.callback_query(F.data.startswith(("set_amount:", "add_to_check:")))
async def start_amount_input(callback: CallbackQuery, state: FSMContext):
    session_id = callback.data.split(":")[1]
    action = "set" if "set_amount" in callback.data else "add"

    await state.set_state(Form.waiting_amount)
    await state.update_data(session_id=session_id, action=action)

    text = "Введите сумму, которую вы должны плательщику:" if action == "set" \
        else "Введите сумму для добавления в чек:"
    await callback.message.answer(text)
    await callback.answer()


@dp.message(Form.waiting_amount)
async def process_amount(message: Message, state: FSMContext):
    try:
        amount = float(message.text.replace(",", "."))
        if amount <= 0:
            raise ValueError
    except ValueError:
        await message.answer("❌ Введите положительное число!")
        return

    data = await state.get_data()
    session_id = data["session_id"]
    action = data["action"]
    session = sessions[session_id]
    user_id = message.from_user.id

    # Если пользователь каким-то образом не в participants (защита), добавим его
    if user_id not in session["participants"]:
        display_name = message.from_user.username or message.from_user.first_name
        session["participants"][user_id] = {
            "display_name": display_name,
            "amount": 0.0
        }
        user_sessions[user_id].add(session_id)

    if action == "set":
        session["participants"][user_id]["amount"] = amount
    else:  # add
        session["participants"][user_id]["amount"] += amount

    await state.clear()
    await message.answer(
        f"✅ Сумма обновлена: {session['participants'][user_id]['amount']} ₽",
        reply_markup=get_main_reply_keyboard()
    )
    await show_session_menu(message, session_id)


# Список долгов
@dp.callback_query(F.data.startswith("list:"))
async def show_debt_list(callback: CallbackQuery):
    session_id = callback.data.split(":")[1]
    session = sessions.get(session_id)
    if not session:
        await callback.answer("❌ Сессия не найдена")
        return

    # Для завершённой сессии список доступен всем, для активной — только плательщику
    if session.get("status") == "finished":
        pass  # разрешено всем
    elif session.get("payer_id") != callback.from_user.id:
        await callback.answer("❌ Только плательщик может видеть список долгов в активной сессии")
        return

    text = format_debt_list(session)
    await callback.message.answer(text, parse_mode="HTML", reply_markup=get_main_reply_keyboard())
    await callback.answer()


# Просмотр итогов (для завершённой сессии)
@dp.callback_query(F.data.startswith("summary:"))
async def show_summary(callback: CallbackQuery):
    session_id = callback.data.split(":")[1]
    session = sessions.get(session_id)
    if not session:
        await callback.answer("❌ Сессия не найдена")
        return

    text = format_summary(session)
    await callback.message.answer(text, parse_mode="HTML", reply_markup=get_main_reply_keyboard())
    await callback.answer()


# Рассылка итогов (для активной сессии, только плательщик)
@dp.callback_query(F.data.startswith("send_summary:"))
async def send_summary(callback: CallbackQuery):
    session_id = callback.data.split(":")[1]
    session = sessions.get(session_id)
    if not session or session.get("payer_id") != callback.from_user.id:
        await callback.answer("❌ Только плательщик может разослать итоги")
        return

    if session.get("status") != "active":
        await callback.answer("❌ Сессия уже завершена")
        return

    event = session.get("event_name", "Сессия")
    phone = session.get("phone", "не указан")
    bank = session.get("bank", "не указан")
    payer_name = session.get("payer_username", "Плательщик")

    for uid, p in session["participants"].items():
        if uid == session["payer_id"] or p["amount"] == 0:
            continue
        text = (f"📊 <b>Итоги сессии «{event}»</b>\n\n"
                f"Вы должны @{payer_name} — <b>{p['amount']} ₽</b>\n\n"
                f"Переводите на номер:\n<b>{phone}</b> ({bank})")
        try:
            await bot.send_message(uid, text, parse_mode="HTML")
        except:
            pass

    await callback.message.answer(
        "✅ Итоги отправлены всем участникам!",
        reply_markup=get_main_reply_keyboard()
    )
    await callback.answer()


# Закончить сессию
@dp.callback_query(F.data.startswith("finish:"))
async def finish_session(callback: CallbackQuery):
    session_id = callback.data.split(":")[1]
    session = sessions.get(session_id)
    if not session or session.get("payer_id") != callback.from_user.id:
        await callback.answer("❌ Только плательщику!")
        return

    session["status"] = "finished"

    for uid in session["participants"]:
        try:
            await bot.send_message(uid, f"🏁 Сессия «{session.get('event_name')}» завершена!")
        except:
            pass

    await callback.message.answer(
        "✅ Сессия завершена и перемещена в историю.",
        reply_markup=get_main_reply_keyboard()
    )
    await callback.answer()


# Навигация
@dp.callback_query(F.data == "main_menu")
async def back_to_main(callback: CallbackQuery):
    await callback.message.answer("Главное меню:", reply_markup=get_main_reply_keyboard())
    await callback.answer()


@dp.callback_query(F.data.startswith("open_session:"))
async def open_session(callback: CallbackQuery):
    session_id = callback.data.split(":")[1]
    await show_session_menu(callback.message, session_id)
    await callback.answer()


# Обработчик неизвестных сообщений
@dp.message()
async def unknown_message(message: Message):
    await message.answer(
        "Я не понял команду 😕\n\n"
        "Пожалуйста, воспользуйтесь кнопками ниже:",
        reply_markup=get_main_reply_keyboard()
    )


# ===================== ЗАПУСК =====================
async def main():
    print("Бот запущен!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())