"""Minimal local FastAPI interface for isolated document build tasks."""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from document.parser import FORMATS
from document.pipeline import process_document
from identification.pipeline import identify_document
from services.llm_client import LLMClient, OpenAICompatibleClient
from workflow.pipeline import BuildConfig, finish_build, revalidate_build, save_json

ID = re.compile(r"^[0-9a-f]{32}$")


def create_app(root: str | Path = "api_runs", *, client: LLMClient | None = None,
               max_upload_bytes: int = 16 * 1024 * 1024) -> FastAPI:
    directory = Path(root).resolve()
    app = FastAPI(title="工业领域本体构建")
    executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ontology-api")

    def folder(task_id):
        if not ID.fullmatch(task_id):
            raise HTTPException(status_code=404, detail="任务不存在")
        path = directory / task_id
        if not (path / "task.json").is_file():
            raise HTTPException(status_code=404, detail="任务不存在")
        return path

    def task(task_id):
        return json.loads((folder(task_id) / "task.json").read_text(encoding="utf-8"))

    def result(task_id):
        path = folder(task_id)
        state = task(task_id)
        if state["status"] != "completed":
            raise HTTPException(status_code=409, detail="本体产物尚未生成")
        return path / state["build_relative_path"]

    def run(task_id, input_path, scope):
        path = directory / task_id

        def progress(status, stage, **values):
            save_json(path / "task.json", {"task_id": task_id, "status": status, "stage": stage, **values})

        try:
            progress("running", "document")
            provider = client if client is not None else OpenAICompatibleClient.from_env()
            processed = process_document(input_path, scope, client=provider, output_root=path / "outputs")
            progress("running", "identification")
            identified = identify_document(processed, provider)
            progress("running", "organization_construction_validation")
            built = finish_build(processed, identified, provider,
                                 config=BuildConfig(robot_executable=os.getenv("ONTOLOGY_ROBOT")))
        except Exception as error:
            progress("failed", "failed", error=type(error).__name__)
        else:
            progress("completed", "output", build_relative_path=str(built.directory.relative_to(path)),
                     ontology_id=task_id, validation_status=built.validation.status)

    @app.post("/ontology/build", status_code=202)
    async def start(request: Request, filename: str, scope: str | None = None):
        if (filename != Path(filename).name or "\\" in filename or any(ord(ch) < 32 for ch in filename)
                or len(filename.encode()) > 240 or Path(filename).suffix.lower() not in FORMATS):
            raise HTTPException(status_code=400, detail="文件名或文件类型无效")
        declared = request.headers.get("content-length", "")
        if declared.isdecimal() and int(declared) > max_upload_bytes:
            raise HTTPException(status_code=413, detail="文档超过大小上限")
        task_id = uuid4().hex
        path = directory / task_id
        path.mkdir(parents=True, exist_ok=False)
        uploaded = path / filename
        total = 0
        try:
            with uploaded.open("wb") as stream:
                async for content in request.stream():
                    total += len(content)
                    if total > max_upload_bytes:
                        raise HTTPException(status_code=413, detail="文档超过大小上限")
                    stream.write(content)
            if total == 0:
                raise HTTPException(status_code=400, detail="文件为空")
        except Exception:
            uploaded.unlink(missing_ok=True)
            path.rmdir()
            raise
        save_json(path / "task.json", {"task_id": task_id, "status": "queued", "stage": "upload"})
        executor.submit(run, task_id, uploaded, scope)
        return {"task_id": task_id, "status": "queued"}

    @app.get("/ontology/tasks/{task_id}")
    async def task_status(task_id: str):
        state = task(task_id)
        return {key: value for key, value in state.items() if key != "build_relative_path"}

    @app.get("/ontology/tasks/{task_id}/report")
    async def task_report(task_id: str):
        return json.loads((result(task_id) / "build_report.json").read_text(encoding="utf-8"))

    @app.get("/ontology/tasks/{task_id}/files")
    async def task_files(task_id: str):
        build = result(task_id)
        return {"files": sorted(str(path.relative_to(build)) for path in build.rglob("*") if path.is_file())}

    @app.get("/ontology/tasks/{task_id}/files/{name:path}")
    async def download(task_id: str, name: str):
        build = result(task_id).resolve()
        path = (build / name).resolve()
        if not path.is_relative_to(build) or not path.is_file():
            raise HTTPException(status_code=404, detail="输出文件不存在")
        return Response(path.read_bytes(), media_type="application/octet-stream",
                        headers={"Content-Disposition": f'attachment; filename="{path.name}"'})

    @app.get("/ontology/{ontology_id}/concepts")
    async def concepts(ontology_id: str):
        return json.loads((result(ontology_id) / "ontology" / "concepts.json").read_text(encoding="utf-8"))

    @app.get("/ontology/{ontology_id}/hyperedge-types")
    async def hyperedge_types(ontology_id: str):
        return json.loads((result(ontology_id) / "ontology" / "hyperedge_types.json").read_text(encoding="utf-8"))

    @app.post("/ontology/{ontology_id}/validate")
    async def revalidate(ontology_id: str):
        validation = revalidate_build(result(ontology_id), robot_executable=os.getenv("ONTOLOGY_ROBOT"))
        return validation.model_dump(mode="json")

    return app


app = create_app(os.getenv("ONTOLOGY_API_OUTPUT_ROOT", "api_runs"))
