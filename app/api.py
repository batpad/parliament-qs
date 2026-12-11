from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path
from typing import Annotated
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
import psycopg, psycopg_pool
from mcp.server.transport_security import TransportSecuritySettings
from app import queries as q
from app.mcp_server import mcp

# Public and unauthenticated, so there is nothing for a DNS-rebinding attack to reach.
mcp_app = mcp.streamable_http_app(stateless_http=True, json_response=True, transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

@asynccontextmanager
async def lifespan(_):
    await q.pool.open()
    async with mcp.session_manager.run(): yield
    await q.pool.close()

app = FastAPI(title="Indian Parliament Questions", version="0.1.0", lifespan=lifespan, description=f"{q.NOTE}\n\n{q.CREDIT}\n\nMCP endpoint: `/mcp`")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST", "DELETE"], allow_headers=["*"], expose_headers=["Mcp-Session-Id"])
S = Annotated[str | None, Query(max_length=100)]

@app.exception_handler(psycopg.errors.QueryCanceled)
async def slow(*_): return JSONResponse({"detail": "Query took too long; try narrower filters."}, 503)
@app.exception_handler(psycopg_pool.PoolTimeout)
async def busy(*_): return JSONResponse({"detail": "Server busy; try again shortly."}, 503)

@app.get("/", include_in_schema=False)
async def home(): return FileResponse(Path(__file__).parent / "index.html", headers={"Cache-Control": "no-cache"})

@app.get("/search")
async def search(q_: Annotated[str | None, Query(alias="q", max_length=2000)] = None, house: q.House | None = None, ministry: S = None, date_from: date | None = None, date_to: date | None = None,
                 type: q.QType | None = None, member: S = None, party: S = None, scheme: S = None, limit: Annotated[int, Query(ge=1, le=50)] = 10, mode: q.Mode = "hybrid"):
    return await q.search(q_, house, ministry, date_from, date_to, type, member, party, scheme, limit, mode)

@app.get("/questions/{id}")
async def question(id: str, page: Annotated[int, Query(ge=1, le=1000)] = 1):
    r = await q.question(id, page)
    if r is None: raise HTTPException(404, "No such question")
    return r

@app.get("/stats")
async def stats(group_by: q.GroupBy = "year", keywords: Annotated[str | None, Query(max_length=500)] = None, house: q.House | None = None, ministry: S = None, date_from: date | None = None, date_to: date | None = None,
                type: q.QType | None = None, member: S = None, party: S = None, scheme: S = None, limit: Annotated[int, Query(ge=1, le=200)] = 50):
    return await q.count(group_by, keywords, house, ministry, date_from, date_to, type, member, party, scheme, limit)

@app.get("/filters")
async def filters(): return await q.filters()

@app.get("/health")
async def health(): await q.fetch("SELECT 1"); return {"ok": True}

app.mount("/", mcp_app)
