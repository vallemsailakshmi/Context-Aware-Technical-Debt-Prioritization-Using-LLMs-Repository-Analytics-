from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from app.api import analyze, jobs

app = FastAPI(
    title="TD Prioritization Framework",
    description="A Context-Aware Framework for Technical Debt Prioritization",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")

app.include_router(analyze.router, prefix="/api", tags=["Analysis"])
app.include_router(jobs.router, prefix="/api", tags=["Jobs"])

@app.get("/")
async def serve_frontend(request: Request):
    """Serve the main frontend dashboard."""
    return templates.TemplateResponse(request=request, name="index.html")

@app.get("/api/health")
async def health_check():
    """Return service health status."""
    return {"status": "ok"}

