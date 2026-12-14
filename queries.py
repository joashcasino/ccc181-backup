"""SQL queries for the KopyaQ queue, written with text() and named parameters.

Every value goes in as a bound parameter (:service_id, :ticket_id), never with an f-string.
"""
from sqlalchemy import text

from models import Service, Ticket, db

# Part 2 and 4c: the staff dashboard in one round trip.
# Three tables joined, plus a scalar subquery for "waiting longer than average".
WAITING_LIST = text("""
    SELECT t.id,
           u.name             AS person,
           s.name             AS service,
           s.minutes_per_page,
           t.pages,
           t.is_rush,
           t.status,
           t.created_at,
           t.created_at < now() - (
               SELECT AVG(called_at - created_at)
               FROM tickets
               WHERE called_at IS NOT NULL
           ) AS waiting_long
    FROM tickets t
    JOIN users u    ON u.id = t.user_id
    JOIN services s ON s.id = t.service_id
    WHERE t.status IN ('waiting', 'called')
      AND (CAST(:service_id AS integer) IS NULL OR t.service_id = :service_id)
    ORDER BY t.is_rush DESC, t.created_at, t.id
""")


def waiting_list(service_id=None):
    """Waiting and called tickets with the person's name and the service (FR-04, FR-05, FR-09, FR-10)."""
    return db.session.execute(WAITING_LIST, {"service_id": service_id}).mappings().all()


# Part 3: position in line, per service, first come first served.
# The CTE numbers every waiting ticket first; only then does the outer query pick one.
POSITION = text("""
    WITH line AS (
        SELECT id,
               ROW_NUMBER() OVER (PARTITION BY service_id ORDER BY is_rush DESC, created_at, id) AS position,
               COUNT(*)     OVER (PARTITION BY service_id)                         AS in_line
        FROM tickets
        WHERE status = 'waiting'
    )
    SELECT position, in_line FROM line WHERE id = :ticket_id
""")


def queue_position(ticket_id):
    """Return (position, in_line) for a waiting ticket, or (None, None) if it is not waiting (FR-02)."""
    row = db.session.execute(POSITION, {"ticket_id": ticket_id}).first()
    return (row.position, row.in_line) if row else (None, None)


# Part 4a: the last 7 days, one pass with COUNT(*) FILTER, then a percentage from the CTE.
DAILY_SUMMARY = text("""
    WITH daily AS (
        SELECT (created_at AT TIME ZONE 'Asia/Manila')::date AS day,
               COUNT(*)                                     AS joined,
               COUNT(*) FILTER (WHERE status = 'served')    AS served,
               COUNT(*) FILTER (WHERE status = 'no-show')   AS no_show,
               COUNT(*) FILTER (WHERE status = 'left')      AS left_queue
        FROM tickets
        GROUP BY 1
    )
    SELECT day, joined, served, no_show, left_queue,
           ROUND(100.0 * served / joined, 1) AS served_pct
    FROM daily
    ORDER BY day DESC
    LIMIT 7
""")


def daily_summary():
    return db.session.execute(DAILY_SUMMARY).mappings().all()


# Part 4b: today by service. The date test is in ON, so services with no tickets today stay.
# "Today" is a range from Manila midnight, so the planner can use ix_tickets_created_at (Part 6).
# Writing (t.created_at AT TIME ZONE 'Asia/Manila')::date = today would give the same rows,
# but no plain index on created_at can be used for an expression like that.
SERVICES_TODAY = text("""
    WITH today AS (
        SELECT date_trunc('day', now() AT TIME ZONE 'Asia/Manila') AT TIME ZONE 'Asia/Manila' AS starts
    )
    SELECT s.name,
           COUNT(t.id)                      AS tickets,
           COALESCE(SUM(t.pages), 0)        AS pages,
           AVG(t.called_at - t.created_at)  AS avg_wait
    FROM services s
    CROSS JOIN today
    LEFT JOIN tickets t
           ON t.service_id = s.id
          AND t.created_at >= today.starts
          AND t.created_at <  today.starts + INTERVAL '1 day'
    GROUP BY s.name
    ORDER BY tickets DESC, s.name
""")


def services_today():
    return db.session.execute(SERVICES_TODAY).mappings().all()


# Part 4, Ate Joy's report (Week 4 reflection): the busiest hours for each service,
# so she knows when to ask a helper to watch the counter.
# GROUP BY + HAVING in a CTE, then RANK() in a subquery keeps each service's top 3 hours.
BUSIEST_HOURS = text("""
    WITH hourly AS (
        SELECT s.name AS service,
               EXTRACT(HOUR FROM t.created_at AT TIME ZONE 'Asia/Manila')::int AS hour,
               COUNT(*) AS tickets,
               SUM(t.pages) AS pages
        FROM tickets t
        JOIN services s ON s.id = t.service_id
        WHERE t.created_at >= now() - make_interval(days => :days)
        GROUP BY s.name, hour
        HAVING COUNT(*) >= :min_tickets
    )
    SELECT service, hour, tickets, pages
    FROM (
        SELECT hourly.*,
               RANK() OVER (PARTITION BY service ORDER BY tickets DESC) AS rnk
        FROM hourly
    ) ranked
    WHERE rnk <= 3
    ORDER BY service, rnk, hour
""")


def busiest_hours(days=30, min_tickets=1):
    return db.session.execute(BUSIEST_HOURS, {"days": days, "min_tickets": min_tickets}).mappings().all()


# FR-14: how many customers left before being served, per service, per day (last 7 days).
LEFT_BY_SERVICE = text("""
    SELECT (t.created_at AT TIME ZONE 'Asia/Manila')::date AS day,
           s.name                                          AS service,
           COUNT(*) FILTER (WHERE t.status = 'left')       AS left_queue,
           COUNT(*)                                        AS joined
    FROM tickets t
    JOIN services s ON s.id = t.service_id
    WHERE t.created_at >= now() - INTERVAL '7 days'
    GROUP BY day, s.name
    HAVING COUNT(*) FILTER (WHERE t.status = 'left') > 0
    ORDER BY day DESC, left_queue DESC, s.name
""")


def left_by_service():
    return db.session.execute(LEFT_BY_SERVICE).mappings().all()


# Part 5: call next safely.
def lock_service(service_id):
    """Lock one service row until commit, so only one Call next for that service runs at a time.

    FOR NO KEY UPDATE (key_share=True) still lets students join that service in the meantime:
    a new ticket only takes a KEY SHARE lock on its service, which does not conflict with it.
    """
    stmt = db.select(Service).filter_by(id=service_id).with_for_update(key_share=True)
    return db.session.scalars(stmt).first()


def counter_busy(service_id):
    """True if a ticket for this service is already called (Week 3 rule: one student at the counter)."""
    stmt = db.select(Ticket.id).filter_by(service_id=service_id, status="called").limit(1)
    return db.session.scalar(stmt) is not None


MAX_WAITING = 20  # the most students waiting in one service's line


def queue_full(service_id):
    """True when a service already has MAX_WAITING students waiting.
    Locks the service row first, so two students joining at the same moment can't both get in."""
    lock_service(service_id)
    waiting = db.session.scalar(
        db.select(db.func.count()).select_from(Ticket)
        .filter_by(service_id=service_id, status="waiting"))
    return waiting >= MAX_WAITING


def call_next(service_id):
    """Call the oldest waiting ticket for a service.

    Returns (ticket, None) on success, or (None, reason) with reason "busy" or "empty".
    Two staff can never get the same ticket, and never call two students for one service.
    """
    if lock_service(service_id) is None:
        db.session.rollback()
        return None, "missing"
    if counter_busy(service_id):
        db.session.rollback()  # ends the transaction and releases the lock
        return None, "busy"
    stmt = (db.select(Ticket)
            .filter_by(service_id=service_id, status="waiting")
            .order_by(Ticket.is_rush.desc(), Ticket.created_at, Ticket.id)
            .limit(1)
            .with_for_update(skip_locked=True))
    t = db.session.scalars(stmt).first()
    if t is None:
        db.session.rollback()
        return None, "empty"
    t.status = "called"
    t.called_at = db.func.now()
    db.session.commit()  # saves the change and releases both locks
    return t, None


def call_ticket(ticket_id):
    """Call one chosen ticket, with the same locks and the same one-at-the-counter rule.

    Used by the staff "call" action and by PATCH /api/v1/tickets/<id> with status "called".
    Returns (ticket, None), or (None, reason) with reason "missing", "busy" or "not-waiting".
    """
    t = db.session.get(Ticket, ticket_id)
    if t is None:
        return None, "missing"
    lock_service(t.service_id)
    t = db.session.scalars(
        db.select(Ticket).filter_by(id=ticket_id).with_for_update()
        .execution_options(populate_existing=True)).first()
    if t.status != "waiting":
        db.session.rollback()
        return None, "not-waiting"
    if counter_busy(t.service_id):
        db.session.rollback()
        return None, "busy"
    t.status = "called"
    t.called_at = db.func.now()
    db.session.commit()
    return t, None
