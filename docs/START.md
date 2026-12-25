# Обновление существующего проекта на Windows

Для чистого старта достаточно [README](../README.md). При обновлении используется новый том Compose `mura_pgdata`. В нём нет старых заказов. Старый том `pgdata` остаётся доступен с прежней конфигурацией. Не запускайте `down -v`, очистку томов или удаление данных Docker Desktop.

## Если важны старые данные

Перенос рассчитан на схему 01–04 из проекта, PostgreSQL 16 и локальный доверенный дамп. Переносятся данные схемы public, включая аудит, пароли в виде хешей и значения последовательностей. Роли создаются заново. Другие базы и произвольные изменения схемы не копируются.

1. Распакуйте архив отдельно. Сохраните копию старых файлов и локального .env вне репозитория. Дождитесь окончания операций, остановите сторонние записи. В старом каталоге запустите старую БД через `docker compose up -d --wait db`. Скопируйте туда только новый файл `scripts/transfer.ps1`. Пока оставьте старый compose.yaml.
2. Выполните в старом каталоге команду экспорта. Она остановит API. Проверьте сообщение Exported и сохраните копию backups/local.dump за пределами проекта. При сбое остановитесь. Вернуть старый API можно через `docker compose start api`.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File ./scripts/transfer.ps1 -Action Export
```

3. После успешного экспорта выполните `docker compose down` в старом каталоге. Скопируйте туда содержимое новой папки db-project с заменой файлов. Сохраните .git, исходный .env с DEMO_PASSWORD и backups. До импорта не запускайте start.ps1, он создаёт пользователей.
4. Выполните импорт в пустой том. Если база уже заполнена, скрипт остановится. Не очищайте её. Для отдельной попытки можно выбрать новое имя проекта Compose через `$env:COMPOSE_PROJECT_NAME='mura-transfer2'` в PowerShell и использовать его для всех последующих команд. Предварительно остановите запущенные сервисы, занимающие те же порты.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File ./scripts/transfer.ps1 -Action Import
```

5. Сравните суммы и количество строк со старой базой. Дождитесь PASS. При ошибке сверки сохраните оба тома и проверьте расхождения. После успеха выполните обычный запуск из README. Если меняли имя проекта через переменную среды, сохраните его в локальном .env. Для возврата к старой версии остановите новую командой `docker compose down`, восстановите старые файлы, .env и имя проекта, запустите прежний Compose с исходным томом. Новые записи автоматически в прежний том не переносятся.

## Если нужны только новые демоданные

В старом каталоге выполните `docker compose down`, обновите файлы и запустите start.ps1. Сохраните .git и .env. Для нового независимого каталога скрипт создаст свои пароли. В случае конфликта портов поменяйте PG_HOST_PORT или API_PORT в .env. Порт между контейнерами остаётся 5432. Если PostgreSQL уже создан, замена паролей в .env сама по себе не меняет пароли в базе.

## Как оформить изменения в Git

Выполняйте в существующем репозитории после проверки запуска. Сначала проверьте `git status --short`. Отделите собственные незавершённые правки. Сравните индекс через `git diff --cached --stat` перед каждым коммитом. Пример группировки для исходного архива команды.

```powershell
git add .dockerignore .env.example .gitignore Dockerfile compose.yaml compose.partner.yaml app/config.py app/main.py app/run_tests.py app/migrations.py app/check_partner.py db/bootstrap db/migration db/checks/rollback.sql db/queries db/views db/seed/perf.sql scripts/start.ps1 scripts/transfer.ps1 tests docs/START.md
git commit -m "fix: align database roles, SQL paths and Docker startup for MuraTicket"

git add app/benchmark.py app/lab.py docs/performance.md docs/plans
git commit -m "test: reproduce booking conflicts and compare query plans on seeded data"

git add README.md docs/contracts.md docs/Audit.md
git commit -m "docs: explain the data model, demo workflow and defense checks"
```

Проверьте `git status --short` и `git log -3 --oneline`. История существующих коммитов сохраняется. Архив не меняет название удалённого репозитория.
