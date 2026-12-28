# Схема и связи

Предметные таблицы: roles, users, categories, statuses, assets, incidents, incident_history, work_schedule, system_policy. Ещё 9 таблиц обслуживают Django.

Автор `incidents.author_id` и исполнитель `incidents.assignee_id` — разные ссылки на users. `incidents.status_id` хранит текущую стадию, `incident_history.status_id` — стадию события. Исполнитель и неопределимый старый исторический статус допускают NULL. Новые события приложения получают статус явно.

Внешние ключи задают 1:N; родитель может не иметь детей. M:N: users ↔ auth_group через users_groups; auth_group ↔ auth_permission через auth_group_permissions; users ↔ auth_permission через users_user_permissions. В каждой промежуточной таблице два FK и UNIQUE пары. Прикладная роль задаётся отдельным users.role_id.

Физические FK: NO ACTION, DEFERRABLE INITIALLY DEFERRED. Предметные ORM-ссылки используют PROTECT. Карточка и история сохраняются атомарно, строка карточки блокируется на время изменения. Runtime-роль PostgreSQL не имеет UPDATE/DELETE истории и DELETE инцидентов.

ERD: erd_domain.svg/drawio — 9 предметных таблиц; erd_full.svg/drawio — все 18. Линии R01–R09 предметные, R10–R18 служебные. Стрелка идёт от родительского PK к дочернему FK; мостик на пересечении не означает связь.

Справочники вынесены из карточки, промежуточные таблицы устраняют повторяющиеся группы. Исторические old_value/new_value — снимки фактов на момент изменения. Точные типы, ключи и CHECK находятся в моделях, миграциях и выводе verify_db. Известное совместимое отличие: auth_group_permissions.id физически bigint по миграциям, а автоматически созданная runtime-модель Django описывает integer.
