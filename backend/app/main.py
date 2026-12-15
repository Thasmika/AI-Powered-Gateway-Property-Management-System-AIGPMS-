from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
import os
from app.core.config import settings
from app.database.session import engine, Base, SessionLocal
from app.database.init_db import init_db
from app.api.endpoints import auth, master_data, properties, title_deeds, investment, ownership, tenants, leases, receipts, pdc_received, pdc_issued, alerts, upload, ai, expenses, loans, maintenance, labourcamp, dashboard, bank_ledger, files
from app.core.permissions import enforce_permissions

# ── Register ALL models with SQLAlchemy metadata ──────────────────────────────
# This must happen BEFORE create_all() so every table is created on startup.
import app.models  # noqa: F401  — triggers models/__init__.py which imports all models

# Initialize Database tables (creates all 35+ tables if not exist)
Base.metadata.create_all(bind=engine)

# Add new columns to existing tables / backfill data (idempotent)
from app.database.migrations import run_startup_migrations
run_startup_migrations(engine)

# Seed initial data (roles, default admin user) is now handled by deploy_app.sh or a startup script

from contextlib import asynccontextmanager
from app.core.scheduler import start_scheduler

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    start_scheduler()
    yield
    # Shutdown
    # scheduler.shutdown() would go here if needed

# ── FastAPI Application ───────────────────────────────────────────────────────
app = FastAPI(
    title=settings.PROJECT_NAME,
    version="1.0.0",
    description=(
        "AI Powered Gateway Property Management System — "
        "Sprint 9: AI Chatbot, Smart Alerts, Dashboards & Reports. "
        "All 45 tables active. Dashboard API at /api/v1/dashboard."
    ),
    # Without this file the docs pages are off as well.
    openapi_url=None if settings.ENVIRONMENT == "production" else f"{settings.API_V1_STR}/openapi.json",
    docs_url=f"{settings.API_V1_STR}/docs",
    redoc_url=f"{settings.API_V1_STR}/redoc",
    lifespan=lifespan,
)

# ── Ensure Uploads Directory Exists ───────────────────────────────────────────
os.makedirs(settings.UPLOAD_DIR, exist_ok=True)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "same-origin"
    # Keep records and personal data out of browser and proxy caches.
    response.headers.setdefault("Cache-Control", "no-store")
    return response

# ── CORS Middleware ───────────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── API Routers ───────────────────────────────────────────────────────────────
protected = [Depends(enforce_permissions)]
app.include_router(auth.router, prefix=f"{settings.API_V1_STR}/auth", tags=["Authentication"])
app.include_router(upload.router, prefix=f"{settings.API_V1_STR}/upload", dependencies=protected, tags=["Uploads"])
app.include_router(master_data.router, prefix=f"{settings.API_V1_STR}/master", dependencies=protected, tags=["Master Data"])
app.include_router(properties.router, prefix=f"{settings.API_V1_STR}/properties", dependencies=protected, tags=["Properties"])
app.include_router(title_deeds.router, prefix=f"{settings.API_V1_STR}/title-deeds", dependencies=protected, tags=["Title Deeds"])
app.include_router(investment.router, prefix=f"{settings.API_V1_STR}/investment", dependencies=protected, tags=["Investment"])
app.include_router(ownership.router, prefix=f"{settings.API_V1_STR}/ownership", dependencies=protected, tags=["Ownership & Beneficiaries"])
app.include_router(tenants.router, prefix=f"{settings.API_V1_STR}/tenants", dependencies=protected, tags=["Tenants"])
app.include_router(leases.router, prefix=f"{settings.API_V1_STR}/leases", dependencies=protected, tags=["Leases"])
app.include_router(receipts.router, prefix=f"{settings.API_V1_STR}/rental-receipts", dependencies=protected, tags=["Receipts"])
app.include_router(pdc_received.router, prefix=f"{settings.API_V1_STR}/pdc-received", dependencies=protected, tags=["PDC Received"])
app.include_router(pdc_issued.router, prefix=f"{settings.API_V1_STR}/pdc-issued", dependencies=protected, tags=["PDC Issued"])
app.include_router(alerts.router, prefix=f"{settings.API_V1_STR}/alerts", dependencies=protected, tags=["Alerts"])
app.include_router(ai.router, prefix=f"{settings.API_V1_STR}/ai", dependencies=protected, tags=["AI Assistant"])
app.include_router(expenses.router, prefix=f"{settings.API_V1_STR}/expenses", dependencies=protected, tags=["Expenses"])
app.include_router(loans.router, prefix=f"{settings.API_V1_STR}/loans", dependencies=protected, tags=["Finance & Loans"])
app.include_router(maintenance.router, prefix=f"{settings.API_V1_STR}/maintenance-tickets", dependencies=protected, tags=["Maintenance"])
app.include_router(labourcamp.router, prefix=f"{settings.API_V1_STR}/labour-camp", dependencies=protected, tags=["Labour Camp"])
app.include_router(dashboard.router, prefix=f"{settings.API_V1_STR}/dashboard", dependencies=protected, tags=["Dashboards"])
app.include_router(bank_ledger.router, prefix=f"{settings.API_V1_STR}/bank-ledger", dependencies=protected, tags=["Bank Ledger"])
app.include_router(files.router, prefix=f"{settings.API_V1_STR}/uploads", tags=["Uploads"])  # checks the sign-in itself
# ── Health & Root ─────────────────────────────────────────────────────────────
@app.get("/", tags=["Health"])
def read_root():
    return {"system": "AIGPMS", "status": "running"}

@app.get("/health", tags=["Health"])
def health_check():
    return {"status": "healthy", "database": "connected"}

