from fastapi import APIRouter

from app.api.routes import admin, auth, biomarkers, evolution, health, medication, records, users

api_router = APIRouter()
# /health queda fuera de /v1: lo usan el health check de Render y el Worker.
api_router.include_router(health.router)

v1_router = APIRouter(prefix="/v1")
v1_router.include_router(auth.router)
v1_router.include_router(users.router)
v1_router.include_router(admin.router)
v1_router.include_router(records.router)
v1_router.include_router(biomarkers.router)
v1_router.include_router(evolution.router)
v1_router.include_router(medication.router)
api_router.include_router(v1_router)
