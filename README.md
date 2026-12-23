# Торговый бот для Freedom Broker (KASE)

Бот на Python для акций Казахстанской фондовой биржи (KASE). Каждые 5 минут в торговое время он получает котировки через API Freedom Broker, считает сигналы стратегий и отправляет их в Telegram. 

> ⚠️ Бот **не исполняет сделки**: он только присылает сигналы. Это учебный и исследовательский проект, а не инвестиционная рекомендация. Результаты на истории не гарантируют будущей доходности.

## Возможности

- **Котировки:** загрузка истории 5-минутных свечей и текущих котировок через API Freedom Broker, повторные попытки при сбоях сети.
- **Мониторинг:** 8 бумаг KASE по умолчанию (AIRA, ASBN, CCBN, HSBK, KEGC, KMGZ, KSPI, KZAP), анализ каждые 5 минут с 11:20 до 19:00.
- **Сигналы в Telegram:** BUY/SELL с ценой и значениями индикаторов.
- **Восстановление после перезапуска:** котировки текущего дня сохраняются в CSV и подхватываются при новом запуске.
- **Несколько стратегий:**
  - `TechnicalStrategy` — исходная: EMA 200 + MACD + Stochastic на 5-минутных свечах;
  - `OptimizedStrategy` — четыре стратегии, найденные бэктестом (подробности ниже).

(OPTIMIZATION_REPORT.md).

Позиции стратегий вычисляются из истории котировок, поэтому перезапуск бота не сбрасывает их состояние.

## Структура проекта

```
main.py                  — главный цикл: котировки → стратегия → Telegram
FreedomBroker.py         — работа с API Freedom Broker (история, текущие котировки)
TechnicalStrategy.py     — исходная стратегия (EMA200 + MACD + Stochastic)
OptimizedStrategy.py     — стратегии пробоя канала, ансамбль, ротация, шаблон сообщения
OPTIMIZATION_REPORT.md   — отчёт об оптимизации стратегий
settings.example.toml    — шаблон настроек (скопируйте в settings.toml)
chart_lab/               — анализ графиков в браузере: свечи из CSV, линии, индикаторы
requirements.txt         — зависимости
```

Файлы, которые создаются при работе и не хранятся в репозитории: `settings.toml`, `history_*.csv`, `quotes_*.csv`, `kzap_state.json`, `app.log`, `logs/`.

## Установка

Нужен Python 3.11 или новее.

```bash
git clone https://github.com/DmitriyNovikov0/Trading-bot-for-Freedom-Finance.git
cd Trading-bot-for-Freedom-Finance
python -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # Linux / macOS
pip install -r requirements.txt
```

## Настройка

Скопируйте шаблон и впишите свои данные:

```bash
copy settings.example.toml settings.toml      # Windows
# cp settings.example.toml settings.toml      # Linux / macOS
```

| Раздел | Параметр | Что это |
|---|---|---|
| `[credentials]` | `public_key`, `private_key` | API-ключи Freedom Broker |
| `[telegram]` | `bot_token` | токен бота от @BotFather |
| `[telegram]` | `chat_id` | чат, куда приходят сигналы |
| `[strategy]` | `tickers` | список бумаг, например `["KZAP.KZ", "HSBK.KZ"]` |
| `[strategy]` | `start_date` | с какой даты загружать историю (`ДД.ММ.ГГГГ`) |
| `[strategy]` | `interval_minutes`, `interval_seconds` | таймфрейм свечей и пауза между проверками |
| `[strategy]` | `min_rows_required` | минимум свечей для анализа (для `OptimizedStrategy` — не меньше 1000) |

> 🔒 **Никогда не коммитьте `settings.toml`.** Он указан в `.gitignore`.

## Запуск

```bash
python main.py                          # мониторинг и сигналы в Telegram
python main.py --save_history_tickers   # только сохранить историю в history_*.csv и выйти
```
## Анализ графиков

В папке `chart_lab` лежит страница для ручного анализа котировок. Откройте `chart_lab/index.html` двойным щелчком: нужен только браузер, интернет и сервер не нужны.

- Загрузка файлов `history_*.csv` и `quotes_*.csv` через выбор файла или перетаскиванием.
- Таймфреймы от 5 минут до месяца, индикаторы MA, EMA, Боллинджер, канал Дончиана, SAR, объём, MACD, RSI, ATR.
- Инструменты рисования: трендовые линии, лучи, горизонтали, каналы, уровни Фибоначчи, зоны, заметки.
- Таблица линий показывает, где цена относительно каждой линии и был ли пробой на последней свече.
- Линии выгружаются в JSON, формат описан в [chart_lab/README.md](chart_lab/README.md).

## Планы

- [ ] Методы покупки и продажи в `FreedomBroker` (баланс, позиции, заявки, отмена)
- [ ] Режим «без реальных заявок» (dry run) по умолчанию, лимитные заявки, лимиты суммы
- [ ] Журнал сделок и уведомления о каждой заявке

## Отказ от ответственности

Проект создан в учебных целях. Торговля на бирже связана с риском потери денег. Автор не несёт ответственности за решения, принятые на основе сигналов бота.
