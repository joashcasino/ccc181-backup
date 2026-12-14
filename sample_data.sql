-- KopyaQ sample data: 30 students, about 2 weeks of finished tickets, and a live queue for today.
-- Run AFTER `flask db upgrade` and `flask seed` (it needs the services).
-- Safe to run again: it removes the old sample tickets first. Real users and tickets are not touched.

BEGIN;

-- 1. Students. Emails end in @sample.kopyaq so the sample is easy to find and remove.
INSERT INTO users (name, email)
SELECT n, lower(replace(n, ' ', '.')) || '@sample.kopyaq'
FROM unnest(ARRAY[
  'Juan Cruz', 'Maria Santos', 'Jose Reyes', 'Ana Bautista', 'Mark Villanueva',
  'Grace Mendoza', 'Paolo Garcia', 'Kristine Ramos', 'Carlo Aquino', 'Bea Navarro',
  'Miguel Torres', 'Andrea Lim', 'Rafael Dela Cruz', 'Jasmine Flores', 'Nico Castillo',
  'Trisha Gonzales', 'Ivan Morales', 'Camille Rivera', 'Leo Fernandez', 'Patricia Tan',
  'Adrian Salazar', 'Nicole Pascual', 'Kevin Ocampo', 'Hannah Domingo', 'Ramon Aguilar',
  'Sofia Mercado', 'Gabriel Lopez', 'Isabel Cortez', 'Daniel Manalo', 'Joyce Abad'
]) AS n
ON CONFLICT (email) DO NOTHING;

-- 2. Remove earlier sample tickets, so running this twice doesn't double everything.
DELETE FROM tickets
WHERE user_id IN (SELECT id FROM users WHERE email LIKE '%@sample.kopyaq');

-- 3. History: 200 finished tickets over the last 13 days, 8 AM to 6 PM Manila time.
--    75% served, 13% no-show, 12% left. Served and no-show tickets have a called_at.
WITH u AS (SELECT array_agg(id ORDER BY id) AS ids FROM users WHERE email LIKE '%@sample.kopyaq'),
     s AS (SELECT array_agg(id ORDER BY id) AS ids FROM services WHERE active),
     r AS (
       SELECT g, random() + 0 * g AS r1, random() AS r2, random() AS r3,
              random() AS r4, random() AS r5, random() AS r6, random() AS r7
       FROM generate_series(1, 200) AS g
     ),
     made AS (
       SELECT u.ids[1 + floor(r.r6 * array_length(u.ids, 1))::int] AS user_id,
              s.ids[1 + floor(r.r7 * array_length(s.ids, 1))::int] AS service_id,
              1 + floor(r.r5 * 80)::int AS pages,
              r.r3 < 0.15 AS is_rush,
              CASE WHEN r.r4 < 0.75 THEN 'served'
                   WHEN r.r4 < 0.88 THEN 'no-show'
                   ELSE 'left' END AS status,
              (date_trunc('day', now() AT TIME ZONE 'Asia/Manila')
                 - (1 + floor(r.r1 * 13)) * INTERVAL '1 day'
                 + (8 + floor(r.r2 * 10)) * INTERVAL '1 hour'
                 + floor(r.r5 * 60) * INTERVAL '1 minute') AT TIME ZONE 'Asia/Manila' AS created_at,
              (2 + floor(r.r3 * 25)) * INTERVAL '1 minute' AS wait
       FROM r, u, s
     )
INSERT INTO tickets (user_id, service_id, pages, is_rush, status, created_at, called_at)
SELECT user_id, service_id, pages, is_rush, status, created_at,
       CASE WHEN status IN ('served', 'no-show') THEN created_at + wait END
FROM made;

-- 4. Today, already finished: 10 served tickets from the last 3 hours.
WITH u AS (SELECT array_agg(id ORDER BY id) AS ids FROM users WHERE email LIKE '%@sample.kopyaq'),
     s AS (SELECT array_agg(id ORDER BY id) AS ids FROM services WHERE active)
INSERT INTO tickets (user_id, service_id, pages, is_rush, status, created_at, called_at)
SELECT u.ids[g + 10], s.ids[1 + g % array_length(s.ids, 1)], 5 * g, false, 'served',
       now() - (190 - g * 15) * INTERVAL '1 minute',
       now() - (180 - g * 15) * INTERVAL '1 minute'
FROM generate_series(1, 10) AS g, u, s;

-- 5. The live queue: 8 different students, one ticket each, spread over the services.
--    Student 1 is at the counter (called); the rest are waiting. Students 3 and 6 are rush.
WITH u AS (SELECT array_agg(id ORDER BY id) AS ids FROM users WHERE email LIKE '%@sample.kopyaq'),
     s AS (SELECT array_agg(id ORDER BY id) AS ids FROM services WHERE active)
INSERT INTO tickets (user_id, service_id, pages, is_rush, status, created_at, called_at)
SELECT u.ids[g], s.ids[1 + g % array_length(s.ids, 1)], 3 + g * 4, g IN (3, 6),
       CASE WHEN g = 1 THEN 'called' ELSE 'waiting' END,
       now() - (45 - g * 5) * INTERVAL '1 minute',
       CASE WHEN g = 1 THEN now() - INTERVAL '2 minutes' END
FROM generate_series(1, 8) AS g, u, s;

COMMIT;

-- What you should see now:
SELECT status, COUNT(*) AS tickets
FROM tickets
WHERE user_id IN (SELECT id FROM users WHERE email LIKE '%@sample.kopyaq')
GROUP BY status
ORDER BY status;
