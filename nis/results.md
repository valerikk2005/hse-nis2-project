# Результаты

Результаты второй КТ подробно разобраны в [отчёте об экспериментах](../docs/experiments.md), сводка — в [checkpoints/02.md](checkpoints/02.md). Здесь описано, где лежат данные и как их получить заново.

## Конфигурации

- **Окружение:**
  - AWS m7i-flex.2xlarge: Xeon Platinum 8488C, 8 vCPU (4 ядра × 2 гиперпотока), 32 ГБ;
  - Ubuntu 26.04, ядро 7.0, Docker 29.1, cgroup v2.
- **Приложение:**
  - DeathStarBench `6ecb09706140f8730b5385c08f1386c654c3c526` скачивается в `third_party/` скриптом [scripts/fetch_dsb.sh](../scripts/fetch_dsb.sh);
  - образ `social-network-microservices:0.4.1`, все образы закреплены по digest в [deploy/docker-compose.yml](../deploy/docker-compose.yml);
  - nginx с access log и тегом `wrk_id` — [deploy/nginx/nginx.conf](../deploy/nginx/nginx.conf).
- **Варианты:** параметры серий и конфигураций A–D причинной проверки — в [плане эксперимента](experiment-plan.md#3-серии), планы кампаний — в [experiments/plans/](../experiments/plans/).
- **Параметры каждого запуска** записаны в его `meta.json`:
  - аргументы `run.py`;
  - cpuset и `cpu.max` всех контейнеров, прочитанные из cgroup;
  - digest образов, хеш кода;
  - число постов и записей лент до и после запуска.

## Входные данные и измерения

**Входные данные:**

- граф socfb-Reed98 из DSB (`socialNetwork/datasets/social-graph`);
- предзаполнение — [loadgen/prefill.py](../loadgen/prefill.py), 10 постов на пользователя; журнал — `results/pilot/prefill.log`;
- снимок `prefill10` создаётся локально командой `make prefill` и в репозиторий не входит.

**Измерения** в репозиторий не входят (см. [Внешние материалы](#внешние-материалы)). Один каталог на запуск: `results/<серия>/<тег>-r<интенсивность>-s<seed>/`. Серия и конфигурация — в имени, номер повтора — seed (101, 202, 303).

| Серия | Каталог в `results/` | Запусков |
|---|---|---|
| Пилот: поиск предела, влияние трассировки | `pilot/` | 17 |
| Проверка генератора | `wrk2check/` | 6 |
| Основная | `main/` | 27 |
| Причинная (A/B/C/D) | `causal/` | 24 |
| Соединения | `conns/` | 4 |
| Рост базы | `dbgrowth/` | 2 |
| Профиль «авторы по подписчикам» | `fanout/` | 4 |
| Без сохранения Redis | `nosave/` | 4 |
| Демонстрация | `demo/` | 1 |

Ход кампаний записан в `campaign.log` и `quick.jsonl` каждой серии и в `results/run_all.log`.

Файлы одного запуска:

| Файл | Формат и содержимое |
|---|---|
| `requests.csv.gz` | Каждый запрос: `tid,seq,conn,sched_us,sent_us,done_us,status`; время в мкс Unix, `done_us = 0` — не завершён к остановке |
| `access.log.gz` | access log nginx: `$msec $request_time $status $connection $connection_requests $http_x_request_id $uri` |
| `spans.json.gz` | Спаны OTLP JSON (20 % трасс) |
| `host.csv.gz`, `cpus.csv.gz` | Раз в секунду: CPU, троттлинг, PSI, ожидание CPU (schedstat) по контейнерам; занятость и steal по vCPU |
| `services.csv`, `spanmetrics.csv` | Агрегаты Prometheus за окно |
| `wrk2.txt` | Вывод wrk2 |
| `meta.json` | Параметры запуска, см. выше |
| `processed/` | Кэш обработки: `summary.json`, `queue.csv`, `queue_ts.csv.gz`, `cp.csv` (критический путь каждой трассы) |

Контрольные суммы SHA-256 всех файлов измерений (1 120 файлов) — [docs/results.sha256](../docs/results.sha256); проверка: `shasum -a 256 -c docs/results.sha256` из корня репозитория.

## Обработанные данные

- **Таблицы:**
  - [docs/img/main.csv](../docs/img/main.csv) — основная серия, строка на запуск;
  - [docs/img/causal_table.csv](../docs/img/causal_table.csv) — причинная проверка;
  - [docs/img/main_tail_ratio.csv](../docs/img/main_tail_ratio.csv) — H по ступеням и seed;
  - [docs/img/main_critical_path.csv](../docs/img/main_critical_path.csv) — состав критического пути;
  - [docs/img/wrk2check.csv](../docs/img/wrk2check.csv), [docs/img/wrk2check_md1.csv](../docs/img/wrk2check_md1.csv) — проверка генератора.
- **Графики:** [docs/img/](../docs/img/).
- **Промежуточные файлы:** `processed/` каждого запуска.

## Повторение экспериментов и обработка данных

Полные серии — на машине с 8 vCPU в той же раскладке (см. [план](experiment-plan.md#2-стенд-данные-и-нагрузка)), около 4,7 ч:

```text
make up && make init                     # стенд и граф
experiments/pilot.sh                     # заполнение, снимок, проверка лент, поиск предела, трассировка
experiments/validate_wrk2.sh             # генератор на эталонном сервере
python3 experiments/make_plans.py --k 1200 --rates 100,400,700,900,1000,1100,1200,1300,1450 \
    --causal-rates 1200,1400 --sampling 0.2 --out experiments/plans
experiments/run_all.sh                   # кампании main, causal, conns, dbgrowth, fanout
make campaign PLAN=nosave                # контроль без сохранения Redis
make demo                                # сквозной сценарий КТ2
```

Если предел на другой машине другой, `--k` и ступени выбираются по `results/pilot/quick.jsonl`.

Таблицы и графики из сохранённых измерений:

```text
python3 -m pip install -r analysis/requirements.txt
make process      # analysis/report.py process по каждому запуску (нужны spans.json.gz), 1–4 мин на запуск
make figures      # таблицы и графики docs/img/*
```

Если готовы кэши `processed/`, `make figures` спаны не читает. Исключения:

- графики трасс (`trace_*`) и критического пути;
- таблица причинной проверки.

Им нужны `spans.json.gz` или `processed/cp.csv`. Без спанов воспроизводятся:

- все величины по запросам: задержки, интенсивность, ошибки, устойчивость, H, очередь перед nginx — из `requests.csv.gz` и `access.log.gz`;
- очереди по сервисам — из `processed/queue*.csv`;
- CPU — из `host.csv.gz`.

## Внешние материалы

- **Все измерения** (`results/`, 3,7 ГБ: 89 запусков, из них спаны — 3,2 ГБ, логи запросов и access log — 0,3 ГБ, кэши обработки — 0,5 ГБ) не входят в репозиторий из-за объёма. Сейчас они хранятся у Артёма Бельского и передаются по запросу; целостность проверяется по [docs/results.sha256](../docs/results.sha256). В репозитории — то, что из них получено: таблицы и графики [docs/img/](../docs/img/), запись демонстрации и логи проверки лент [docs/demo/](../docs/demo/).
- **DeathStarBench** скачивается с GitHub по закреплённому коммиту. Образы Docker Hub закреплены по digest.

## Ограничения воспроизводимости

- **Сокращённый запуск** (`make demo`, [README](../README.md#сокращённый-запуск)) воспроизводит сквозной сценарий:
  - данные и проверку лент;
  - один запуск при 300 req/s и его обработку.

  Он не воспроизводит предел, рост хвоста и причинную проверку: для них нужны полные серии.
- **Абсолютные значения зависят от машины:** предел, p99 у перегиба, CPU на запрос. Раскладка по cpuset рассчитана на 8 vCPU с парами гиперпотоков 0/4, 1/5, 2/6, 3/7. На другой топологии номера vCPU задаются через `APP_CPUS`, `LOADGEN_CPUS`, `OBS_CPUS` и `--cpuset` в планах.
- **У самого предела p99 зависит от числа эпизодов BGSAVE Redis в окне.** Повторы при 1200 req/s расходятся в 2 раза. Выводы на это не опираются: см. [отчёт, раздел 9](../docs/experiments.md#9-ограничения).
