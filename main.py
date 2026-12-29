import calendar
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from fastapi import Depends, FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from auth import authenticate, get_current_user, login_required
from database import get_db, init_tables
from seed import seed_users
from sr_service import (
    assign_service_request,
    build_calendar_day_map,
    complete_service_request,
    create_service_request,
    estimate_processing_effort,
    find_similar_resolved_requests,
    get_assignee_stats,
    get_my_schedule,
    get_service_request,
    list_assignable_users,
    list_service_requests,
    search_service_requests_by_text,
    validate_process_form,
    validate_sr_form,
)

BASE_DIR = Path(__file__).resolve().parent


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_tables()
    seed_users()
    yield


app = FastAPI(title="ITSM System", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))


def _base_context(request: Request, user, active_menu: str):
    return {
        "request": request,
        "active_menu": active_menu,
        "current_user": user,
    }


def _register_context(request: Request, user, form: dict | None = None, errors: dict | None = None):
    form = form or {}
    if not form.get("requester_id"):
        form["requester_id"] = str(user.id)
    if not form.get("department") and user.department:
        form["department"] = user.department
    return {
        **_base_context(request, user, "register"),
        "form": form,
        "errors": errors or {},
    }


@app.get("/", response_class=HTMLResponse)
def home(request: Request, db: Session = Depends(get_db)):
    if get_current_user(request, db):
        return RedirectResponse(url="/register", status_code=303)
    return RedirectResponse(url="/login", status_code=303)


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, db: Session = Depends(get_db)):
    if get_current_user(request, db):
        return RedirectResponse(url="/register", status_code=303)
    return templates.TemplateResponse("login.html", {"request": request})


@app.post("/login", response_class=HTMLResponse)
def login_submit(
    request: Request,
    email: str = Form(""),
    password: str = Form(""),
    db: Session = Depends(get_db),
):
    user = authenticate(db, email, password)
    if not user:
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "email": email, "error": "이메일 또는 비밀번호가 올바르지 않습니다."},
            status_code=400,
        )

    response = RedirectResponse(url="/register", status_code=303)
    response.set_cookie("user_id", str(user.id), httponly=True, max_age=60 * 60 * 8)
    return response


@app.get("/logout")
def logout():
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie("user_id")
    return response


@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request, db: Session = Depends(get_db)):
    user = login_required(request, db)
    if isinstance(user, RedirectResponse):
        return user
    return templates.TemplateResponse("register.html", _register_context(request, user))


@app.post("/register", response_class=HTMLResponse)
def register_submit(
    request: Request,
    title: str = Form(""),
    department: str = Form(""),
    request_type: str = Form(""),
    priority: str = Form(""),
    hoped_date: str = Form(""),
    description: str = Form(""),
    db: Session = Depends(get_db),
):
    user = login_required(request, db)
    if isinstance(user, RedirectResponse):
        return user

    form = {
        "title": title,
        "requester_id": str(user.id),
        "department": department or (user.department or ""),
        "request_type": request_type,
        "priority": priority,
        "hoped_date": hoped_date,
        "description": description,
    }

    errors = validate_sr_form(form)
    if errors:
        return templates.TemplateResponse(
            "register.html",
            _register_context(request, user, form, errors),
            status_code=400,
        )

    create_service_request(db, form, user)
    return RedirectResponse(url="/list?registered=1", status_code=303)


@app.get("/list", response_class=HTMLResponse)
def list_page(request: Request, db: Session = Depends(get_db)):
    user = login_required(request, db)
    if isinstance(user, RedirectResponse):
        return user

    query = (request.query_params.get("q") or "").strip()
    similarity_scores: dict[int, float] = {}
    detected_filters: dict = {}
    score_details: dict[int, dict] = {}
    search_info: dict = {}
    if query:
        scored, detected_filters, search_info = search_service_requests_by_text(db, query, limit=20)
        requests = [sr for _, sr, _ in scored]
        similarity_scores = {sr.id: score for score, sr, _ in scored}
        score_details = {sr.id: detail for _, sr, detail in scored}
    else:
        requests = list_service_requests(db)

    return templates.TemplateResponse(
        "list.html",
        {
            **_base_context(request, user, "list"),
            "registered": request.query_params.get("registered") == "1",
            "requests": requests,
            "search_query": query,
            "similarity_scores": similarity_scores,
            "detected_filters": detected_filters,
            "score_details": score_details,
            "search_info": search_info,
        },
    )


@app.get("/detail", response_class=HTMLResponse)
def detail_index(request: Request, db: Session = Depends(get_db)):
    user = login_required(request, db)
    if isinstance(user, RedirectResponse):
        return user
    requests = list_service_requests(db)
    if not requests:
        return RedirectResponse(url="/list", status_code=303)
    return RedirectResponse(url=f"/detail/{requests[0].id}", status_code=303)


@app.get("/detail/{sr_id}", response_class=HTMLResponse)
def detail_page(sr_id: int, request: Request, db: Session = Depends(get_db)):
    user = login_required(request, db)
    if isinstance(user, RedirectResponse):
        return user
    sr = get_service_request(db, sr_id)
    if not sr:
        return RedirectResponse(url="/list", status_code=303)
    return templates.TemplateResponse(
        "detail.html",
        {
            **_base_context(request, user, "detail"),
            "sr": sr,
            "assignable_users": list_assignable_users(db),
            "assigned": request.query_params.get("assigned") == "1",
        },
    )


@app.post("/detail/{sr_id}/assign", response_class=HTMLResponse)
def detail_assign(
    sr_id: int,
    request: Request,
    assignee_id: str = Form(""),
    db: Session = Depends(get_db),
):
    user = login_required(request, db)
    if isinstance(user, RedirectResponse):
        return user
    sr = get_service_request(db, sr_id)
    if not sr:
        return RedirectResponse(url="/list", status_code=303)

    assign_service_request(db, sr, int(assignee_id) if assignee_id else None, user)
    return RedirectResponse(url=f"/detail/{sr_id}?assigned=1", status_code=303)


@app.get("/my-sr", response_class=HTMLResponse)
def my_sr_page(request: Request, db: Session = Depends(get_db)):
    user = login_required(request, db)
    if isinstance(user, RedirectResponse):
        return user
    if user.role == "requester":
        return RedirectResponse(url="/list", status_code=303)

    schedule = get_my_schedule(db, user.id)
    view = request.query_params.get("view", "list")

    today = date.today()
    try:
        year = int(request.query_params.get("year", today.year))
        month = int(request.query_params.get("month", today.month))
    except ValueError:
        year, month = today.year, today.month
    if month < 1:
        year, month = year - 1, 12
    elif month > 12:
        year, month = year + 1, 1

    month_weeks = calendar.Calendar(firstweekday=6).monthdatescalendar(year, month)
    by_date = build_calendar_day_map(db, schedule["open"]) if view == "calendar" else {}

    prev_year, prev_month = (year, month - 1) if month > 1 else (year - 1, 12)
    next_year, next_month = (year, month + 1) if month < 12 else (year + 1, 1)

    return templates.TemplateResponse(
        "my_sr.html",
        {
            **_base_context(request, user, "my_sr"),
            "view": view,
            "open_requests": schedule["open"],
            "completed_requests": schedule["completed"],
            "month_weeks": month_weeks,
            "by_date": by_date,
            "cal_year": year,
            "cal_month": month,
            "today": today,
            "prev_year": prev_year,
            "prev_month": prev_month,
            "next_year": next_year,
            "next_month": next_month,
        },
    )


@app.get("/process", response_class=HTMLResponse)
def process_index(request: Request, db: Session = Depends(get_db)):
    user = login_required(request, db)
    if isinstance(user, RedirectResponse):
        return user
    if user.role == "requester":
        return RedirectResponse(url="/list", status_code=303)

    schedule = get_my_schedule(db, user.id)
    suggestable = {"데이터보정", "시스템개발"}
    open_suggestable = [sr for sr in schedule["open"] if sr.request_type in suggestable]
    target = (
        open_suggestable[0]
        if open_suggestable
        else (schedule["open"][0] if schedule["open"] else (
            schedule["completed"][0] if schedule["completed"] else None
        ))
    )
    if not target:
        return RedirectResponse(url="/my-sr", status_code=303)
    return RedirectResponse(url=f"/process/{target.id}", status_code=303)


@app.get("/process/{sr_id}", response_class=HTMLResponse)
def process_page(sr_id: int, request: Request, db: Session = Depends(get_db)):
    user = login_required(request, db)
    if isinstance(user, RedirectResponse):
        return user
    sr = get_service_request(db, sr_id)
    if not sr or sr.assignee_id != user.id:
        return RedirectResponse(url="/my-sr", status_code=303)

    show_suggestions = request.query_params.get("suggest") == "1" and sr.request_type in (
        "데이터보정",
        "시스템개발",
    )
    similar_requests = find_similar_resolved_requests(db, sr) if show_suggestions else []
    estimated_effort = (
        estimate_processing_effort(similar_requests)
        if show_suggestions and sr.request_type == "시스템개발"
        else None
    )

    return templates.TemplateResponse(
        "process.html",
        {
            **_base_context(request, user, "process"),
            "sr": sr,
            "form": {},
            "errors": {},
            "completed": request.query_params.get("completed") == "1",
            "show_suggestions": show_suggestions,
            "similar_requests": similar_requests,
            "estimated_effort": estimated_effort,
        },
    )


@app.post("/process/{sr_id}", response_class=HTMLResponse)
def process_submit(
    sr_id: int,
    request: Request,
    resolution_content: str = Form(""),
    resolved_date: str = Form(""),
    processing_effort: str = Form(""),
    db: Session = Depends(get_db),
):
    user = login_required(request, db)
    if isinstance(user, RedirectResponse):
        return user
    sr = get_service_request(db, sr_id)
    if not sr or sr.assignee_id != user.id:
        return RedirectResponse(url="/my-sr", status_code=303)

    form = {
        "resolution_content": resolution_content,
        "resolved_date": resolved_date,
        "processing_effort": processing_effort,
    }
    errors = validate_process_form(form)
    if errors:
        return templates.TemplateResponse(
            "process.html",
            {
                **_base_context(request, user, "process"),
                "sr": sr,
                "form": form,
                "errors": errors,
                "completed": False,
            },
            status_code=400,
        )

    effort_value = float(processing_effort) if processing_effort.strip() else None
    complete_service_request(db, sr, resolution_content, resolved_date, user, processing_effort=effort_value)
    return RedirectResponse(url=f"/process/{sr_id}?completed=1", status_code=303)


@app.get("/stats", response_class=HTMLResponse)
def stats_page(request: Request, db: Session = Depends(get_db)):
    user = login_required(request, db)
    if isinstance(user, RedirectResponse):
        return user
    if user.role == "requester":
        return RedirectResponse(url="/list", status_code=303)
    stats = get_assignee_stats(db)
    return templates.TemplateResponse(
        "stats.html",
        {
            **_base_context(request, user, "stats"),
            "rows": stats["rows"],
            "overall": stats["overall"],
        },
    )
