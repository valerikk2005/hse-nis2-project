# Название проекта

**Проектное задание:** [P07-A. DeathStarBench: хвостовая задержка](https://distsys.ru/osukhoroslov/nis2/src/branch/main/project-tasks/p07-a-deathstarbench-tail-latency.md)

**Участники:**

- Кривецкий Илья
- Бельский Артём
- Родионов Валерий

## Сокращённый запуск

| Конфигурация | Короткий запуск после подготовки окружения |
|---|---|
| `compose-post` ([6ecdc7f](https://github.com/valerikk2005/hse-nis2-project/tree/6ecdc7fa6d96c012f3deed43813ec5634e00a7fb)) | `make demo` из корня репозитория на указанном коммите. |
| `read-home-timeline` ([36731e4](https://github.com/valerikk2005/hse-nis2-project/tree/36731e49250bf7ed545a64224b8d9a7474903ad9)) | `bash wrk2/demo.sh /tmp/kt2-wrk2/wrk demonstration-reproduction` из `nis/checkpoints/02-home-timeline`. |
| `read-user-timeline` ([797b052](https://github.com/valerikk2005/hse-nis2-project/tree/797b052e7a36ce9fb77a584698f723e14c9007d0)) | `python3 experiments/bottleneck/demo.py --out /tmp/nis2-demo` из `DeathStarBench/socialNetwork`. |

## Навигация

- [Описание проекта](nis/project.md)
- [План эксперимента](nis/experiment-plan.md)
- [Контрольная точка 1](nis/checkpoints/01.md)
- [Контрольная точка 2](nis/checkpoints/02.md)
- [Контрольная точка 3](nis/checkpoints/03.md)
- [Состояние проекта](nis/status.md)
- [Результаты](nis/results.md)
- [Финальная версия](nis/final.md)
- Код: [путь]
- Тесты: [путь]
- Данные: [путь или описание внешнего хранилища]
