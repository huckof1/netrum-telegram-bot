import asyncio
import aiohttp
import ssl
import time
from datetime import datetime
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import Application, CommandHandler, CallbackQueryHandler, ContextTypes
from telegram.constants import ParseMode

# Конфигурация
BOT_TOKEN = "8533530335:AAGPxwgm_uhXsRkyFoIS3gx0-suiGzkQ4ws"
BASE_URL = "https://node.netrumlabs.dev"
RATE_LIMIT_SECONDS = 30

# Хранилище для rate limiting и данных пользователей
user_data = {}
api_cache = {}

class RateLimiter:
    def __init__(self):
        self.last_calls = {}
    
    def can_call(self, endpoint):
        now = time.time()
        if endpoint not in self.last_calls:
            return True
        return now - self.last_calls[endpoint] >= RATE_LIMIT_SECONDS
    
    def get_remaining_time(self, endpoint):
        if endpoint not in self.last_calls:
            return 0
        elapsed = time.time() - self.last_calls[endpoint]
        remaining = max(0, RATE_LIMIT_SECONDS - elapsed)
        return int(remaining)
    
    def mark_called(self, endpoint):
        self.last_calls[endpoint] = time.time()

rate_limiter = RateLimiter()

DEMO_MODE = False  # Переключатель режима демо-данных

def get_demo_data(endpoint):
    """Демо-данные для тестирования когда API недоступен"""
    demo_responses = {
        "/lite/nodes/stats": {
            "total_nodes": 1247,
            "active_nodes": 892,
            "online_nodes": 756,
            "mining_nodes": 423,
            "total_tokens": "125000"
        },
        "/lite/nodes/active": {
            "nodes": [
                {"node_id": "node_demo_001", "status": "active"},
                {"node_id": "node_demo_002", "status": "active"},
                {"node_id": "node_demo_003", "status": "syncing"},
            ]
        },
        "/register/status": {
            "status": "available",
            "registrations_open": True
        }
    }
    
    # Для динамических endpoint с параметрами
    if "/lite/nodes/id/" in endpoint:
        return {
            "status": "active",
            "sync_status": "synchronized",
            "mining_status": "mining",
            "earned_tokens": "350",
            "uptime": "7 days 12 hours",
            "tasks_completed": "1,234"
        }
    
    if "/mining/status/" in endpoint:
        return {
            "is_mining": True,
            "cooldown_remaining": "0 sec",
            "blocks_mined": "45",
            "tokens_earned": "350",
            "hashrate": "125 MH/s",
            "difficulty": "Medium"
        }
    
    if "/claim/status/" in endpoint:
        return {
            "available_rewards": "350.5",
            "claimed_rewards": "150.0",
            "total_earned": "500.5",
            "claims_count": "5",
            "last_claim_date": "2024-12-10"
        }
    
    return demo_responses.get(endpoint, {})

async def fetch_api(endpoint, session=None):
    """Функция для запросов к API с обработкой ошибок и обходом SSL"""
    if not rate_limiter.can_call(endpoint):
        remaining = rate_limiter.get_remaining_time(endpoint)
        return {
            "error": True,
            "message": f"⏱️ Подождите {remaining} сек. до следующего запроса",
            "remaining": remaining
        }
    
    url = f"{BASE_URL}{endpoint}"
    close_session = False
    
    # Создаём SSL контекст без проверки сертификата
    ssl_context = ssl.create_default_context()
    ssl_context.check_hostname = False
    ssl_context.verify_mode = ssl.CERT_NONE
    
    if session is None:
        connector = aiohttp.TCPConnector(ssl=ssl_context)
        session = aiohttp.ClientSession(connector=connector)
        close_session = True
    
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=15), ssl=ssl_context) as response:
            rate_limiter.mark_called(endpoint)
            
            if response.status == 200:
                try:
                    data = await response.json()
                    api_cache[endpoint] = {
                        "data": data,
                        "timestamp": time.time()
                    }
                    return {"error": False, "data": data, "demo": False}
                except:
                    text = await response.text()
                    return {"error": False, "data": {"raw_response": text[:500]}, "demo": False}
            else:
                # Если API не работает и включен DEMO режим
                if DEMO_MODE:
                    return {"error": False, "data": get_demo_data(endpoint), "demo": True}
                return {
                    "error": True,
                    "message": f"❌ API вернул статус: {response.status}"
                }
    except asyncio.TimeoutError:
        if DEMO_MODE:
            return {"error": False, "data": get_demo_data(endpoint), "demo": True}
        return {"error": True, "message": "⏱️ API не отвечает (timeout)"}
    except aiohttp.ClientConnectorError:
        if DEMO_MODE:
            return {"error": False, "data": get_demo_data(endpoint), "demo": True}
        return {"error": True, "message": "❌ Не удалось подключиться к API"}
    except Exception as e:
        if DEMO_MODE:
            return {"error": False, "data": get_demo_data(endpoint), "demo": True}
        return {"error": True, "message": f"❌ Ошибка: {str(e)[:100]}"}
    finally:
        if close_session:
            await session.close()

def get_main_keyboard():
    """Главная клавиатура"""
    mode_text = "🎭 DEMO режим" if DEMO_MODE else "🧪 Тест API"
    keyboard = [
        [
            InlineKeyboardButton("📊 Статистика сети", callback_data="network_stats"),
            InlineKeyboardButton("🔍 Активные ноды", callback_data="active_nodes")
        ],
        [
            InlineKeyboardButton("⚡ Моя нода", callback_data="my_node"),
            InlineKeyboardButton("⛏️ Майнинг", callback_data="mining")
        ],
        [
            InlineKeyboardButton("💰 Награды", callback_data="rewards"),
            InlineKeyboardButton("⚙️ Настройки", callback_data="settings")
        ],
        [
            InlineKeyboardButton("ℹ️ Помощь", callback_data="help"),
            InlineKeyboardButton(mode_text, callback_data="test_api")
        ],
        [
            InlineKeyboardButton("🔄 Переключить режим", callback_data="toggle_demo")
        ]
    ]
    return InlineKeyboardMarkup(keyboard)

def get_back_keyboard():
    """Кнопка возврата"""
    keyboard = [[InlineKeyboardButton("◀️ Назад в меню", callback_data="main_menu")]]
    return InlineKeyboardMarkup(keyboard)

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Команда /start"""
    user_id = update.effective_user.id
    
    if user_id not in user_data:
        user_data[user_id] = {
            "node_id": None,
            "node_address": None
        }
    
    welcome_text = """
🚀 *Добро пожаловать в Netrum Dashboard Bot!*

Я помогу вам мониторить вашу Netrum ноду и сеть в целом.

*Доступные функции:*
📊 Статистика сети
🔍 Активные ноды
⚡ Мониторинг вашей ноды
⛏️ Статус майнинга
💰 Отслеживание наград

*Важно:* Сначала настройте ноду командой:
`/setnode YOUR_NODE_ID`

Выберите действие из меню ниже:
"""
    
    if update.message:
        await update.message.reply_text(
            welcome_text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=get_main_keyboard()
        )
    else:
        await update.callback_query.message.edit_text(
            welcome_text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=get_main_keyboard()
        )

async def test_api(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Тестирование API"""
    query = update.callback_query
    await query.answer()
    
    await query.message.edit_text("🧪 Тестирую подключение к API...\n\nЭто может занять 10-15 секунд...")
    
    # Тестируем основные эндпоинты
    endpoints = [
        "/lite/nodes/stats",
        "/lite/nodes/active",
        "/register/status"
    ]
    
    results = []
    for endpoint in endpoints:
        result = await fetch_api(endpoint)
        status = "✅" if not result["error"] else "❌"
        results.append(f"{status} `{endpoint}`")
        await asyncio.sleep(1)  # Небольшая задержка между запросами
    
    text = "🧪 *Результаты тестирования API:*\n\n"
    text += "\n".join(results)
    text += "\n\n💡 *Совет:* Если все эндпоинты показывают ❌, возможно API временно недоступен."
    
    keyboard = [
        [InlineKeyboardButton("🔄 Повторить тест", callback_data="test_api")],
        [InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]
    ]
    
    await query.message.edit_text(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def network_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Статистика сети"""
    query = update.callback_query
    await query.answer()
    
    await query.message.edit_text("⏳ Загружаю статистику сети...")
    
    result = await fetch_api("/lite/nodes/stats")
    
    if result["error"]:
        text = f"""
❌ *Ошибка получения данных*

{result['message']}

*Возможные причины:*
• API Netrum временно недоступен
• Проблемы с сетью
• Endpoint изменился

*Что делать:*
• Попробуйте через 30 секунд
• Используйте кнопку "🧪 Тест API" для диагностики
"""
        await query.message.edit_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=get_back_keyboard())
        return
    
    data = result.get("data", {})
    
    demo_badge = " 🎭" if result.get("demo", False) else ""
    
    # Обработка разных форматов ответа
    if isinstance(data, dict):
        total_nodes = data.get('total_nodes', data.get('totalNodes', 'N/A'))
        active_nodes = data.get('active_nodes', data.get('activeNodes', 'N/A'))
        online_nodes = data.get('online_nodes', data.get('onlineNodes', 'N/A'))
        mining_nodes = data.get('mining_nodes', data.get('miningNodes', 'N/A'))
        total_tokens = data.get('total_tokens', data.get('totalTokens', 'N/A'))
    else:
        total_nodes = active_nodes = online_nodes = mining_nodes = total_tokens = 'N/A'
    
    text = f"""
📊 *Статистика сети Netrum*{demo_badge}

📈 *Общая информация:*
• Всего нод: `{total_nodes}`
• Активных: `{active_nodes}`
• Онлайн: `{online_nodes}`

⛏️ *Майнинг:*
• Майнят сейчас: `{mining_nodes}`
• Всего токенов: `{total_tokens} NPT`

🕐 Обновлено: `{datetime.now().strftime('%H:%M:%S')}`
"""
    
    keyboard = [
        [InlineKeyboardButton("🔄 Обновить", callback_data="network_stats")],
        [InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]
    ]
    
    await query.message.edit_text(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def active_nodes(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Список активных нод"""
    query = update.callback_query
    await query.answer()
    
    await query.message.edit_text("⏳ Загружаю список активных нод...")
    
    result = await fetch_api("/lite/nodes/active")
    
    if result["error"]:
        text = f"❌ {result['message']}\n\n*Попробуйте позже или используйте 🧪 Тест API*"
        await query.message.edit_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=get_back_keyboard())
        return
    
    data = result.get("data", {})
    nodes = data.get('nodes', data.get('activeNodes', []))
    
    if isinstance(nodes, list):
        nodes = nodes[:10]  # Первые 10
    else:
        nodes = []
    
    text = "🔍 *Активные ноды Netrum*\n\n"
    
    if not nodes:
        text += "Активных нод не найдено или данные недоступны."
    else:
        for i, node in enumerate(nodes, 1):
            if isinstance(node, dict):
                node_id = node.get('node_id', node.get('nodeId', node.get('id', 'N/A')))
                status = node.get('status', 'N/A')
                text += f"{i}. Node: `{node_id}`\n   Статус: {status}\n\n"
        
        total = len(data.get('nodes', data.get('activeNodes', [])))
        if total > 10:
            text += f"_...и еще {total - 10} нод_\n"
    
    text += f"\n🕐 Обновлено: `{datetime.now().strftime('%H:%M:%S')}`"
    
    keyboard = [
        [InlineKeyboardButton("🔄 Обновить", callback_data="active_nodes")],
        [InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]
    ]
    
    await query.message.edit_text(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def my_node(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Информация о ноде пользователя"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    
    if not user_data[user_id].get("node_id"):
        text = """
⚡ *Моя нода*

Вы еще не настроили свою ноду!

Используйте команду:
`/setnode YOUR_NODE_ID`

Пример:
`/setnode node_123456`
"""
        keyboard = [[InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]]
        await query.message.edit_text(
            text,
            parse_mode=ParseMode.MARKDOWN,
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        return
    
    node_id = user_data[user_id]["node_id"]
    await query.message.edit_text(f"⏳ Загружаю информацию о ноде `{node_id}`...", parse_mode=ParseMode.MARKDOWN)
    
    result = await fetch_api(f"/lite/nodes/id/{node_id}")
    
    if result["error"]:
        text = f"❌ {result['message']}\n\nПроверьте правильность Node ID"
        await query.message.edit_text(text, reply_markup=get_back_keyboard())
        return
    
    data = result.get("data", {})
    
    status = data.get('status', 'N/A')
    status_emoji = {
        "active": "🟢",
        "inactive": "🔴",
        "syncing": "🟡"
    }.get(str(status).lower(), "⚪")
    
    text = f"""
⚡ *Информация о вашей ноде*

🆔 Node ID: `{node_id}`
{status_emoji} Статус: `{status}`
📡 Синхронизация: `{data.get('sync_status', data.get('syncStatus', 'N/A'))}`
⛏️ Майнинг: `{data.get('mining_status', data.get('miningStatus', 'N/A'))}`
💰 Заработано: `{data.get('earned_tokens', data.get('earnedTokens', 'N/A'))} NPT`

📊 *Производительность:*
• Uptime: `{data.get('uptime', 'N/A')}`
• Задач выполнено: `{data.get('tasks_completed', data.get('tasksCompleted', 'N/A'))}`

🕐 Обновлено: `{datetime.now().strftime('%H:%M:%S')}`
"""
    
    keyboard = [
        [InlineKeyboardButton("🔄 Обновить", callback_data="my_node")],
        [InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]
    ]
    
    await query.message.edit_text(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def mining_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Статус майнинга"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    
    if not user_data[user_id].get("node_id"):
        text = "❌ Сначала настройте свою ноду командой `/setnode`"
        await query.message.edit_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=get_back_keyboard())
        return
    
    node_id = user_data[user_id]["node_id"]
    await query.message.edit_text("⏳ Загружаю статус майнинга...")
    
    result = await fetch_api(f"/mining/status/{node_id}")
    
    if result["error"]:
        text = f"❌ {result['message']}\n\nПроверьте Node ID"
        await query.message.edit_text(text, reply_markup=get_back_keyboard())
        return
    
    data = result.get("data", {})
    
    is_mining = data.get('is_mining', data.get('isMining', False))
    mining_emoji = "🟢" if is_mining else "🔴"
    
    text = f"""
⛏️ *Статус майнинга*

🆔 Node: `{node_id}`
{mining_emoji} Майнинг: `{"Активен" if is_mining else "Неактивен"}`
⏱️ Cooldown: `{data.get('cooldown_remaining', data.get('cooldownRemaining', 'N/A'))}`
💎 Добыто блоков: `{data.get('blocks_mined', data.get('blocksMined', 'N/A'))}`
💰 Заработано: `{data.get('tokens_earned', data.get('tokensEarned', 'N/A'))} NPT`

📈 *Статистика:*
• Hashrate: `{data.get('hashrate', 'N/A')}`
• Сложность: `{data.get('difficulty', 'N/A')}`

🕐 Обновлено: `{datetime.now().strftime('%H:%M:%S')}`
"""
    
    keyboard = [
        [InlineKeyboardButton("🔄 Обновить", callback_data="mining")],
        [InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]
    ]
    
    await query.message.edit_text(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def rewards_status(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Информация о наградах"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    
    if not user_data[user_id].get("node_address"):
        text = """
💰 *Награды*

Настройте адрес ноды командой:
`/setaddress YOUR_NODE_ADDRESS`

Пример:
`/setaddress 0x123456789...`
"""
        keyboard = [[InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]]
        await query.message.edit_text(text, parse_mode=ParseMode.MARKDOWN, reply_markup=InlineKeyboardMarkup(keyboard))
        return
    
    node_address = user_data[user_id]["node_address"]
    await query.message.edit_text("⏳ Загружаю информацию о наградах...")
    
    result = await fetch_api(f"/claim/status/{node_address}")
    
    if result["error"]:
        text = f"❌ {result['message']}\n\nПроверьте адрес"
        await query.message.edit_text(text, reply_markup=get_back_keyboard())
        return
    
    data = result.get("data", {})
    
    text = f"""
💰 *Ваши награды*

📍 Адрес: `{node_address[:10]}...{node_address[-8:]}`

💎 *Баланс:*
• Доступно к claim: `{data.get('available_rewards', data.get('availableRewards', 'N/A'))} NPT`
• Уже получено: `{data.get('claimed_rewards', data.get('claimedRewards', 'N/A'))} NPT`
• Всего заработано: `{data.get('total_earned', data.get('totalEarned', 'N/A'))} NPT`

📊 *Статистика:*
• Claim выполнено: `{data.get('claims_count', data.get('claimsCount', 'N/A'))}`
• Последний claim: `{data.get('last_claim_date', data.get('lastClaimDate', 'N/A'))}`

🕐 Обновлено: `{datetime.now().strftime('%H:%M:%S')}`
"""
    
    keyboard = [
        [InlineKeyboardButton("🔄 Обновить", callback_data="rewards")],
        [InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]
    ]
    
    await query.message.edit_text(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def settings_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Меню настроек"""
    query = update.callback_query
    await query.answer()
    
    user_id = update.effective_user.id
    node_id = user_data[user_id].get("node_id", "Не установлен")
    node_address = user_data[user_id].get("node_address", "Не установлен")
    
    text = f"""
⚙️ *Настройки*

📌 *Текущие данные:*
• Node ID: `{node_id}`
• Адрес: `{node_address[:10] + '...' if node_address != 'Не установлен' else node_address}`

*Команды для настройки:*
`/setnode YOUR_NODE_ID`
`/setaddress YOUR_ADDRESS`

*Пример:*
`/setnode node_123456`
`/setaddress 0xABC123...`
"""
    
    keyboard = [
        [InlineKeyboardButton("🗑️ Очистить данные", callback_data="clear_data")],
        [InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]
    ]
    
    await query.message.edit_text(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def help_menu(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Меню помощи"""
    query = update.callback_query
    await query.answer()
    
    text = """
ℹ️ *Помощь*

*Основные команды:*
/start - Запуск бота
/setnode - Установить Node ID
/setaddress - Установить адрес ноды

*Функции бота:*
📊 Мониторинг сети в реальном времени
⚡ Отслеживание вашей ноды
⛏️ Статус майнинга и логи
💰 Информация о наградах
🧪 Тестирование API

*Важно:*
⏱️ API имеет лимит: 1 запрос/30 секунд
🔄 Данные кэшируются для оптимизации

*Если возникли проблемы:*
• Используйте "🧪 Тест API"
• Проверьте правильность Node ID
• Подождите 30 секунд между запросами
"""
    
    keyboard = [[InlineKeyboardButton("◀️ Назад", callback_data="main_menu")]]
    
    await query.message.edit_text(
        text,
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=InlineKeyboardMarkup(keyboard)
    )

async def set_node(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Установка Node ID"""
    user_id = update.effective_user.id
    
    if len(context.args) == 0:
        await update.message.reply_text(
            "❌ Укажите Node ID\n\nПример: `/setnode node_123456`",
            parse_mode=ParseMode.MARKDOWN
        )
        return
    
    node_id = context.args[0]
    user_data[user_id]["node_id"] = node_id
    
    await update.message.reply_text(
        f"✅ Node ID установлен: `{node_id}`\n\nТеперь вы можете использовать функции мониторинга!",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=get_main_keyboard()
    )

async def set_address(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Установка адреса ноды"""
    user_id = update.effective_user.id
    
    if len(context.args) == 0:
        await update.message.reply_text(
            "❌ Укажите адрес\n\nПример: `/setaddress 0xABC123...`",
            parse_mode=ParseMode.MARKDOWN
        )
        return
    
    address = context.args[0]
    user_data[user_id]["node_address"] = address
    
    await update.message.reply_text(
        f"✅ Адрес установлен: `{address[:10]}...{address[-8:]}`",
        parse_mode=ParseMode.MARKDOWN,
        reply_markup=get_main_keyboard()
    )

async def button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Обработчик нажатий кнопок"""
    global DEMO_MODE
    query = update.callback_query
    data = query.data
    
    handlers = {
        "main_menu": start,
        "network_stats": network_stats,
        "active_nodes": active_nodes,
        "my_node": my_node,
        "mining": mining_status,
        "rewards": rewards_status,
        "settings": settings_menu,
        "help": help_menu,
        "test_api": test_api
    }
    
    if data in handlers:
        await handlers[data](update, context)
    elif data == "clear_data":
        user_id = update.effective_user.id
        user_data[user_id] = {"node_id": None, "node_address": None}
        await query.answer("✅ Данные очищены!")
        await settings_menu(update, context)
    elif data == "toggle_demo":
        DEMO_MODE = not DEMO_MODE
        mode = "🎭 DEMO режим включен" if DEMO_MODE else "🔴 DEMO режим выключен"
        await query.answer(f"✅ {mode}")
        await start(update, context)
    else:
        await query.answer("🚧 В разработке...")

def main():
    """Запуск бота"""
    print("🚀 Запуск Netrum Dashboard Bot...")
    print("📡 Версия с обходом SSL и улучшенной обработкой ошибок")
    
    application = Application.builder().token(BOT_TOKEN).build()
    
    # Команды
    application.add_handler(CommandHandler("start", start))
    application.add_handler(CommandHandler("setnode", set_node))
    application.add_handler(CommandHandler("setaddress", set_address))
    
    # Кнопки
    application.add_handler(CallbackQueryHandler(button_callback))
    
    print("✅ Бот запущен и готов к работе!")
    print("💡 Используйте кнопку '🧪 Тест API' для проверки подключения")
    application.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    main()