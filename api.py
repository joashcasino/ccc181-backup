"""KopyaQ REST API, version 1. Every path starts with /api/v1 and every answer is JSON.

The same rules as the web pages live here once, so the Flutter app, Postman and the
web pages all get the same behavior. See docs/api.md.
"""
from flask import Blueprint, current_app, request, url_for
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from werkzeug.exceptions import HTTPException

from models import PaperSize, Service, Ticket, User, db
from queries import call_next, call_ticket, queue_full, queue_position

api = Blueprint("api", __name__, url_prefix="/api/v1")


# ---------- One error format ----------

def problem(status, title, errors=None):
    """Every API error has the same shape: {"title": ..., "status": ..., "errors": {...}}."""
    body = {"title": title, "status": status}
    if errors:
        body["errors"] = errors
    return body, status


@api.errorhandler(HTTPException)
def http_error(e):
    return problem(e.code, e.name)


@api.app_errorhandler(404)
@api.app_errorhandler(405)
def routing_error(e):
    # A wrong URL or method never reaches the blueprint, so catch it app-wide
    # and answer in JSON only for API paths. Other pages keep Flask's HTML page.
    if request.path.startswith(api.url_prefix):
        return problem(e.code, e.name)
    return e


@api.errorhandler(Exception)
def server_error(e):
    db.session.rollback()
    current_app.logger.exception(e)
    return problem(500, "Something went wrong.")


# ---------- Serializers: exactly which fields leave the server ----------

def service_json(s):
    return {"id": s.id, "name": s.name, "minutes_per_page": float(s.minutes_per_page)}


def ticket_json(t):
    position, in_line = queue_position(t.id)
    return {
        "id": t.id,
        "name": t.user.name,  # the name Ate Joy calls out; the email never leaves the server
        "status": t.status,
        "service_id": t.service_id,
        "service": t.service.name,
        "pages": t.pages,
        "is_rush": t.is_rush,
        "position": position,
        "in_line": in_line,
        "created_at": t.created_at.isoformat(),
        "called_at": t.called_at.isoformat() if t.called_at else None,
    }


def paper_size_json(p):
    return {"id": p.id, "name": p.name, "in_stock": p.in_stock}


# ---------- Services ----------

@api.get("/services")
def list_services():
    stmt = db.select(Service).filter_by(active=True).order_by(Service.name)
    return [service_json(s) for s in db.session.scalars(stmt)]


@api.post("/services/<int:service_id>/call-next")
def api_call_next(service_id):
    db.get_or_404(Service, service_id)
    t, reason = call_next(service_id)  # the same locking query as the web page (Part 5)
    if reason == "busy":
        return problem(409, "Someone for this service is still at the counter.")
    if t is None:
        return problem(409, "No one is waiting for this service.")
    return ticket_json(t)


# ---------- Tickets ----------

STATUSES = {"waiting", "called", "served", "no-show", "left"}

# The allowed status changes. Anything else is 409 Conflict.
NEXT = {
    "waiting": {"called", "served", "no-show", "left"},
    "called": {"served", "no-show", "waiting"},
}


@api.get("/tickets")
def list_tickets():
    status = request.args.get("status", "waiting")
    if status not in STATUSES:
        return problem(400, f"Unknown status '{status}'.")
    limit = min(max(request.args.get("limit", 20, type=int), 1), 100)
    offset = max(request.args.get("offset", 0, type=int), 0)
    base = db.select(Ticket).filter_by(status=status)
    service_id = request.args.get("service_id", type=int)
    if service_id:
        base = base.filter_by(service_id=service_id)
    total = db.session.scalar(db.select(func.count()).select_from(base.subquery()))
    items = db.session.scalars(
        base.order_by(Ticket.created_at, Ticket.id).limit(limit).offset(offset)).all()
    return {"items": [ticket_json(t) for t in items],
            "total": total, "limit": limit, "offset": offset}


@api.get("/tickets/<int:ticket_id>")
def get_ticket(ticket_id):
    return ticket_json(db.get_or_404(Ticket, ticket_id))


def validate_ticket(data):
    """Check every field and collect every error, keyed by field name."""
    errors = {}
    name = data.get("name")
    if not isinstance(name, str) or not name.strip() or len(name.strip()) > 80:
        errors["name"] = "Required, up to 80 characters."
    email = data.get("email")
    if not isinstance(email, str) or "@" not in email or len(email.strip()) > 120:
        errors["email"] = "Enter a valid email address."
    pages = data.get("pages")
    if not isinstance(pages, int) or isinstance(pages, bool) or not 1 <= pages <= 1000:
        errors["pages"] = "Required whole number from 1 to 1000."
    if "is_rush" in data and not isinstance(data["is_rush"], bool):
        errors["is_rush"] = "Must be true or false."
    sid = data.get("service_id")
    if not isinstance(sid, int) or isinstance(sid, bool):  # True is also an int in Python
        errors["service_id"] = "Required integer."
    else:
        s = db.session.get(Service, sid)
        if s is None or not s.active:
            errors["service_id"] = "No such service."
    return errors


@api.post("/tickets")
def create_ticket():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return problem(400, "Body must be a JSON object.")
    errors = validate_ticket(data)
    if errors:
        return problem(422, "Invalid ticket.", errors)
    if queue_full(data["service_id"]):
        db.session.rollback()
        return problem(409, "This service's line is full. Try again later.")
    email = data["email"].strip().lower()
    user = db.session.scalar(db.select(User).filter_by(email=email))
    if user is None:
        user = User(name=data["name"].strip(), email=email)
    t = Ticket(user=user, service_id=data["service_id"], pages=data["pages"],
               is_rush=data.get("is_rush", False))
    db.session.add(t)
    try:
        db.session.commit()
    except IntegrityError:
        # uq_tickets_one_active: this person already waits for this service
        db.session.rollback()
        return problem(409, "This email already has an active ticket for this service.")
    return ticket_json(t), 201, {"Location": url_for("api.get_ticket", ticket_id=t.id)}


@api.patch("/tickets/<int:ticket_id>")
def update_ticket(ticket_id):
    t = db.get_or_404(Ticket, ticket_id)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or "status" not in data:
        return problem(422, "Invalid change.", {"status": "Required."})
    new = data["status"]
    if new not in STATUSES:
        return problem(422, "Invalid change.", {"status": f"Must be one of {sorted(STATUSES)}."})
    if new not in NEXT.get(t.status, set()):
        return problem(409, f"Cannot go from {t.status} to {new}.")
    if new == "called":
        # same locks and the same one-at-the-counter rule as Call next
        called, reason = call_ticket(t.id)
        if reason == "busy":
            return problem(409, "Someone for this service is still at the counter.")
        if called is None:
            return problem(409, "This ticket is no longer waiting.")
        return ticket_json(called)
    t.status = new
    if new == "waiting":
        t.called_at = None  # back in line, not called any more
    db.session.commit()
    return ticket_json(t)


@api.delete("/tickets/<int:ticket_id>")
def delete_ticket(ticket_id):
    db.session.delete(db.get_or_404(Ticket, ticket_id))
    db.session.commit()
    return "", 204


# ---------- Paper sizes (FR-16): KopyaQ's own resource ----------

@api.get("/paper-sizes")
def list_paper_sizes():
    stmt = db.select(PaperSize).order_by(PaperSize.id)
    return [paper_size_json(p) for p in db.session.scalars(stmt)]


@api.patch("/paper-sizes/<int:paper_size_id>")
def update_paper_size(paper_size_id):
    p = db.get_or_404(PaperSize, paper_size_id)
    data = request.get_json(silent=True)
    if not isinstance(data, dict) or not isinstance(data.get("in_stock"), bool):
        return problem(422, "Invalid change.", {"in_stock": "Required, true or false."})
    p.in_stock = data["in_stock"]
    db.session.commit()
    return paper_size_json(p)
