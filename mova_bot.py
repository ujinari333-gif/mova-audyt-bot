from aiogram import Bot, Dispatcher, F, types
from aiogram.filters import Command
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from dotenv import load_dotenv
from openai import AsyncOpenAI
import aiosqlite
import asyncio
import json
import os
import re
import logging

# === НАСТРОЙКА ЛОГГЕРА (Logger) ===
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# === ЗАГРУЗКА .env (Environment) ===
load_dotenv('/root/nutrition_bot/.env')

TOKEN = os.getenv('BOT_TOKEN')
LLM_API_KEY = os.getenv('LLM_API_KEY')
LLM_BASE_URL = os.getenv('LLM_BASE_URL', 'https://api.groq.com/openai/v1')
LLM_MODEL = os.getenv('LLM_MODEL', 'llama-3.3-70b-versatile')

if not TOKEN:
    logger.error("❌ BOT_TOKEN не найден в .env!")
    exit(1)

# === СОЗДАНИЕ БОТА И ДИСПЕТЧЕРА (Bot & Dispatcher) ===
bot = Bot(token=TOKEN)
dp = Dispatcher()

# === LLM КЛИЕНТ (OpenAI-совместимый) ===
llm_client = AsyncOpenAI(
    base_url=LLM_BASE_URL,
    api_key=LLM_API_KEY or "dummy"  # dummy для fallback-режима
)

# === СОЗДАНИЕ ПАПКИ data И JSON-БАЗ (Data folder) ===
os.makedirs('data', exist_ok=True)

# Тестовые данные (в реальном проекте — от заказчика)
if not os.path.exists('data/dict_kalki.json'):
    with open('data/dict_kalki.json', 'w', encoding='utf-8') as f:
        json.dump([
            {"id": 1, "category": "Калька", "error": "в теченіе", "norm": "на працягу", "rule": "Калька з рускай"},
            {"id": 2, "category": "Калька", "error": "в теченіе времени", "norm": "на працягу часу", "rule": "Калька з рускай"},
            {"id": 3, "category": "Русизм", "error": "з-за", "norm": "з прычыны", "rule": "Русизм"},
            {"id": 4, "category": "Арфаграфія", "error": "минск", "norm": "Мінск", "rule": "Геаграфічныя назвы пішуцца з вялікай літары"},
            {"id": 5, "category": "Арфаграфія", "error": "еўропа", "norm": "Еўропа", "rule": "Геаграфічныя назвы пішуцца з вялікай літары"},
            {"id": 6, "category": "Арфаграфія", "error": "беларусь", "norm": "Беларусь", "rule": "Геаграфічныя назвы пішуцца з вялікай літары"},
            {"id": 7, "category": "Машынны стыль", "error": "варта адзначыць", "norm": "трэба сказаць", "rule": "Маркер машыннага стылю"},
        ], f, ensure_ascii=False, indent=2)

if not os.path.exists('data/lit_facts.json'):
    with open('data/lit_facts.json', 'w', encoding='utf-8') as f:
        json.dump([
            {"id": 1, "author": "Янка Купала", "title": "Паўлінка", "genre_year": "Камедыя, 1912", "meter": "—", "facts": "Галоўная гераіня — Паўлінка", "ai_hallucination": "Часам ІІ блытае з 'Раскіданае гняздо'"},
            {"id": 2, "author": "Якуб Колас", "title": "Новая зямля", "genre_year": "Паэма, 1923", "meter": "Амфібрахій", "facts": "Аўтабіяграфічная паэма", "ai_hallucination": "ІІ часта называе яе раманам"},
        ], f, ensure_ascii=False, indent=2)

if not os.path.exists('data/ce_tests.json'):
    with open('data/ce_tests.json', 'w', encoding='utf-8') as f:
        json.dump([
            {
                "id": 1, "section": "Арфаграфія",
                "question": "Якое слова пішацца з вялікай літары?",
                "options": {"A": "мінск", "B": "беларусь", "C": "еўропа", "D": "дніпро"},
                "correct": ["B"],
                "rule": "Геаграфічныя назвы пішуцца з вялікай літары"
            },
            {
                "id": 2, "section": "Лексіка",
                "question": "Якое слова з'яўляецца калькай з рускай?",
                "options": {"A": "кніга", "B": "вучыцель", "C": "в теченіе", "D": "школа"},
                "correct": ["C"],
                "rule": "'В теченіе' — калька, правільна 'на працягу'"
            },
        ], f, ensure_ascii=False, indent=2)

if not os.path.exists('data/prompts.json'):
    with open('data/prompts.json', 'w', encoding='utf-8') as f:
        json.dump({
            "student_templates": [
                {"id": 1, "name": "Эсэ", "template": "Напішы эсэ на тэму '{topic}' на беларускай мове. Аб'ём: 300-400 слоў. Выкарыстоўвай літаратурную мову без русізмаў."},
                {"id": 2, "name": "Тэст", "template": "Ствары 5 тэставых пытанняў па тэме '{topic}' з 4 варыянтамі адказаў кожны."},
            ],
            "teacher_templates": [
                {"id": 1, "name": "Урок", "template": "Распрацуй план урока па тэме '{topic}' для 9 класа. Мэта, задачы, ход урока, хатняе заданне."},
                {"id": 2, "name": "Карткі", "template": "Ствары 10 картак з памылкамі па тэме '{topic}' для практыкавання вучняў."},
            ],
            "forbidden_words": ["в теченіе", "з-за", "па меры", "у дадзены момант", "як правіла"]
        }, f, ensure_ascii=False, indent=2)

# === FSM СТАНЫ (States) ===
class RoleStates(StatesGroup):
    choosing_role = State()
    waiting_name = State()
    in_menu = State()
    waiting_audit = State()       # Модуль 1: Аўдытар
    waiting_word = State()        # Модуль 4: Слоўнік
    choosing_test = State()       # Модуль 3: Тэсты
    prompt_template = State()     # Модуль 2: Канструктар
    prompt_topic = State()        # Модуль 2: Тэма

# === БАЗА ДАННЫХ (aiosqlite) ===
async def init_db():
    """Ініцыялізацыя БД для статыстыкі"""
    async with aiosqlite.connect('data/bot.db') as db:
        await db.execute('''
            CREATE TABLE IF NOT EXISTS stats (
                user_id INTEGER PRIMARY KEY,
                role TEXT,
                texts_checked INTEGER DEFAULT 0,
                total_ishp REAL DEFAULT 0,
                correct_answers INTEGER DEFAULT 0,
                total_answers INTEGER DEFAULT 0,
                errors_found INTEGER DEFAULT 0
            )
        ''')
        await db.commit()

async def update_stats(user_id, role=None, texts_checked=0, ishp=0, correct=0, total=0, errors=0):
    """Абнаўленне статыстыкі"""
    async with aiosqlite.connect('data/bot.db') as db:
        await db.execute('''
            INSERT INTO stats (user_id, role, texts_checked, total_ishp, correct_answers, total_answers, errors_found)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                role = COALESCE(?, role),
                texts_checked = texts_checked + ?,
                total_ishp = total_ishp + ?,
                correct_answers = correct_answers + ?,
                total_answers = total_answers + ?,
                errors_found = errors_found + ?
        ''', (user_id, role, texts_checked, ishp, correct, total, errors,
              role, texts_checked, ishp, correct, total, errors))
        await db.commit()

async def get_stats(user_id):
    """Атрыманне статыстыкі"""
    async with aiosqlite.connect('data/bot.db') as db:
        async with db.execute('SELECT * FROM stats WHERE user_id = ?', (user_id,)) as cursor:
            return await cursor.fetchone()

# === УТИЛИТЫ (Utilities) ===
def count_words(text):
    """Падлік слоў з улікам беларускіх літар ў, і, ґ і апострафа"""
    words = re.findall(r"[а-яёўіґa-z']+", text.lower())
    return len(words)

def calculate_ishp(errors_count, words_count):
    """Разлік ІШП = (K / N) * 100"""
    if words_count == 0:
        return 0.0
    return round((errors_count / words_count) * 100, 2)

def get_ishp_level(ishp):
    """Вызначэнне ўзроўню па шкале"""
    if ishp < 5:
        return "Высокі ✅"
    elif ishp < 15:
        return "Сярэдні ⚠️"
    else:
        return "Нізкі ❌"

def load_json(filename):
    """Загрузка JSON-файла"""
    with open(f'data/{filename}', 'r', encoding='utf-8') as f:
        return json.load(f)

# === КЛАВІЯТУРЫ (Keyboards) ===
def get_role_keyboard():
    """Клавіятура выбару ролі"""
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="👨‍🎓 Я вучань")],
            [KeyboardButton(text="👨‍🏫 Я настаўнік")]
        ],
        resize_keyboard=True
    )

def get_student_menu():
    """Меню вучня"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔍 Аўдытар", callback_data="auditor")],
        [InlineKeyboardButton(text="🛠 Канструктар", callback_data="prompt_student")],
        [InlineKeyboardButton(text="📝 Тэсты ЦЭ", callback_data="test_ce")],
        [InlineKeyboardButton(text="📖 Слоўнік", callback_data="dictionary")],
        [InlineKeyboardButton(text="📊 Мая статыстыка", callback_data="stats")],
        [InlineKeyboardButton(text="🔄 Змяніць ролю", callback_data="change_role")]
    ])

def get_teacher_menu():
    """Меню настаўніка"""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔍 Аўдытар", callback_data="auditor")],
        [InlineKeyboardButton(text="🛠 Канструктар", callback_data="prompt_teacher")],
        [InlineKeyboardButton(text="📝 Тэсты ЦЭ", callback_data="test_ce")],
        [InlineKeyboardButton(text="📖 Літ-фактчэкер", callback_data="lit_facts")],
        [InlineKeyboardButton(text="📊 Мая статыстыка", callback_data="stats")],
        [InlineKeyboardButton(text="🔄 Змяніць ролю", callback_data="change_role")]
    ])

def get_menu_for_role(role):
    """Меню ў залежнасці ад ролі"""
    return get_student_menu() if role == "student" else get_teacher_menu()

# === /start І ВИБАР РОЛІ ===
@dp.message(Command("start"))
async def cmd_start(message, state):
    await message.answer("Выбери роль:", reply_markup=get_role_keyboard())
    await state.set_state(RoleStates.choosing_role)

@dp.message(Command("role"))
async def cmd_role(message, state):
    await message.answer("Выбери новую роль:", reply_markup=get_role_keyboard())
    await state.set_state(RoleStates.choosing_role)

@dp.message(F.text.in_(["👨‍🎓 Я вучань", "👨‍🏫 Я настаўнік"]), RoleStates.choosing_role)
async def choose_role(message, state):
    role = "student" if "вучань" in message.text else "teacher"
    await state.update_data(role=role)
    await message.answer("Как тебя зовут?", reply_markup=None)
    await state.set_state(RoleStates.waiting_name)

@dp.message(RoleStates.waiting_name)
async def save_name(message, state):
    name = message.text
    data = await state.get_data()
    role = data.get("role")
    role_name = "вучань" if role == "student" else "настаўнік"

    # Сохраняем в БД
    await update_stats(message.from_user.id, role=role)

    await message.answer(
        f"Привет, {name}! Ты {role_name}. Выбери раздел:",
        reply_markup=get_menu_for_role(role)
    )
    await state.set_state(RoleStates.in_menu)

# === МОДУЛЬ 1: АЎДЫТАР ТЭКСТАЎ ===
@dp.callback_query(F.data == "auditor")
async def start_auditor(callback: types.CallbackQuery, state):
    await callback.message.answer(
        "🔍 <b>Аўдытар тэкстаў</b>\n\n"
        "Пришли текст (до 4000 знаков) или файл .txt\n"
        "Я найду ошибки и рассчитаю ІШП.",
        parse_mode="HTML"
    )
    await state.set_state(RoleStates.waiting_audit)
    await callback.answer()

@dp.message(RoleStates.waiting_audit)
async def audit_text(message, state):
    text = None

    # Вариант 1: Текст
    if message.text:
        text = message.text
        if len(text) > 4000:
            await message.answer("⚠️ Текст слишком длинный! Максимум 4000 знаков.")
            return

    # Вариант 2: Файл .txt
    elif message.document:
        if message.document.file_size > 2 * 1024 * 1024:
            await message.answer("⚠️ Файл слишком большой! Максимум 2 МБ.")
            return
        if not message.document.file_name.endswith('.txt'):
            await message.answer("⚠️ Поддерживается только формат .txt")
            return

        file = await bot.download(message.document)
        try:
            text = file.read().decode('utf-8')
        except UnicodeDecodeError:
            await message.answer("⚠️ Ошибка кодировки. Файл должен быть в UTF-8.")
            return

    # Вариант 3: Пустое/другое
    else:
        await message.answer("⚠️ Пришли текст или файл .txt")
        return

    if not text.strip():
        await message.answer("⚠️ Текст пустой!")
        return

    # ШАГ 1: Локальный анализ
    n = count_words(text)
    if n == 0:
        await message.answer("⚠️ Не удалось найти слова в тексте.")
        return

    dict_kalki = load_json('dict_kalki.json')
    local_errors = []
    for item in dict_kalki:
        if item['error'].lower() in text.lower():
            local_errors.append(item)

    # ШАГ 2: LLM-анализ (с fallback)
    llm_errors = []
    llm_available = True
    try:
        if LLM_API_KEY and LLM_API_KEY != "dummy":
            response = await asyncio.wait_for(
                llm_client.chat.completions.create(
                    model=LLM_MODEL,
                    messages=[
                        {"role": "system", "content": "Ты — белорусский языковой аудитор. Найди кальки, русизмы и маркеры машинного стиля. Верни строго JSON-массив: [{\"error\": \"...\", \"norm\": \"...\", \"rule\": \"...\", \"type\": \"калька|русизм|машынны_стыль\"}]. Если ошибок нет — верни []."},
                        {"role": "user", "content": text}
                    ],
                    response_format={"type": "json_object"}
                ),
                timeout=30  # Таймаут 30 секунд
            )
            llm_data = json.loads(response.choices[0].message.content)
            if isinstance(llm_data, list):
                llm_errors = llm_data
    except Exception as e:
        logger.warning(f"LLM API недоступен, работаем локально: {e}")
        llm_available = False

    # ШАГ 3: Объединение без дубликатов
    all_errors = local_errors.copy()
    seen = {item['error'].lower() for item in local_errors}
    for err in llm_errors:
        if err.get('error', '').lower() not in seen:
            all_errors.append({
                "error": err.get('error', ''),
                "norm": err.get('norm', ''),
                "rule": err.get('rule', ''),
                "category": err.get('type', 'LLM')
            })
            seen.add(err.get('error', '').lower())

    k = len(all_errors)
    ishp = calculate_ishp(k, n)
    level = get_ishp_level(ishp)

    # ШАГ 4: Отчёт
    mode = "🌐 Гибридный режим (локально + LLM)" if llm_available else "📴 Локальный режим (без LLM)"
    report = (
        f"📊 <b>Аудытар тэкстаў</b>\n"
        f"{mode}\n\n"
        f"📝 Тэкст: {len(text)} знакаў\n"
        f"🔢 Словаў: {n}\n"
        f"❌ Памылак знойдзена: {k}\n\n"
        f"📈 <b>ІШП: {ishp}%</b> ({level})\n"
    )

    if all_errors:
        report += "\n<b>Знойдзеныя памылкі:</b>\n"
        for i, err in enumerate(all_errors, 1):
            report += f"\n{i}. ❌ {err.get('error', '')} → ✅ {err.get('norm', '')}\n   📚 {err.get('rule', '')}"
    else:
        report += "\n✅ Памылак не знойдзена!"

    # Разбиение на 2 сообщения если длинное
    if len(report) > 4000:
        mid = len(report) // 2
        await message.answer(report[:mid], parse_mode="HTML")
        await message.answer(report[mid:], parse_mode="HTML")
    else:
        await message.answer(report, parse_mode="HTML")

    # Обновление статистики
    await update_stats(message.from_user.id, texts_checked=1, ishp=ishp, errors=k)

    # Возврат в меню
    data = await state.get_data()
    await message.answer("Выбери раздел:", reply_markup=get_menu_for_role(data.get('role')))
    await state.set_state(RoleStates.in_menu)

# === МОДУЛЬ 2: КАНСТРУКТАР ПРАМПТАЎ ===
@dp.callback_query(F.data.in_(["prompt_student", "prompt_teacher"]))
async def start_prompt_builder(callback: types.CallbackQuery, state):
    role = "student" if callback.data == "prompt_student" else "teacher"
    await state.update_data(prompt_role=role)

    prompts = load_json('prompts.json')
    templates = prompts[f"{role}_templates"]

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=t['name'], callback_data=f"ptmpl_{t['id']}")]
        for t in templates
    ])

    await callback.message.answer("Выбери шаблон промпта:", reply_markup=keyboard)
    await state.set_state(RoleStates.prompt_template)
    await callback.answer()

@dp.callback_query(F.data.startswith("ptmpl_"), RoleStates.prompt_template)
async def choose_prompt_template(callback: types.CallbackQuery, state):
    template_id = int(callback.data.split("_")[1])
    data = await state.get_data()
    role = data.get('prompt_role')

    prompts = load_json('prompts.json')
    templates = prompts[f"{role}_templates"]
    template = next((t for t in templates if t['id'] == template_id), None)

    if not template:
        await callback.message.answer("⚠️ Шаблон не найден")
        await callback.answer()
        return

    await state.update_data(prompt_template=template['template'])
    await callback.message.answer("Введи тему промпта:")
    await state.set_state(RoleStates.prompt_topic)
    await callback.answer()

@dp.message(RoleStates.prompt_topic)
async def generate_prompt(message, state):
    topic = message.text
    data = await state.get_data()
    template = data.get('prompt_template')
    prompts = load_json('prompts.json')

    # Подстановка темы
    prompt = template.replace('{topic}', topic)

    # Добавление блока запретов
    forbidden = prompts['forbidden_words']
    prompt += f"\n\nЗАБАРОНЫ: Не выкарыстоўвай наступныя словы і выразы: {', '.join(forbidden)}. Пазбягай русізмаў і тарашкевіцы."

    # Вывод в <code> для копирования
    await message.answer(
        f"🛠 <b>Гатовы промпт:</b>\n\n<code>{prompt}</code>\n\n"
        f"Нажми на текст, чтобы скопировать.",
        parse_mode="HTML"
    )

    # Возврат в меню
    await message.answer("Выбери раздел:", reply_markup=get_menu_for_role(data.get('role')))
    await state.set_state(RoleStates.in_menu)

# === МОДУЛЬ 3: ТЭСТЫ ЦЭ ===
@dp.callback_query(F.data == "test_ce")
async def show_test_list(callback: types.CallbackQuery, state):
    tests = load_json('ce_tests.json')

    keyboard = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"Тест {t['id']}: {t['section']}", callback_data=f"test_{t['id']}")]
        for t in tests
    ])

    await callback.message.answer("📝 <b>Выбери тест:</b>", reply_markup=keyboard, parse_mode="HTML")
    await state.set_state(RoleStates.choosing_test)
    await callback.answer()

@dp.callback_query(F.data.startswith("test_"), RoleStates.choosing_test)
async def show_test(callback: types.CallbackQuery, state):
    test_id = int(callback.data.split("_")[1])
    tests = load_json('ce_tests.json')
    test = next((t for t in tests if t['id'] == test_id), None)

    if not test:
        await callback.message.answer("⚠️ Тест не найден")
        await callback.answer()
        return

    await state.update_data(current_test=test)

    # Формирование вопроса
    question = f"📝 <b>{test['section']}</b>\n\n{test['question']}\n\n"
    options_keyboard = []
    for key, value in test['options'].items():
        options_keyboard.append([InlineKeyboardButton(text=f"⬜ {key}", callback_data=f"opt_{key}")])
    options_keyboard.append([InlineKeyboardButton(text="✅ Праверыць адказ", callback_data="check_answer")])

    await callback.message.answer(question, reply_markup=InlineKeyboardMarkup(inline_keyboard=options_keyboard), parse_mode="HTML")
    await callback.answer()

@dp.callback_query(F.data.startswith("opt_"))
async def select_option(callback: types.CallbackQuery, state):
    option = callback.data.split("_")[1]
    data = await state.get_data()
    selected = data.get('selected_options', [])

    if option in selected:
        selected.remove(option)
    else:
        selected.append(option)

    await state.update_data(selected_options=selected)
    await callback.answer(f"Выбрано: {', '.join(selected) if selected else 'ничего'}")

@dp.callback_query(F.data == "check_answer")
async def check_answer(callback: types.CallbackQuery, state):
    data = await state.get_data()
    test = data.get('current_test')
    selected = data.get('selected_options', [])

    if not test:
        await callback.message.answer("⚠️ Сначала выбери тест")
        await callback.answer()
        return

    if not selected:
        await callback.message.answer("⚠️ Сначала выбери вариант ответа!")
        await callback.answer()
        return

    correct = test.get('correct', [])
    is_correct = sorted(selected) == sorted(correct)

    correct_letters = ', '.join(correct)
    result = "✅ Правильно!" if is_correct else f"❌ Неправильно. Правильный ответ: {correct_letters}"

    await callback.message.answer(
        f"{result}\n\n📚 <b>Правило:</b> {test.get('rule', '')}",
        parse_mode="HTML"
    )

    # Обновление статистики
    await update_stats(callback.from_user.id, correct=1 if is_correct else 0, total=1)

    await state.update_data(selected_options=[])
    await callback.answer()

# === МОДУЛЬ 4: СЛОЎНІК І ЛІТ-ФАКТЧЭКЕР ===
@dp.callback_query(F.data == "dictionary")
async def start_dictionary(callback: types.CallbackQuery, state):
    await callback.message.answer("📖 <b>Слоўнік</b>: введи слово для поиска", parse_mode="HTML")
    await state.set_state(RoleStates.waiting_word)
    await callback.answer()

@dp.message(RoleStates.waiting_word)
async def search_word(message, state):
    word = message.text.lower().strip()
    dict_kalki = load_json('dict_kalki.json')

    results = [item for item in dict_kalki if word in item['error'].lower()]

    if results:
        for item in results:
            await message.answer(
                f"❌ <b>{item['error']}</b>\n"
                f"✅ {item['norm']}\n"
                f"📚 {item['rule']}\n"
                f"🏷 {item.get('category', '')}",
                parse_mode="HTML"
            )
    else:
        await message.answer(f"🔍 Слово '{word}' не найдено в базе.")

    data = await state.get_data()
    await message.answer("Выбери раздел:", reply_markup=get_menu_for_role(data.get('role')))
    await state.set_state(RoleStates.in_menu)

@dp.callback_query(F.data == "lit_facts")
async def start_lit_facts(callback: types.CallbackQuery, state):
    await callback.message.answer("📚 <b>Літ-фактчэкер</b>: введи автора или название произведения", parse_mode="HTML")
    await state.set_state(RoleStates.waiting_word)
    await callback.answer()

# Переиспользуем search_word для лит-фактчекера (можно разделить)
@dp.message(RoleStates.waiting_word)
async def search_word_or_lit(message, state):
    word = message.text.lower().strip()

    # Пробуем словарь
    dict_kalki = load_json('dict_kalki.json')
    dict_results = [item for item in dict_kalki if word in item['error'].lower()]

    # Пробуем лит-факты
    lit_facts = load_json('lit_facts.json')
    lit_results = [item for item in lit_facts if word in item['author'].lower() or word in item['title'].lower()]

    if dict_results:
        for item in dict_results:
            await message.answer(
                f"📖 <b>Слоўнік:</b>\n"
                f"❌ {item['error']} → ✅ {item['norm']}\n"
                f"📚 {item['rule']}",
                parse_mode="HTML"
            )

    if lit_results:
        for item in lit_results:
            await message.answer(
                f"📚 <b>Літ-фактчэкер:</b>\n"
                f"✍ {item['author']}\n"
                f"📖 {item['title']}\n"
                f"🎭 {item['genre_year']}\n"
                f"📏 Размер: {item['meter']}\n"
                f"✅ {item['facts']}\n"
                f"⚠ ИИ-галлюцинация: {item['ai_hallucination']}"
            )

    if not dict_results and not lit_results:
        await message.answer(f"🔍 '{word}' не найдено ни в словаре, ни в лит-фактах.")

    data = await state.get_data()
    await message.answer("Выбери раздел:", reply_markup=get_menu_for_role(data.get('role')))
    await state.set_state(RoleStates.in_menu)

# === МОДУЛЬ 5: МАЯ СТАТЫСТЫКА ===
@dp.callback_query(F.data == "stats")
async def show_stats(callback: types.CallbackQuery):
    stats = await get_stats(callback.from_user.id)

    if not stats:
        await callback.message.answer("📊 Статистика пуста. Проверь текст или пройди тест!")
        await callback.answer()
        return

    user_id, role, texts_checked, total_ishp, correct, total, errors = stats
    avg_ishp = round(total_ishp / texts_checked, 2) if texts_checked > 0 else 0
    accuracy = round((correct / total) * 100, 1) if total > 0 else 0
    role_name = "вучань" if role == "student" else "настаўнік"

    await callback.message.answer(
        f"📊 <b>Мая статыстыка</b> ({role_name})\n\n"
        f"📝 Проверено текстов: {texts_checked}\n"
        f"📈 Средний ІШП: {avg_ishp}%\n"
        f"❌ Найдено ошибок: {errors}\n"
        f"✅ Правильных ответов: {correct}/{total} ({accuracy}%)",
        parse_mode="HTML"
    )
    await callback.answer()

# === СМЕНА РОЛИ ===
@dp.callback_query(F.data == "change_role")
async def change_role(callback: types.CallbackQuery, state):
    await callback.message.answer("Выбери новую роль:", reply_markup=get_role_keyboard())
    await state.set_state(RoleStates.choosing_role)
    await callback.answer()

# === ЗАПУСК (Main) ===
async def main():
    await init_db()
    logger.info("✅ Бот «Мова-Аўдыт ШІ» запущен!")
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
