"""DIP-69: upload, activate, look up and roll back GRU model artifacts."""
from __future__ import annotations

import asyncio
import shutil

from fastapi import APIRouter, File, Form, HTTPException, UploadFile

from src.vision.anticipation_artifact import MODEL_ID, ArtifactError

from . import model_registry as registry

CHUNK = 1024 * 1024
ERRORS = {
    404: {"description": "Model is not installed (model_not_found)"},
    409: {"description": "model_exists or no_previous_model"},
    413: {"description": "manifest.json > 256 KiB or weights.pt > 64 MiB (artifact_too_large)"},
    422: {"description": "Incompatible artifact: incompatible_feature_contract, incompatible_class_order, "
                         "incompatible_horizons, invalid_manifest, untrained_artifact, weights_hash_mismatch, "
                         "artifact_changed, invalid_model_id"},
    503: {"description": "registry.json cannot be read (registry_unavailable)"},
}


def artifact_http_error(exc: ArtifactError) -> HTTPException:
    return HTTPException(registry.ERROR_STATUS.get(exc.code, 422), {"code": exc.code, "message": str(exc)})


async def _save(upload: UploadFile, path, limit: int) -> None:
    size = 0
    with open(path, "wb") as sink:
        while chunk := await upload.read(CHUNK):
            size += len(chunk)
            if size > limit:
                raise ArtifactError("artifact_too_large",
                                    "manifest.json must be <= 256 KiB and weights.pt <= 64 MiB.")
            sink.write(chunk)


def model_router(settings) -> APIRouter:
    router = APIRouter(prefix="/api/anticipation/models", tags=["anticipation"])
    root = settings.anticipation_models_root

    async def run(fn, *args):
        try:
            return await asyncio.to_thread(fn, *args)
        except ArtifactError as exc:
            raise artifact_http_error(exc) from None

    @router.post("", status_code=201, responses={k: ERRORS[k] for k in (409, 413, 422, 503)})
    async def upload_model(model_id: str = Form(..., min_length=1, max_length=64),
                           manifest: UploadFile = File(..., description="manifest.json"),
                           weights: UploadFile = File(..., description="weights.pt")) -> dict:
        """Install a new artifact after the full compatibility check. It is NOT activated."""
        if MODEL_ID.fullmatch(model_id) is None:
            raise HTTPException(422, {"code": "invalid_model_id", "message": "Model ID must be a plain directory name."})
        if await asyncio.to_thread(lambda: (root / model_id).exists()):
            raise HTTPException(409, {"code": "model_exists",
                                      "message": "A model with this ID is already installed; choose a new ID."})
        staging = await asyncio.to_thread(registry.staging_dir, root)
        try:
            (staging / model_id).mkdir()
            await _save(manifest, staging / model_id / "manifest.json", registry.MAX_MANIFEST_BYTES)
            await _save(weights, staging / model_id / "weights.pt", registry.MAX_WEIGHTS_BYTES)
        except ArtifactError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise artifact_http_error(exc) from None
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        info = await run(registry.install, root, model_id, staging)
        return {**info, "active": False, "state": "installed"}

    @router.get("/active", responses={503: ERRORS[503]})
    async def active_model() -> dict:
        """The active model, or {"active": null, "state": "model_unavailable"}."""
        return await run(registry.active_info, root)

    @router.get("/history", responses={503: ERRORS[503]})
    async def activation_history() -> dict:
        return {"history": await run(registry.history, root)}

    @router.post("/rollback", responses={k: ERRORS[k] for k in (404, 409, 422, 503)})
    async def rollback_model() -> dict:
        """Re-activate the previous distinct model from history after validating it again."""
        entry = await run(registry.rollback, root)
        return {**entry, "active": entry["model_id"]}

    @router.post("/{model_id}/activate", responses={k: ERRORS[k] for k in (404, 422, 503)})
    async def activate_model(model_id: str) -> dict:
        """Validate again and activate. On any error the active model is unchanged."""
        entry = await run(registry.activate, root, model_id)
        return {**entry, "active": entry["model_id"]}

    return router
