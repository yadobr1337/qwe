# План 1VPN
1. Разобрать last, сверить официальные API и правила платежей.
2. Смоделировать транзакции PostgreSQL, миграции, регистрацию, версии согласия, снимки тарифов.
3. Реализовать Remnawave, резервы сквадов, устройства, календарную выдачу и восстановление.
4. Реализовать ЮKassa, чеки, проверку событий, сверку, возвраты.
5. Собрать Telegram-кабинет, инструкции и администрирование с аудитом.
6. Добавить статистику, CSV, рассылки, техрежим, Redis и уведомления.
7. Подготовить Compose, HTTPS, бэкап, эксплуатацию.
8. Проверить сценарии раздела 21, гонки и сбои. Отдельно провести стендовые проверки с ключами владельца.
Bootstrap PostgreSQL and pin service boundaries — Реализовать ядро, сверить платежи и интерфейсы, запустить .venv/Scripts/python.exe -m pytest.
Reserve squad capacity and recover calendar grants — Подключить worker, FastAPI и развёртывание, прогнать полный набор.
Add webhook ingress, background processing and VPS deployment — Проверить сборку модулей и ASGI, описать конфигурацию и ограничения.
Integrate Stars, standalone YooKassa and recovery checks — Зафиксировать кабинет и панель, провести итоговую проверку.
Connect Telegram cabinet, administration, campaigns and reporting — Финальная проверка конфигурации и документации.
