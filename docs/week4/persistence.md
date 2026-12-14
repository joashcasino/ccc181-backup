# KopyaQ persistence check (Week 4, Part 11)

**Result: NFR-01 passed.** Every ticket, status and join time was the same after stopping and restarting both Flask and the database container. A rebuild from an empty database with only the migrations and the seed command also worked.

On this Windows laptop, Smart App Control blocks the `flask.exe` launcher, so every Flask command was run as `python -m flask`. It does the same thing as `flask`.

## 1. Restart test (11a)

### Setup

I created five tickets across four services, then changed their statuses from the staff dashboard and My place:

| Ticket | Person | Service | What I did | Status before the restart |
|---|---|---|---|---|
| #1 | Kyla | Print (black and white) | Called, then served | served |
| #2 | Marco | Print (black and white) | Called | called |
| #3 | Liza | Photocopy | Left the queue from My place | left |
| #4 | Ken | Print (colored), rush | Nothing | waiting |
| #5 | Ana | Binding / lamination | Nothing | waiting |

### Before the restart

![Staff dashboard before the restart](screenshots/before-restart-dashboard.png)

![Tickets in psql before the restart](screenshots/before-restart-sql.png)

```
SELECT id, status, service_id, created_at FROM tickets ORDER BY id;

 id | status  | service_id |          created_at
----+---------+------------+-------------------------------
  1 | served  |          1 | 2026-11-07 13:23:05.124921+00
  2 | called  |          1 | 2026-11-07 13:23:30.105073+00
  3 | left    |          3 | 2026-11-07 13:23:51.001225+00
  4 | waiting |          2 | 2026-11-07 13:24:24.173948+00
  5 | waiting |          4 | 2026-11-07 13:24:36.541404+00
(5 rows)
```

### Restart steps

1. Stopped Flask with Ctrl + C.
2. `docker compose down` (without `-v`, so the `pgdata` volume was kept).
3. `docker compose ps` listed no running containers.
4. `docker compose up -d`, then `docker compose ps` until the database showed `healthy`.
5. Started Flask again with `python -m flask --app app run --debug`.

### After the restart

![Staff dashboard after the restart](screenshots/after-restart-dashboard.png)

![Tickets in psql after the restart](screenshots/after-restart-sql.png)

```
SELECT id, status, service_id, created_at FROM tickets ORDER BY id;

 id | status  | service_id |          created_at
----+---------+------------+-------------------------------
  1 | served  |          1 | 2026-11-07 13:23:05.124921+00
  2 | called  |          1 | 2026-11-07 13:23:30.105073+00
  3 | left    |          3 | 2026-11-07 13:23:51.001225+00
  4 | waiting |          2 | 2026-11-07 13:24:24.173948+00
  5 | waiting |          4 | 2026-11-07 13:24:36.541404+00
(5 rows)
```

### Comparison

All five rows match exactly, down to the microsecond of `created_at`. The dashboard also matches: Marco (#2) is still called, and Ken (#4) and Ana (#5) are still waiting, with the same join times. Kyla (served) and Liza (left) are not on the dashboard because it only lists waiting and called tickets, but the query shows both rows survived.

The data survived because PostgreSQL stores it in the named Docker volume `pgdata`, which `docker compose down` does not delete. In Week 3, the same restart emptied the Python `TICKETS` list.

## 2. Rebuild from scratch (11b)

This deletes all data on purpose, to prove the migrations alone can recreate the database.

```
docker compose down -v
docker compose up -d
docker compose ps
python -m flask --app app db upgrade
python -m flask --app app seed
```

![Rebuild output](screenshots/rebuild.png)

```
INFO  [alembic.runtime.migration] Running upgrade  -> e89b33bd3d94, Create users, services and tickets
INFO  [alembic.runtime.migration] Running upgrade e89b33bd3d94 -> 3676f85c20fd, add services.active
Seed done: 4 added, 0 already there.
```

**Result: passed.** Both migrations ran in order on the empty database, and the seed command added the four services. The join form listed all four services, and I joined a new ticket (#1), which opened My place as expected. No table or column exists only in my local database, and the app never uses `db.create_all()`.

From now on, I use plain `docker compose down` to stop the database. `docker compose down -v` deletes all data and is only for a deliberate rebuild.