-- Демонстрация фактической БД helpdesk_app. Выполнять в Query Tool pgAdmin 4.
-- Только чтение: сценарий не изменяет записи.
BEGIN READ ONLY;
SET LOCAL TIME ZONE 'Europe/Moscow';

-- 1. Имя БД, схема и версия сервера.
SELECT current_database() AS database_name, current_schema() AS schema_name, version();

-- 2. Фактические 18 таблиц: 9 прикладных и 9 служебных Django.
SELECT table_name FROM information_schema.tables
WHERE table_schema = 'public' AND table_type = 'BASE TABLE' ORDER BY table_name;

-- 3. Реестр с соединением справочников, актива и ответственного.
SELECT i.id, i.title, c.name AS category, a.inventory_code AS asset,
       s.name AS status, i.severity, i.confidentiality,
       u.username AS assignee, i.detected_at
FROM incidents AS i
JOIN categories AS c ON c.id = i.category_id
JOIN assets AS a ON a.id = i.asset_id
JOIN statuses AS s ON s.id = i.status_id
LEFT JOIN users AS u ON u.id = i.assignee_id
ORDER BY i.detected_at DESC;

-- 4. Атрибутный поиск: критичные и высокие активные инциденты.
SELECT i.id, i.title, s.name AS status
FROM incidents AS i JOIN statuses AS s ON s.id = i.status_id
WHERE i.severity IN ('high', 'critical') AND s.code <> 'closed'
ORDER BY i.detected_at DESC;

-- 5. Поиск по фрагменту названия и периоду обнаружения.
SELECT id, title, detected_at FROM incidents
WHERE title ILIKE '%письм%' AND detected_at >= CURRENT_DATE - INTERVAL '30 days';

-- 6. Агрегирование: данные диаграммы и количество по категориям.
SELECT c.name, COUNT(i.id) AS incident_count
FROM categories AS c LEFT JOIN incidents AS i ON i.category_id = c.id
GROUP BY c.id, c.name ORDER BY incident_count DESC, c.name;

-- 7. История первого демонстрационного инцидента.
SELECT h.incident_id, u.username AS actor, h.action_type, h.old_value, h.new_value, h.created_at
FROM incident_history AS h JOIN users AS u ON u.id = h.actor_id
WHERE h.incident_id = (SELECT MIN(id) FROM incidents)
ORDER BY h.created_at, h.id;

-- 8. Связь пользователей с тремя ролями (хеши паролей не выводятся).
SELECT u.username, r.name AS role, u.is_active
FROM users AS u LEFT JOIN roles AS r ON r.id = u.role_id ORDER BY u.username;

-- 9. Режим и расписание.
SELECT mode, enforce_schedule, reason FROM system_policy;
SELECT weekday, enabled, opens_at, closes_at FROM work_schedule ORDER BY weekday;

-- 10. Реальные определения PK, FK, UNIQUE, CHECK.
SELECT conrelid::regclass AS table_name, conname, pg_get_constraintdef(oid) AS definition
FROM pg_constraint WHERE connamespace = 'public'::regnamespace ORDER BY conrelid::regclass::text, conname;

-- 11. Реальные индексы.
SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY tablename, indexname;

-- 12. Технические учётные записи PostgreSQL; это не прикладные роли таблицы roles.
-- pg_roles не раскрывает хеши паролей.
SELECT current_user AS effective_connection, session_user AS login_role;
SELECT rolname, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls
FROM pg_roles WHERE rolname IN ('postgres', 'incidents_migrator', 'incidents_app', 'incidents_test')
ORDER BY rolname;

-- 13. Владелец рабочей базы и владельцы таблиц.
SELECT datname, pg_get_userbyid(datdba) AS owner FROM pg_database WHERE datname = current_database();
SELECT tablename, tableowner FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename;

-- 14. Реальные привилегии приложения по каждой из 18 таблиц.
SELECT tablename,
       has_table_privilege('incidents_app', format('%I.%I', schemaname, tablename), 'SELECT') AS can_select,
       has_table_privilege('incidents_app', format('%I.%I', schemaname, tablename), 'INSERT') AS can_insert,
       has_table_privilege('incidents_app', format('%I.%I', schemaname, tablename), 'UPDATE') AS can_update,
       has_table_privilege('incidents_app', format('%I.%I', schemaname, tablename), 'DELETE') AS can_delete,
       has_table_privilege('incidents_app', format('%I.%I', schemaname, tablename), 'TRUNCATE') AS can_truncate
FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename;

-- 15. CONNECT и USAGE разрешены; CREATE и TEMP запрещены.
SELECT has_database_privilege('incidents_app', current_database(), 'CONNECT') AS can_connect,
       has_database_privilege('incidents_app', current_database(), 'CREATE') AS can_create_schema,
       has_database_privilege('incidents_app', current_database(), 'TEMP') AS can_create_temp,
       has_schema_privilege('incidents_app', 'public', 'USAGE') AS can_use_schema,
       has_schema_privilege('incidents_app', 'public', 'CREATE') AS can_create_table;
-- 16. ВСЕ фактические FK: направление родитель.PK -> ребёнок.FK.
-- Уникальность проверяется именно для одиночного FK, не для составной пары.
SELECT con.conname AS fk_name,
       parent.relname AS parent_table, pk.attname AS parent_pk,
       child.relname AS child_table, fk.attname AS child_fk,
       NOT fk.attnotnull AS fk_allows_null,
       EXISTS (SELECT 1 FROM pg_constraint uq WHERE uq.conrelid=child.oid
               AND uq.contype IN ('p','u') AND uq.conkey=ARRAY[fk.attnum]) AS fk_is_unique,
       con.convalidated AS validated, pg_get_constraintdef(con.oid) AS definition
FROM pg_constraint con
JOIN pg_class child ON child.oid=con.conrelid
JOIN pg_namespace ns ON ns.oid=child.relnamespace
JOIN pg_class parent ON parent.oid=con.confrelid
JOIN LATERAL unnest(con.conkey,con.confkey) WITH ORDINALITY k(child_att,parent_att,position) ON TRUE
JOIN pg_attribute fk ON fk.attrelid=child.oid AND fk.attnum=k.child_att
JOIN pg_attribute pk ON pk.attrelid=parent.oid AND pk.attnum=k.parent_att
WHERE con.contype='f' AND ns.nspname='public'
ORDER BY child.relname,fk.attname;

-- 17. Пять независимых FK incidents. Автор и исполнитель — две разные роли users.
SELECT i.id, i.title, author.id AS author_id, author.username AS author,
       assignee.id AS assignee_id, assignee.username AS assignee,
       c.id AS category_id,c.name AS category,s.id AS status_id,s.name AS status,
       a.id AS asset_id,a.inventory_code
FROM incidents i JOIN users author ON author.id=i.author_id
LEFT JOIN users assignee ON assignee.id=i.assignee_id
JOIN categories c ON c.id=i.category_id JOIN statuses s ON s.id=i.status_id
JOIN assets a ON a.id=i.asset_id ORDER BY i.id;

-- 18. Исходные две FK истории и новая прямая FK на исторический статус.
-- Исторический статус не подменяется текущим статусом инцидента.
SELECT h.id,h.incident_id,i.title,h.actor_id,u.username,h.action_type,
       h.status_id,old_status.name AS status_at_event,current_status.name AS status_now,
       h.old_value,h.new_value,h.created_at
FROM incident_history h JOIN incidents i ON i.id=h.incident_id
JOIN users u ON u.id=h.actor_id
LEFT JOIN statuses old_status ON old_status.id=h.status_id
JOIN statuses current_status ON current_status.id=i.status_id
ORDER BY h.incident_id,h.created_at,h.id;

-- 19. users M:N auth_group через users_groups.
-- user_id ссылается на users.id; group_id — на auth_group.id, а не на users.id.
SELECT u.id AS user_id,u.username,ug.id AS membership_id,ug.group_id,g.name AS group_name
FROM users u LEFT JOIN users_groups ug ON ug.user_id=u.id
LEFT JOIN auth_group g ON g.id=ug.group_id ORDER BY u.id,g.id;

-- 20. auth_group M:N auth_permission через auth_group_permissions.
SELECT g.id AS group_id,g.name,gp.id AS assignment_id,gp.permission_id,p.codename,
       ct.app_label,ct.model
FROM auth_group g LEFT JOIN auth_group_permissions gp ON gp.group_id=g.id
LEFT JOIN auth_permission p ON p.id=gp.permission_id
LEFT JOIN django_content_type ct ON ct.id=p.content_type_id ORDER BY g.id,p.id;

-- 21. users M:N auth_permission через users_user_permissions.
SELECT u.id AS user_id,u.username,up.id AS assignment_id,up.permission_id,p.codename,
       ct.app_label,ct.model
FROM users u LEFT JOIN users_user_permissions up ON up.user_id=u.id
LEFT JOIN auth_permission p ON p.id=up.permission_id
LEFT JOIN django_content_type ct ON ct.id=p.content_type_id ORDER BY u.id,p.id;

-- 22. Три UNIQUE-пары и отсутствие дубликатов. Пустые назначения допустимы.
SELECT t.relname AS junction,c.conname,pg_get_constraintdef(c.oid)
FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
JOIN pg_namespace ns ON ns.oid=t.relnamespace
WHERE ns.nspname='public' AND c.contype='u'
  AND t.relname IN ('users_groups','auth_group_permissions','users_user_permissions')
ORDER BY t.relname;
SELECT 'users_groups' AS junction,COUNT(*) AS duplicate_pairs FROM
 (SELECT user_id,group_id FROM users_groups GROUP BY user_id,group_id HAVING COUNT(*)>1) d
UNION ALL SELECT 'auth_group_permissions',COUNT(*) FROM
 (SELECT group_id,permission_id FROM auth_group_permissions GROUP BY group_id,permission_id HAVING COUNT(*)>1) d
UNION ALL SELECT 'users_user_permissions',COUNT(*) FROM
 (SELECT user_id,permission_id FROM users_user_permissions GROUP BY user_id,permission_id HAVING COUNT(*)>1) d;
ROLLBACK;
