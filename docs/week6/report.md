# Week 6 Report: KopyaQ

## 1. Title details

| | |
| --- | --- |
| **App** | KopyaQ |
| **Setting** | A printing and photocopy shop near the MSU-IIT gate, Iligan City |
| **Name** | Joash Casino |
| **Student ID** | 2023-0857 |
| **Section** | CS3A |
| **Date** | December 7, 2026 |
| **Pull request** | [#13](https://github.com/joashcasino/ccc181/pull/13) |

## 2. Plan

[`plan.md`](plan.md) lists the eight questions KopyaQ must answer, each with who asks it, its requirement and the kind of query, and the nine API endpoints with their status codes. Two choices are my own:

- **Ate Joy's report** is the busiest hours for each service (new requirement FR-18), the report I promised in my Week 4 reflection.
- **KopyaQ's own resource** is paper sizes (FR-16, from the Week 4 survey): a new `paper_sizes` table, a *Paper today* box on the join form, *Paper stock* buttons on Manage services, and two API endpoints.

The full API is documented in [`docs/api.md`](../api.md).

## 3. Queries

Every query is in [`queries.py`](../../queries.py), written with `text()` and named parameters. The full SQL and an explanation of each one are in [`queries.md`](queries.md).

| Query | Kind | Where it appears | Requirement | Screenshot |
| --- | --- | --- | --- | --- |
| Staff dashboard | JOIN of three tables | Staff dashboard | FR-04, FR-05, FR-09 | ![Dashboard](screenshots/dashboard.png) |
| Position in line | Window function in a CTE | My place | FR-02 | ![My place](screenshots/my-place.png) |
| Daily summary | GROUP BY with FILTER, in a CTE | Reports, *Last 7 days* | FR-14 | ![Reports](screenshots/reports.png) |
| Today by service | LEFT JOIN with GROUP BY | Reports, *Today by service* | FR-06, FR-10 | (same screenshot) |
| Waiting longer than average | Scalar subquery | Dashboard, *Waiting long* badge | FR-10 | (dashboard screenshot) |
| **Ate Joy's busiest hours** | GROUP BY and HAVING in a CTE, RANK() in a subquery | Reports, *Busiest hours* | FR-18 | (reports screenshot) |
| Who left, per service, per day | GROUP BY with FILTER and HAVING | Reports, *Who left before being served* | FR-14 | (reports screenshot) |

The staff dashboard joins `tickets`, `users` and `services` in one query:

```sql
SELECT t.id, u.name AS person, s.name AS service, s.minutes_per_page,
       t.pages, t.is_rush, t.status, t.created_at,
       t.created_at < now() - (SELECT AVG(called_at - created_at)
                               FROM tickets WHERE called_at IS NOT NULL) AS waiting_long
FROM tickets t
JOIN users u    ON u.id = t.user_id
JOIN services s ON s.id = t.service_id
WHERE t.status IN ('waiting', 'called')
  AND (CAST(:service_id AS integer) IS NULL OR t.service_id = :service_id)
ORDER BY t.created_at, t.id
```

With 6 tickets on the dashboard, one page load went from **12** `SELECT` statements (Week 4) to **2**.

Position in line numbers each service's waiting tickets first, then picks one:

```sql
WITH line AS (
    SELECT id,
           ROW_NUMBER() OVER (PARTITION BY service_id ORDER BY created_at, id) AS position,
           COUNT(*)     OVER (PARTITION BY service_id)                         AS in_line
    FROM tickets
    WHERE status = 'waiting'
)
SELECT position, in_line FROM line WHERE id = :ticket_id
```

## 4. Correctness

From [`queries.md`](queries.md), section 8. Five tickets today: three for Photocopy, two for Print (black and white); two served, one left.

| Query | Expected (by hand) | Actual | Match? |
| --- | --- | --- | --- |
| Daily summary, today | joined 5, served 2, no-show 0, left 1, 40.0% | joined 5, served 2, no-show 0, left 1, 40.0% | Yes |
| Today by service | Photocopy 3, Print (black and white) 2, Binding / lamination 0, Print (colored) 0 | the same | Yes |
| Busiest hours | Photocopy 3 and Print (black and white) 2, in the current hour | the same | Yes |
| Who left, per service, per day | Print (black and white): left 1 of 2 | the same | Yes |
| Position in line | Liza is 2 of 2 in the Photocopy line | *You are number 2 of 2 in line* | Yes |

## 5. Concurrency

Details and full output in [`concurrency.md`](concurrency.md).

- **Two terminals with `FOR UPDATE`:** the second terminal waited about 3 seconds for the first to commit, then got the **same** ticket.
- **With `FOR UPDATE SKIP LOCKED`:** the second terminal did not wait and got the **next** ticket.

![FOR UPDATE: the second terminal waits](screenshots/lock-for-update.png)

![FOR UPDATE SKIP LOCKED: the second terminal gets ticket 2](screenshots/lock-skip-locked.png)
- **The race in my own setting:** KopyaQ serves one student per service at the counter. With `SKIP LOCKED` alone, 10 simultaneous Call next presses for Photocopy called **three** students to one photocopier. Locking the service row first (`FOR NO KEY UPDATE`) makes Call next for one service run one at a time: the same test now calls one student, and the other nine get "still at the counter". Joining is never blocked by this lock.
- **Double-tap on Join:** prevented by the partial UNIQUE index `uq_tickets_one_active`; the API answers 409.

## 6. Performance

Details and full plans in [`performance.md`](performance.md). Measured on my own machine (PostgreSQL 17 in Docker) with 180,349 practice tickets over 90 days, which I deleted afterwards by rebuilding the database from the migrations.

| Query | Before | After | What changed |
| --- | --- | --- | --- |
| Today by service | 28.683 ms, Parallel Seq Scan | 0.774 ms, Bitmap Index Scan on `ix_tickets_created_at` | About 37 times faster; reads today's 878 rows instead of the whole table |
| Waiting line for one service | 0.091 ms, Bitmap Index Scan on `uq_tickets_one_active` plus a Filter | 0.071 ms, Bitmap Index Scan on `ix_tickets_waiting`, no Filter | Already fast: my Week 4 partial UNIQUE index was being used |

The indexes are in the migration `add ticket indexes`. To use the `created_at` index, I wrote *today* as a time range instead of comparing `created_at::date`.

## 7. API

All endpoints are under `/api/v1` in the `api` blueprint ([`api.py`](../../api.py)), with one serializer per resource, limited and stable lists, and one JSON error format for 400, 404, 405, 409, 422 and 500. Full documentation: [`docs/api.md`](../api.md).

| Method and path | Purpose | Success | Errors |
| --- | --- | --- | --- |
| `GET /api/v1/services` | List active services | 200 | |
| `GET /api/v1/tickets` | List tickets, filtered and paged | 200 | 400 |
| `POST /api/v1/tickets` | Join the queue | 201 | 400, 409, 422 |
| `GET /api/v1/tickets/{id}` | One ticket with its position | 200 | 404 |
| `PATCH /api/v1/tickets/{id}` | Change status | 200 | 404, 409, 422 |
| `DELETE /api/v1/tickets/{id}` | Delete a mistaken ticket | 204 | 404 |
| `POST /api/v1/services/{id}/call-next` | Call the oldest waiting ticket | 200 | 404, 409 |
| `GET /api/v1/paper-sizes` | List paper sizes and stock | 200 | |
| `PATCH /api/v1/paper-sizes/{id}` | Mark in stock or out of stock | 200 | 404, 422 |

![201 Created from POST /api/v1/tickets](screenshots/api-success.png)

![409 Conflict from POST /api/v1/tickets: the same email joined the same service twice](screenshots/api-error.png)

## 8. Tests

The Postman collection [`kopyaq.postman_collection.json`](kopyaq.postman_collection.json) has 27 requests, at least one success and one failure for every endpoint, and 60 tests that check the status code and the response body. It runs as a story (list services, join, read, call next, serve, delete, check the 404) and saves ids in collection variables. I ran it with Newman, Postman's command-line Collection Runner (`npx newman run docs/week6/kopyaq.postman_collection.json`), against a freshly seeded database: 27 requests and 60 assertions, 0 failed. The text output is in [`test-output.txt`](test-output.txt).

![Newman Collection Runner results: 27 requests, 60 assertions, 0 failed](screenshots/postman-runner.png)

## 9. Reflection

What was hardest. Writing the queries went quickly because I used Claude to draft them, so the real work for me was running everything on my own machine and understanding why it broke. My first flask db upgrade hung with no error. I learned it was waiting for a lock: a psql session I had left inside BEGIN was still holding rows in tickets, and even closing the terminal did not end that transaction. I had to find it in pg_stat_activity and end it. That made Part 5 click for me: a lock lasts until COMMIT, not until you stop looking at it. In the two-terminal test I also kept getting confusing results until I noticed I was running both tests in the same session, and a transaction never blocks itself. Other small things also cost time: running db upgrade before the database was healthy, Postman converting my collection into its own folder format, and PowerShell garbling Newman's output. The biggest lesson is that a queryonly finished when I can run it again from a clean database and explain what it does.

What I would change in the API before the Flutter app. The ticket list calls queue_position once per ticket, which is another N+1 pattern. I would compute every position in one query with the window function, because the Flutter app will poll this endpoint often. I would also make the base URL configurable in the app, since an Android emulator reaches my laptop at 10.0.2.2, not 127.0.0.1. Finally, the staff endpoints (call next, serve, delete, paper stock) are open to anyone right now. Before a real app uses them, they need the staff login planned for Week 11 (FR-17).

## 10. Declaration

I used Claude (Anthropic) to draft the code for queries.py and api.py, the paper sizes feature, the Postman collection and the drafts of the Week 6 documents. I read, ran and tested all of it, and I can explain every query and endpoint.
