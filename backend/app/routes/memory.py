from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app import core_client
from app.deps import get_current_user

router = APIRouter(prefix="/api/memory", tags=["memory"])

ALL_PROJECTS = "__all__"


class ImportRequest(BaseModel):
    memories: list[dict]


class UpdateRequest(BaseModel):
    names: list[str]
    recall: str | None = None
    category: str | None = None
    project: str | None = None


class SaveRequest(BaseModel):
    name: str
    category: str = "fact"
    description: str = ""
    content: str
    recall: str | None = None
    project: str = ""


@router.get("")
async def get_memory(project: str = ALL_PROJECTS, user: dict = Depends(get_current_user)):
    return await core_client.get(
        "/internal/memory",
        "Failed to fetch memory from core",
        params={"clerk_id": user["sub"], "project": project},
    )


@router.get("/projects")
async def get_projects(user: dict = Depends(get_current_user)):
    return await core_client.get(
        "/internal/projects",
        "Failed to fetch projects from core",
        params={"clerk_id": user["sub"]},
    )


@router.get("/stats")
async def get_memory_stats(user: dict = Depends(get_current_user)):
    return await core_client.get(
        "/internal/memory/stats",
        "Failed to fetch memory stats from core",
        params={"clerk_id": user["sub"]},
    )


@router.get("/graph/stats")
async def get_graph_stats(project: str = ALL_PROJECTS, user: dict = Depends(get_current_user)):
    return await core_client.get(
        "/internal/graph/stats",
        "Failed to fetch graph stats from core",
        params={"clerk_id": user["sub"], "project": project},
    )


@router.get("/graph")
async def get_graph(project: str = ALL_PROJECTS, user: dict = Depends(get_current_user)):
    return await core_client.get(
        "/internal/graph",
        "Failed to fetch graph from core",
        params={"clerk_id": user["sub"], "project": project},
    )


@router.post("")
async def save_memory(body: SaveRequest, user: dict = Depends(get_current_user)):
    return await core_client.post(
        "/internal/memory/save",
        "Failed to save memory",
        json={**body.model_dump(), "clerk_id": user["sub"]},
        timeout=30.0,
        passthrough_status=True,
    )


@router.get("/review")
async def get_review_candidates(project: str = ALL_PROJECTS, user: dict = Depends(get_current_user)):
    return await core_client.get(
        "/internal/memory/review",
        "Failed to fetch review candidates from core",
        params={"clerk_id": user["sub"], "project": project},
        timeout=15.0,
    )


@router.post("/update")
async def update_memory(body: UpdateRequest, user: dict = Depends(get_current_user)):
    return await core_client.post(
        "/internal/memory/update",
        "Failed to update memory",
        json={**body.model_dump(exclude_none=True), "clerk_id": user["sub"]},
        timeout=30.0,
        passthrough_status=True,
    )


@router.post("/import")
async def import_memory(body: ImportRequest, project: str = "", user: dict = Depends(get_current_user)):
    return await core_client.post(
        "/internal/memory/import",
        "Failed to import memory",
        json={"clerk_id": user["sub"], "project": project, "memories": body.memories},
        timeout=60.0,
    )


@router.post("/prompt")
async def generate_prompt(body: dict, user: dict = Depends(get_current_user)):
    return await core_client.post(
        "/internal/prompt",
        "Failed to generate prompt",
        json={**body, "clerk_id": user["sub"]},
        timeout=15.0,
    )


@router.post("/delete-project")
async def delete_project(body: dict, user: dict = Depends(get_current_user)):
    return await core_client.post(
        "/internal/project/delete",
        "Failed to delete project",
        json={**body, "clerk_id": user["sub"]},
        timeout=15.0,
        passthrough_status=True,
    )


@router.delete("/{name}")
async def delete_memory(name: str, user: dict = Depends(get_current_user)):
    return await core_client.post(
        "/internal/memory/delete",
        "Failed to delete memory",
        json={"clerk_id": user["sub"], "name": name},
    )
