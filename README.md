# Хвостовая задержка создания поста в DeathStarBench Social Network

**Проектное задание:** [P07-A. DeathStarBench: хвостовая задержка](https://distsys.ru/osukhoroslov/nis2/src/branch/main/project-tasks/p07-a-deathstarbench-tail-latency.md)

**Участники:**

- Кривецкий Илья
- Бельский Артём
- Родионов Валерий

## Сокращённый запуск

Сквозной пример второй КТ: заполненная база, проверка поста в лентах автора и подписчика, 60 с нагрузки 300 req/s текстовыми постами, обработка (задержка, интенсивность успешных запросов, ошибки, путь запроса по сервисам, очередь по сервисам). Подробно — [nis/checkpoints/02.md](nis/checkpoints/02.md).

Нужны Linux x86-64 с Docker (compose v2, buildx) и cgroup v2, не меньше 8 логических CPU (раскладка по умолчанию: приложение — vCPU 0,1,4,5, генератор — 3, наблюдаемость — 7; другие номера задаются переменными `APP_CPUS`, `LOADGEN_CPUS`, `OBS_CPUS`), 8 ГБ RAM, около 10 ГБ диска, Python 3.10+.

```bash
python3 -m pip install -r analysis/requirements.txt
make up        # DeathStarBench@6ecb0970 -> third_party/, образ wrk2 с патчами, 23 контейнера пути compose + наблюдаемость
make init      # социальный граф socfb-Reed98 (962 пользователя, 37 624 подписки)
make prefill   # 10 текстовых постов на пользователя, проверка лент, снимок базы prefill10
make demo      # experiments/demo.sh, ~4 мин -> results/demo/
make down      # остановить и удалить контейнеры и тома
```

Результат `make demo` — сводка в терминале (как в записи [docs/demo/demo.txt](docs/demo/demo.txt)) и файлы в `results/demo/`. Полные серии — [nis/results.md](nis/results.md).

## Навигация

- [Описание проекта](nis/project.md)
- [План эксперимента](nis/experiment-plan.md)
- [Контрольная точка 1](nis/checkpoints/01.md)
- [Контрольная точка 2](nis/checkpoints/02.md)
- [Контрольная точка 3](nis/checkpoints/03.md)
- [Состояние проекта](nis/status.md)
- [Результаты](nis/results.md)
- [Финальная версия](nis/final.md)
- Отчёт об экспериментах второй КТ: [docs/experiments.md](docs/experiments.md)
- Код: [deploy/](deploy/) (compose, nginx, патчи wrk2, наблюдаемость), [loadgen/](loadgen/) (сценарий нагрузки, заполнение и проверка лент, эталонный сервер), [experiments/](experiments/) (запуски и кампании), [analysis/](analysis/) (обработка, таблицы, графики), [scripts/](scripts/)
- Проверки: [loadgen/check_feeds.py](loadgen/check_feeds.py) (содержимое лент), [experiments/validate_wrk2.sh](experiments/validate_wrk2.sh) (генератор на эталонном сервере)
- Данные: измерения хранятся вне репозитория (каталог `results/`, 3,7 ГБ), см. [nis/results.md](nis/results.md); таблицы и графики отчёта — [docs/img/](docs/img/), запись демонстрации — [docs/demo/](docs/demo/)
