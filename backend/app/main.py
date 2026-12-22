import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import select

from app.config import get_settings
from app.db import Base, SessionLocal, add_missing_columns, engine
from app.models import BotPhrase, BotSettings, BotShift, PipelineStage, User
from app.routers import (
    auth_routes,
    bot_learning_routes,
    bot_routes,
    bot_training_routes,
    conversation_routes,
    fx_routes,
    internal_routes,
    landing_routes,
    number_routes,
    pipeline_routes,
    public_landing_routes,
    system_routes,
    tracking_routes,
    user_routes,
    webhook_routes,
    ws_routes,
)
from app.security import hash_password
from app.services.bot_phrases import SEED
from app.services.bot_rules import normalize
from app.services.bot_shifts import DEFAULT_SHIFTS
from app.services.bot_learning_worker import LearningWorker
from app.services.bot_worker import BotWorker
from app.services.landing_files import upload_dir

DEFAULT_STAGES = [
    ("Nuevo", False, False),
    ("Contactado", False, False),
    ("Calificado", False, False),
    ("Propuesta", False, False),
    ("Ganado", True, False),
    ("Perdido", False, True),
]


def seed() -> None:
    settings = get_settings()
    with SessionLocal() as db:
        if db.scalar(select(PipelineStage.id).limit(1)) is None:
            for position, (name, won, lost) in enumerate(DEFAULT_STAGES):
                db.add(PipelineStage(name=name, position=position, is_won=won, is_lost=lost))
        if db.get(BotSettings, 1) is None:
            db.add(BotSettings(id=1, enabled=False, send_done=True))
        if db.scalar(select(BotShift.id).limit(1)) is None:
            for name, start, end in DEFAULT_SHIFTS:
                db.add(BotShift(name=name, start=start, end=end, alias=""))
        if db.scalar(select(BotPhrase.id).limit(1)) is None:
            for intent, phrases in SEED.items():
                db.add_all(BotPhrase(intent=intent, phrase=p, normalized=normalize(p), active=True) for p in phrases)
        if db.scalar(select(User.id).limit(1)) is None:
            db.add(
                User(
                    email=settings.admin_email,
                    name="Admin",
                    hashed_password=hash_password(settings.admin_password),
                    role="admin",
                )
            )
        db.commit()


@asynccontextmanager
async def lifespan(_: FastAPI):
    Base.metadata.create_all(engine)  # pasar a Alembic antes de producción
    add_missing_columns(engine)
    seed()
    workers = (
        [asyncio.create_task(w.serve()) for w in (BotWorker(), LearningWorker())] if get_settings().bot_worker_enabled else []
    )
    yield
    for worker in workers:
        worker.cancel()
    await asyncio.gather(*workers, return_exceptions=True)


app = FastAPI(title="Universia Control", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        o.strip()
        for o in f"{get_settings().cors_origins},{get_settings().landing_origins}".split(",")
        if o.strip()
    ],
    allow_methods=["*"],
    allow_headers=["*"],
    allow_credentials=True,
)
for module in (auth_routes, bot_learning_routes, bot_routes, bot_training_routes, fx_routes, internal_routes, landing_routes, public_landing_routes, number_routes, conversation_routes, pipeline_routes, system_routes, tracking_routes, user_routes, webhook_routes, ws_routes):
    app.include_router(module.router)
app.mount("/uploads", StaticFiles(directory=str(upload_dir())), name="uploads")


@app.get("/health", tags=["ops"])
def health() -> dict:
    return {"status": "ok"}
