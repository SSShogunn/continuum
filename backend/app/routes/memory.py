from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app import core_client
from app.deps import get_current_user

router = APIRouter(prefix="/api/memory", tags=["memory"])

ALL_PROJECTS = "__all__"


class ImportRequest(BaseModel):
    memories: list[dict]


class ForgetFactRequest(BaseModel):
    fact_id: int


class DeleteNoteRequest(BaseModel):
    note_id: int


class DeleteInstructionRequest(BaseModel):
    slug: str


async def read(path: str, what: str, user: dict, **params):
    return await core_client.get(
        path, f"Failed to fetch {what} from core", params={**params, "clerk_id": user["sub"]}
    )


async def write(path: str, failure: str, user: dict, body: dict, timeout: float = 15.0):
    return await core_client.post(
        path, failure, json={**body, "clerk_id": user["sub"]}, timeout=timeout, passthrough_status=True
    )


@router.get("")
async def get_memory(project: str = ALL_PROJECTS, user: dict = Depends(get_current_user)):
    return await read("/internal/entities", "memory", user, project=project)


@router.get("/entity")
async def get_entity(id: int, user: dict = Depends(get_current_user)):
    return await core_client.get(
        "/internal/entity",
        "Failed to fetch the entity from core",
        params={"clerk_id": user["sub"], "id": id},
        passthrough_status=True,
    )


@router.get("/projects")
async def get_projects(user: dict = Depends(get_current_user)):
    return await read("/internal/projects", "projects", user)


@router.get("/stats")
async def get_memory_stats(user: dict = Depends(get_current_user)):
    return await read("/internal/memory/stats", "memory stats", user)


@router.get("/graph")
async def get_graph(project: str = ALL_PROJECTS, user: dict = Depends(get_current_user)):
    return await read("/internal/graph", "graph", user, project=project)


@router.get("/lint")
async def get_lint(user: dict = Depends(get_current_user)):
    return await read("/internal/lint", "upkeep report", user)


@router.post("/import")
async def import_memory(body: ImportRequest, project: str = "", user: dict = Depends(get_current_user)):
    return await write(
        "/internal/memory/import",
        "Failed to import memory",
        user,
        {"project": project, "memories": body.memories},
        timeout=60.0,
    )


@router.post("/prompt")
async def generate_prompt(body: dict, user: dict = Depends(get_current_user)):
    return await write("/internal/prompt", "Failed to generate prompt", user, body)


@router.post("/fact/forget")
async def forget_fact(body: ForgetFactRequest, user: dict = Depends(get_current_user)):
    return await write("/internal/fact/forget", "Failed to forget the fact", user, body.model_dump())


@router.post("/note/delete")
async def delete_note(body: DeleteNoteRequest, user: dict = Depends(get_current_user)):
    return await write("/internal/note/delete", "Failed to delete the note", user, body.model_dump())


@router.post("/instruction/delete")
async def delete_instruction(body: DeleteInstructionRequest, user: dict = Depends(get_current_user)):
    return await write("/internal/instruction/delete", "Failed to delete the instruction", user, body.model_dump())


@router.post("/delete-project")
async def delete_project(body: dict, user: dict = Depends(get_current_user)):
    return await write("/internal/project/delete", "Failed to delete project", user, body)
