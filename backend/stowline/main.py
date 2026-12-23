import logging
from decimal import InvalidOperation
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import DataError, IntegrityError, OperationalError

from stowline import __version__
from stowline.config import get_settings
from contextlib import asynccontextmanager

from stowline import events
from stowline.routes import (
    admin, auth, catalog, config, docs, integrations, invoicing, partners, places, purchasing, reports, returns_counts,
    sales, stock,
)

log = logging.getLogger("stowline")
BUSY = {"40P01", "40001", "55P03"}  # deadlock, serialization failure, lock not available
FIELD_NAMES = {"qty": "Quantity", "product_id": "Product", "unit_cost": "Cost", "lines": "Lines",
               "warehouse_id": "Warehouse", "location_id": "Location", "from_location_id": "From location",
               "to_location_id": "To location", "new_qty": "Counted quantity", "min_qty": "Minimum",
               "max_qty": "Maximum", "expiry_date": "Expiry date"}


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(_app):
        events.start_dispatcher()
        yield

    app = FastAPI(title="Stowline", version=__version__, docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan,
                  description="Logistics and inventory API. Use an API key (Settings > Integrations) as "
                              "'Authorization: Bearer sl_...', or sign in at /api/auth/login and send the csrf value "
                              "as the X-CSRF-Token header on changes.")
    for r in (auth.router, admin.router, config.router, catalog.router, places.router, stock.router, reports.router,
              partners.router, purchasing.router, sales.router, invoicing.router, returns_counts.router, docs.router,
              integrations.router):
        app.include_router(r)

    @app.exception_handler(RequestValidationError)
    async def friendly_validation(request: Request, exc: RequestValidationError):
        first = exc.errors()[0] if exc.errors() else {}
        loc = [str(x) for x in first.get("loc", []) if x != "body"]
        field = FIELD_NAMES.get(loc[-1], loc[-1].replace("_", " ").capitalize()) if loc else "A value"
        line = next((int(x) for x in loc if x.isdigit()), None)
        where = f"Line {line + 1}: " if line is not None and "lines" in loc else ""
        msg = first.get("msg", "is not valid").replace("Input should be", "should be").replace("Value error, ", "")
        return JSONResponse({"detail": f"{where}{field} {msg[0].lower() + msg[1:] if msg else ''}.".replace("..", "."),
                             "errors": [{"loc": [str(x) for x in e.get("loc", [])], "msg": e.get("msg", "")} for e in exc.errors()]},
                            status_code=422)

    # The database refused the change. The transaction is rolled back, so nothing is half saved.
    @app.exception_handler(OperationalError)
    async def database_busy(request: Request, exc: OperationalError):
        if getattr(exc.orig, "sqlstate", None) in BUSY:
            return JSONResponse({"detail": "Somebody else changed the same thing at the same moment. Nothing was saved; "
                                           "please try again."}, status_code=409)
        log.error("database problem on %s: %s", request.url.path, exc)
        return JSONResponse({"detail": "Stowline can't reach its database. Try again in a minute."}, status_code=503)

    @app.exception_handler(IntegrityError)
    async def database_conflict(request: Request, exc: IntegrityError):
        log.warning("refused on %s: %s", request.url.path, exc.orig)
        return JSONResponse({"detail": "That clashes with something already saved, or uses something that no longer exists. "
                                       "Reload the page and check."}, status_code=409)

    @app.exception_handler(DataError)
    @app.exception_handler(InvalidOperation)
    async def bad_value(request: Request, exc: Exception):
        return JSONResponse({"detail": "A number is too big, or a text holds characters that can't be saved."}, status_code=422)

    @app.get("/health")
    def health():
        return {"ok": True, "version": __version__}

    @app.middleware("http")
    async def security_headers(request, call_next):
        resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        if request.url.path.startswith("/api/"):
            resp.headers.setdefault("Cache-Control", "no-store")
        elif request.url.path.endswith((".js", ".css", ".html", "/")):
            resp.headers.setdefault("Cache-Control", "no-cache")
        return resp

    static = get_settings().static_dir
    if static and Path(static).exists():
        root = Path(static).resolve()
        app.mount("/static", StaticFiles(directory=root), name="static")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                return JSONResponse({"detail": "Not found"}, status_code=404)
            f = (root / path).resolve()
            if path and f.is_file() and root in f.parents:
                return FileResponse(f)
            return FileResponse(root / "index.html")

    return app


app = create_app()
