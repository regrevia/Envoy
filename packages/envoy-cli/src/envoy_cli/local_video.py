from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path
from urllib.parse import quote

from envoy_core.schemas.read_v1 import (
    CoverageItem,
    ErrorCode,
    HostDelivery,
    LocalVideoReadRequest,
    ReadRequest,
    ReadResponse,
    ReadResult,
)

from . import reader
from .media import (
    MediaBudgetExceeded,
    MediaCapabilityMissing,
    MediaNoSpeech,
    MediaProcessingError,
    asr_model_cache_dir,
    media_runtime_status,
    probe_media_duration,
    probe_media_streams,
    transcribe_audio_file,
)
from .operations import run_idempotent


class _LocalSizeExceeded(ValueError):
    pass


def validate_local_video_path(path: str | Path, *, max_bytes: int) -> Path:
    source = Path(path).expanduser()
    if source.is_symlink():
        raise ValueError("Local video input must not be a symbolic links")
    resolved = source.resolve(strict=True)
    if not resolved.is_file():
        raise ValueError("Local video input must be a regular file")
    size = resolved.stat().st_size
    if size <= 0:
        raise ValueError("Local video input is empty")
    if size > int(max_bytes):
        raise _LocalSizeExceeded(
            f"Local video input exceeds the input byte budget ({size} bytes, "
            f"budget.max_download_bytes={max_bytes}). Time windows limit analysis only. "
            f"Trim a local clip or set budget.max_download_bytes to at least {size}."
        )
    return resolved


def _file_sha256(path: Path, max_work_seconds: int) -> str:
    import time

    deadline = time.monotonic() + max(int(max_work_seconds), 1)
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(1024 * 1024):
            if time.monotonic() >= deadline:
                raise MediaBudgetExceeded("Hashing the local video exceeded max_work_seconds")
            digest.update(chunk)
    return digest.hexdigest()


def _source_url(path: Path, digest: str) -> str:
    return f"envoy-local-video://sha256/{digest}/{quote(path.name, safe='')}"


def _as_read_request(request: LocalVideoReadRequest, source_url: str) -> ReadRequest:
    return ReadRequest.model_validate({
        "request_id": request.request_id,
        "idempotency_key": request.idempotency_key,
        "session_id": request.session_id,
        "source": {
            "url": source_url,
            "kind": "video",
            "label": Path(request.path).name,
        },
        "goal": request.goal,
        "scope": request.scope.model_dump(mode="json"),
        "budget": request.budget.model_dump(mode="json"),
        "retention": request.retention.model_dump(mode="json"),
        "host_capabilities": request.host_capabilities.model_dump(mode="json"),
    })


def _process_local_video(
    request: ReadRequest,
    path: Path,
    source_url: str,
    digest: str,
) -> ReadResponse:
    runtime = media_runtime_status()
    if not runtime.get("ffmpeg") or not runtime.get("ffprobe"):
        return reader._blocked(
            request,
            ErrorCode.MISSING_CAPABILITY,
            "Local video processing requires FFmpeg and FFprobe",
            action_required=True,
        )
    try:
        streams = probe_media_streams(
            path,
            max_work_seconds=reader._remaining_work_seconds(request),
        )
        if not streams:
            return reader._blocked(
                request,
                ErrorCode.UNSUPPORTED_SOURCE,
                "The selected local file does not contain an audio or video stream",
            )
        if "video" in streams and request.host_capabilities.video_input == "native":
            return reader._native_video_response(
                request, source_url, mimetypes.guess_type(path.name)[0] or "video/mp4",
                HostDelivery(type="uri", uri=source_url),
            )
        duration = probe_media_duration(
            path,
            max_work_seconds=reader._remaining_work_seconds(request),
        )
    except MediaCapabilityMissing as exc:
        return reader._blocked(request, ErrorCode.MISSING_CAPABILITY, str(exc), action_required=True)
    except MediaBudgetExceeded as exc:
        return reader._blocked(request, ErrorCode.BUDGET_EXCEEDED, str(exc))
    except MediaProcessingError:
        return reader._blocked(
            request,
            ErrorCode.UNSUPPORTED_SOURCE,
            "The selected local file is not a readable video",
        )

    response = None
    unresolved = []
    code = ErrorCode.MISSING_CAPABILITY
    resume_details = {}
    if "audio" not in streams:
        response = reader._video_frame_base_response(
            request, source_url, path.name, duration,
            ["This video has no audio track. There is no speech to transcribe."],
            details={"no_audio_track": True},
        )
    elif runtime.get("asr_installed") and runtime.get("asr_model_available"):
        code = ErrorCode.EMPTY_CONTENT
        end = min(request.scope.end_seconds or duration, duration)
        try:
            transcript = transcribe_audio_file(
                path,
                model_name=str(runtime["asr_model"]),
                download_root=asr_model_cache_dir(),
                max_work_seconds=reader._remaining_work_seconds(request),
                start_seconds=request.scope.start_seconds or 0,
                end_seconds=end,
            )
            cues = transcript.get("segments") or []
            cursor = transcript.get("processed_until", transcript.get("next_seconds"))
            burned_check: dict = {}
            if cues:
                cues, burned_check = reader._crosscheck_burned_subtitles(
                    request,
                    {"path": str(path)},
                    source_url,
                    str(path.parent),
                    cues,
                    allow_download=False,
                )
            if cues:
                response = reader._video_subtitle_response(
                    request,
                    source_url,
                    {
                        "status": "ready",
                        "source": "asr",
                        "title": path.name,
                        "duration": duration,
                        "language": transcript.get("language"),
                        "model": transcript.get("model"),
                        "transcription_status": transcript.get("status"),
                        "processed_until_seconds": cursor,
                        "backend": transcript.get("backend"),
                        "resume_available": transcript.get("resume_available"),
                        "asr_duration_ms": transcript.get("elapsed_ms"),
                        "downloaded_bytes": 0,
                        "automatic": False,
                        "available_languages": [],
                        "transcript_segment_count": len(cues),
                        "burned_subtitle_crosscheck": burned_check,
                        "cues": cues,
                    },
                )
            elif transcript.get("status") == "partial":
                code = ErrorCode.BUDGET_EXCEEDED
                unresolved.append("ASR work budget ended before speech was found; retry to resume from the checkpoint")
                next_scope = reader._asr_next_scope(request, cursor, end, transcript.get("resume_available"))
                if next_scope:
                    resume_details = {"processed_until_seconds": cursor, "next_scope": next_scope}
            else:
                unresolved.append("ASR completed without speech segments")
        except MediaNoSpeech as exc:
            unresolved.append(str(exc))
        except (MediaBudgetExceeded, MediaCapabilityMissing, MediaProcessingError) as exc:
            if isinstance(exc, MediaBudgetExceeded):
                code = ErrorCode.BUDGET_EXCEEDED
            elif isinstance(exc, MediaCapabilityMissing):
                code = ErrorCode.MISSING_CAPABILITY
            else:
                code = ErrorCode.SOURCE_UNAVAILABLE
            unresolved.append(f"Local ASR did not complete ({type(exc).__name__})")
    elif not runtime.get("asr_installed"):
        unresolved.append(
            "Local video ASR is unavailable because Whisper is not installed; "
            f"run `envoy asr install --model {runtime.get('asr_model') or 'base'}` once "
            "(about 140 MB) to enable it"
        )
    else:
        unresolved.append(
            "Local video ASR is unavailable because its Whisper model is not prepared; "
            f"run `envoy asr install --model {runtime.get('asr_model') or 'base'}` once "
            "(about 140 MB) to enable it"
        )

    if response is None:
        if not request.scope.include_visual or "video" not in streams:
            return reader._blocked(
                request,
                code,
                "; ".join(unresolved) or "No speech was extracted from the local video",
                action_required=code == ErrorCode.MISSING_CAPABILITY,
                details=resume_details,
            )
        response = reader._video_frame_base_response(
            request,
            source_url,
            path.name,
            duration,
            unresolved or ["Local video did not contain extractable speech"],
        )

    details = dict((response.coverage.modalities.get("video") or CoverageItem()).details)
    details.update({
        **resume_details,
        "input_kind": "local_file",
        "filename": path.name,
        "sha256": digest,
        "duration_seconds": duration,
        # A local file is read in place: nothing was downloaded and nothing has
        # to be reclaimed, which is a different statement from "unknown".
        "downloaded_bytes": 0,
        "media_fetched": False,
        "raw_media_retention": "local_file",
        # The caller already owns this file: nothing was copied, so there is no
        # kept-media path to echo back and no lease to expire.
        "raw_media_path": None,
        # The transcript lives in the material; the source file stays where the
        # user put it, so there is no expiry to report for the media itself.
        "raw_media_expires_at": None,
        "asr_duration_ms": details.get("asr_duration_ms")
        or (response.usage.local or {}).get("asr_duration_ms"),
        "transcript_language": details.get("subtitle_language")
        or (response.usage.local or {}).get("asr_language"),
    })
    video_coverage = response.coverage.modalities.get("video") or CoverageItem()
    modalities = dict(response.coverage.modalities)
    modalities["video"] = video_coverage.model_copy(update={"details": details})
    response = response.model_copy(update={
        "coverage": response.coverage.model_copy(update={"modalities": modalities}),
    })
    if request.scope.include_visual and "video" in streams:
        response = reader._attach_video_frames(
            request,
            source_url,
            response,
            downloaded_media={
                "path": str(path),
                "duration": duration,
                "downloaded_bytes": 0,
            },
        )
    return response


def read_local_video_from_read_request(request: ReadRequest, path: Path) -> ReadResponse:
    """Read a local video named by a normal ``envoy_read`` request.

    ``envoy_read`` documents ``source.url`` as accepting a local path or a
    ``file://`` URL; this adapter keeps that promise without a second entry
    point: the same validated ``ReadRequest`` fields drive the local reader.
    """

    payload = request.model_dump(mode="json")
    payload.pop("source", None)
    payload["path"] = str(path)
    payload = {
        key: value
        for key, value in payload.items()
        if key in LocalVideoReadRequest.model_fields
    }
    return read_local_video(LocalVideoReadRequest.model_validate(payload))


def read_local_video(request: LocalVideoReadRequest) -> ReadResponse:
    try:
        path = validate_local_video_path(
            request.path,
            max_bytes=request.budget.max_download_bytes,
        )
        digest = _file_sha256(path, request.budget.max_work_seconds)
    except (OSError, ValueError, MediaBudgetExceeded) as exc:
        return ReadResponse(
            request_id=request.request_id,
            session_id=request.session_id,
            execution_state="completed",
            result=ReadResult.BLOCKED,
            errors=[{
                "code": (
                    ErrorCode.BUDGET_EXCEEDED
                    if isinstance(exc, (MediaBudgetExceeded, _LocalSizeExceeded))
                    else ErrorCode.INVALID_REQUEST
                ),
                "message": (
                    str(exc)
                    if isinstance(exc, (ValueError, MediaBudgetExceeded))
                    else "Could not access the selected local video file"
                ),
            }],
        )
    source_url = _source_url(path, digest)
    internal = _as_read_request(request, source_url)
    # The ledger compares the fields it is called with, and a caller that reuses
    # one operation id for a file reaches the same record every time. The goal
    # therefore cannot be part of the fingerprint: it is a host-side instruction
    # that changes nothing about a local file's transcript, and hashing it in
    # made a second read of the same file under a different goal collide with
    # its own earlier record instead of replaying the ASR run.
    fingerprint = hashlib.sha256("\0".join((
        digest,
        request.scope.model_dump_json(),
        request.budget.model_dump_json(),
        request.retention.model_dump_json(),
        request.host_capabilities.model_dump_json(),
    )).encode()).hexdigest()

    def execute():
        response = _process_local_video(internal, path, source_url, digest)
        payload = response.model_dump(mode="json")
        reader.persist_operation_response(response.material_id, payload)
        return payload

    if request.idempotency_key:
        try:
            payload = run_idempotent(
                request.idempotency_key,
                fingerprint=fingerprint,
                execute=execute,
                should_cache=reader._read_operation_result_is_cacheable,
                recover=lambda _record: reader.recover_operation_response(
                    internal,
                    source_url,
                    original_request_id=str(
                        (_record.get("recovery_metadata") or {}).get("request_id") or ""
                    ),
                ),
                recovery_metadata={
                    "source_url": source_url,
                    "session_id": request.session_id,
                    "request_id": request.request_id,
                },
                ttl_seconds=request.retention.derived_ttl_seconds,
            )
            response = ReadResponse.model_validate(payload)
            return reader._rebind_cached_response_session(
                response,
                request.session_id,
                request.request_id,
            )
        except ValueError as exc:
            return reader._blocked(internal, ErrorCode.INVALID_REQUEST, str(exc))
    return ReadResponse.model_validate(execute())
