import logging
import sqlite3
from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from src import clips, metadata as contract, repository
from src.database import Settings, settings
from src.middleware import BodyLimitMiddleware


def create_app(cfg: Settings | None = None):
    cfg = cfg or settings()

    @asynccontextmanager
    async def lifespan(app):
        await run_in_threadpool(repository.startup, cfg)
        yield

    app = FastAPI(lifespan=lifespan)
    app.add_middleware(BodyLimitMiddleware)

    @app.put("/events/{event_id}", status_code=201)
    def receive_event(event_id: str, metadata: str = Form(), clip: UploadFile = File()):
        if not clips.EVENT_ID.fullmatch(event_id):
            raise HTTPException(422, "Invalid event ID format")
        try:
            doc = contract.parse(metadata)
            created, size = repository.upload(cfg, event_id, metadata, doc, clip.file)
        except contract.MalformedJSON as exc:
            raise HTTPException(400, str(exc)) from exc
        except (contract.InvalidMetadata, clips.EmptyClip) as exc:
            raise HTTPException(422, str(exc)) from exc
        except clips.ClipTooLarge as exc:
            raise HTTPException(413, str(exc)) from exc
        except repository.Conflict as exc:
            raise HTTPException(409, "ID already used for a different event") from exc
        except (OSError, sqlite3.Error, RuntimeError, ValueError) as exc:
            logging.exception("Cannot persist %s", event_id)
            raise HTTPException(503, "Event storage unavailable") from exc
        if not created:
            return JSONResponse(status_code=200, content={"event_id": event_id})
        return {"event_id": event_id, "metadata": doc, "clip_upload": clip.filename, "clip_bytes": size}

    return app


app = create_app()
