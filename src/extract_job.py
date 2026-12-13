"""Chunked OCR extraction job engine — locking, progress state machine,
chunked hub calls, archive writes, and search indexing.

Framework-free business logic (no FastAPI import) so any UI surface —
the webapp's async session flow, the single-shot `/api/extract` route,
or a future CLI path — can drive the same archive-integrated
extraction without going through `Request`/`app.state` plumbing. See
`src/__init__.py` for the `src/` <-> `app/` split convention.
"""

from __future__ import annotations

# Standard library imports
import hashlib
import logging
import time
from typing import Any, Dict

# Local imports
from src.app_config import AppConfig
from src.archive import Session, SessionArchive
from src.extract_state import (
    ACTIVE_PHASES,
    ExtractPhase,
    derive_extract_phase,
    require_legal_transition,
)
from src.ocr_client import OcrClient, OcrError, OcrResult, chunk_count
from src.ocr_prompts import apply_language_hint
from src.webapp_config import WebappConfig

logger = logging.getLogger(__name__)

_PROGRESS_KEY = "extract_progress"

# Why a retry is refused once the take's photos moved on from the read.
STALE_RETRY_DETAIL = "photos changed since the read; use Redo"


def progress_meta(session: Session) -> Dict[str, Any]:
    raw = session.meta.extra.get(_PROGRESS_KEY)
    return dict(raw) if isinstance(raw, dict) else {}


def extract_phase(session: Session) -> ExtractPhase:
    """The take's extraction phase; every reader asks here."""
    return derive_extract_phase(
        progress_meta(session).get("phase"), session.meta.extract_succeeded
    )


def extract_status_payload(
    session: Session, include_extracted: bool = True
) -> Dict[str, Any]:
    progress = progress_meta(session)
    phase = extract_phase(session)

    payload = {
        "session_id": session.session_id,
        "phase": phase.value,
        # The phase as two flags for clients that only need the exceptions
        # (History); derived here so they never re-spell the phase names.
        "in_flight": phase in ACTIVE_PHASES,
        "failed": phase is ExtractPhase.FAILED,
        "chunks_total": int(progress.get("chunks_total") or 0),
        "chunks_done": int(progress.get("chunks_done") or 0),
        "model": progress.get("model") or session.meta.model,
        "prompt_id": progress.get("prompt_id") or session.meta.prompt_id,
        "duration_s": session.meta.extract_duration_s,
        "extract_succeeded": session.meta.extract_succeeded,
        "extracted_chars": session.meta.extracted_chars,
        "error": session.meta.error,
        # Text is on disk. With phase "failed" this is a redo that failed over
        # the last good read, which stays on disk.
        "has_text": session.meta.extracted_chars > 0,
        "reused": bool(progress.get("reused", False)),
        "missing_photos": list(progress.get("missing_photos") or []),
        # Why the last "retry missing" read nothing new; the text is unchanged.
        "retry_error": progress.get("retry_error"),
    }
    if phase is ExtractPhase.SUCCEEDED and include_extracted:
        payload["extracted"] = session.read_extracted() or ""
    return payload


def set_extract_progress(session: Session, **fields: Any) -> None:
    """Merge ``fields`` into the take's progress. A ``phase`` among them must
    be a legal move from the take's current phase, else nothing is written."""
    if "phase" in fields:
        new = ExtractPhase(fields["phase"])
        require_legal_transition(extract_phase(session), new)
        fields["phase"] = new.value
    progress = progress_meta(session)
    progress.update(fields)
    session.meta.extra[_PROGRESS_KEY] = progress
    session.write_meta()


def photos_signature(session: Session) -> str:
    """Fingerprint of the take's photo list (files, sizes, order)."""
    # A change detector, not a security hash. The value is stored with each take,
    # so another algorithm would mark every stored text stale.
    # security-exempt: non-cryptographic fingerprint of the photo list; nothing is authenticated or protected by it
    digest = hashlib.sha1(usedforsecurity=False)
    for p in session.meta.photos:
        digest.update(f"{p.path}:{p.bytes_on_disk}:{p.width}x{p.height};".encode())
    return digest.hexdigest()


def extract_is_current(session: Session) -> bool:
    """Whether the stored text still reflects the take's photos.

    A photo added, removed or reordered after the read makes it stale. A take
    read before the fingerprint was recorded counts as current.
    """
    recorded = progress_meta(session).get("photos_sig")
    return recorded is None or recorded == photos_signature(session)


def settle_interrupted(session: Session, reason: str) -> None:
    """Settle a take whose job died before reaching a terminal phase, so it
    can't read as queued/running forever and block ``/extract``, ``/redo`` and
    ``/retry-missing``. A take with text on disk keeps it (a redo or retry
    died, the last good read is intact); one without is marked failed."""
    if session.meta.extract_succeeded:
        set_extract_progress(session, phase=ExtractPhase.SUCCEEDED, retry_error=reason)
        return
    model = progress_meta(session).get("model") or session.meta.model or ""
    session.mark_extract_failed(model, reason, prompt_id=session.meta.prompt_id)
    set_extract_progress(session, phase=ExtractPhase.FAILED, error=reason)


def settle_interrupted_extracts(archive: SessionArchive) -> int:
    """Boot-time sweep: no job survives a restart, so any take still in a
    non-terminal phase was interrupted. Returns how many were settled."""
    settled = 0
    for session in archive.iter_sessions():
        if extract_phase(session) in ACTIVE_PHASES:
            settle_interrupted(session, "interrupted by a webapp restart")
            logger.info(f"ℹ️  Settled interrupted extract for {session.session_id}")
            settled += 1
    return settled


def _index_session_best_effort(
    cfg: WebappConfig, archive: SessionArchive, session: Session
) -> None:
    if not cfg.search_enabled:
        return
    try:
        archive.index_session(session)
    except Exception as exc:  # noqa: BLE001 — search is non-critical
        logger.warning(f"⚠️  Could not index session {session.session_id}: {exc}")


def _record_extract_failure(
    session: Session, model: str, prompt_id: str, total_chunks: int, exc: OcrError
) -> None:
    """Mark the take failed, keeping the chunk count the run had reached."""
    session.mark_extract_failed(model, str(exc), prompt_id=prompt_id)
    set_extract_progress(
        session,
        phase=ExtractPhase.FAILED,
        chunks_total=total_chunks,
        chunks_done=int(progress_meta(session).get("chunks_done") or 0),
        model=model,
        prompt_id=prompt_id,
        error=str(exc),
        reused=False,
    )


def execute_extract_job(
    app: Any,
    session_id: str,
    model: str,
    prompt_system: str,
    prompt_id: str,
    chunk_size: int,
) -> None:
    archive: SessionArchive = app.state.archive
    cfg: WebappConfig = app.state.webapp_config
    app_cfg: AppConfig = app.state.app_config
    ocr_client: OcrClient = app.state.ocr_client
    lock = app.state.extract_lock

    with lock:
        session = archive.get(session_id)
        if session is None:
            logger.warning(f"⚠️  Extract job lost unknown session {session_id}")
            return

        total_chunks = chunk_count(len(session.meta.photos), chunk_size)
        set_extract_progress(
            session,
            phase=ExtractPhase.RUNNING,
            chunks_total=total_chunks,
            chunks_done=0,
            model=model,
            prompt_id=prompt_id,
            error=None,
            reused=False,
            missing_photos=[],
            retry_error=None,
        )
        photo_paths = session.photo_paths()
        # Fingerprint what this run reads, not what the take holds when it ends.
        read_sig = photos_signature(session)
        t0 = time.monotonic()

        def _on_chunk(done: int, total: int) -> None:
            current = archive.get(session_id)
            if current is None:
                return
            set_extract_progress(
                current,
                phase=ExtractPhase.RUNNING,
                chunks_total=total,
                chunks_done=done,
                model=model,
                prompt_id=prompt_id,
            )

        try:
            result = ocr_client.extract(
                image_paths=photo_paths,
                model=model,
                system=apply_language_hint(prompt_system, app_cfg.default_language_hint),
                chunk_size=chunk_size,
                progress_callback=_on_chunk,
                policy=cfg.extract_policy(),
            )
        except OcrError as exc:
            _record_extract_failure(
                archive.get(session_id) or session, model, prompt_id, total_chunks, exc
            )
            return

        duration = time.monotonic() - t0
        _record_extract_success(
            cfg,
            archive,
            archive.get(session_id) or session,
            result,
            model=model,
            prompt_id=prompt_id,
            total_chunks=total_chunks,
            duration=duration,
            photos_sig=read_sig,
        )


def _record_extract_success(
    cfg: WebappConfig,
    archive: SessionArchive,
    current: Session,
    result: OcrResult,
    *,
    model: str,
    prompt_id: str,
    total_chunks: int,
    duration: float,
    photos_sig: str,
) -> None:
    """Merge, write and index a finished extraction, marking the take succeeded.

    ``photos_sig`` is the fingerprint of the photos the run read, so a photo
    changed meanwhile leaves the text stale instead of folding it in."""
    set_extract_progress(
        current,
        phase=ExtractPhase.MERGING,
        chunks_total=total_chunks,
        chunks_done=total_chunks,
        model=model,
        prompt_id=prompt_id,
        error=None,
        reused=False,
    )
    current.write_extracted(
        result.extracted_text,
        model=result.model,
        request_payload=result.request_payload,
        response_payload=result.response_payload,
        prompt_id=prompt_id,
        duration_s=duration,
    )
    set_extract_progress(
        current,
        phase=ExtractPhase.SUCCEEDED,
        chunks_total=total_chunks,
        chunks_done=total_chunks,
        model=result.model,
        prompt_id=prompt_id,
        error=None,
        reused=False,
        missing_photos=result.missing_photos,
        photos_sig=photos_sig,
    )
    _index_session_best_effort(cfg, archive, current)


def _record_retry_success(
    cfg: WebappConfig,
    archive: SessionArchive,
    session: Session,
    result: OcrResult,
    *,
    total_units: int,
    started: float,
    recovered: int,
    missing_before: int,
) -> None:
    """Write a recollated retry and mark the take succeeded.

    One ``Session`` object runs the whole merge: ``_settle`` reloads the take
    from disk, which would drop the chars, duration and model that
    ``write_extracted`` sets in memory."""
    current = archive.get(session.session_id) or session
    set_extract_progress(current, phase=ExtractPhase.MERGING, chunks_done=total_units)
    current.write_extracted(
        result.extracted_text,
        model=result.model,
        request_payload=result.request_payload,
        response_payload=result.response_payload,
        prompt_id=current.meta.prompt_id,
        duration_s=(current.meta.extract_duration_s or 0.0)
        + (time.monotonic() - started),
    )
    set_extract_progress(
        current,
        phase=ExtractPhase.SUCCEEDED,
        chunks_done=total_units,
        model=result.model,
        error=None,
        retry_error=None,
        missing_photos=result.missing_photos,
    )
    logger.info(
        f"✅ Retry recovered {recovered} of {missing_before} missing photo(s) "
        f"for {current.session_id}"
    )
    _index_session_best_effort(cfg, archive, current)


def execute_retry_missing_job(app: Any, session_id: str) -> None:
    """Re-read only the photos a finished take left unread, then re-collate.

    Runs under the same lock as a full extract. The take stays a success
    whatever happens: when nothing new could be read the text on disk is left
    untouched and ``retry_error`` says why.
    """
    archive: SessionArchive = app.state.archive
    cfg: WebappConfig = app.state.webapp_config
    ocr_client: OcrClient = app.state.ocr_client

    with app.state.extract_lock:
        session = archive.get(session_id)
        if session is None:
            logger.warning(f"⚠️  Retry job lost unknown session {session_id}")
            return
        before = list(progress_meta(session).get("missing_photos") or [])

        def _settle(**fields: Any) -> None:
            current = archive.get(session_id) or session
            set_extract_progress(current, **fields)

        # The route checked before queueing; photos can change while it waits
        # for the lock, and the archived names map onto the current files.
        if not extract_is_current(session):
            logger.info(f"ℹ️  Retry refused for {session_id}: photos changed since the read")
            _settle(phase=ExtractPhase.SUCCEEDED, retry_error=STALE_RETRY_DETAIL)
            return

        payloads = session.read_ocr_payloads()
        if payloads is None:
            _settle(
                phase=ExtractPhase.SUCCEEDED, retry_error="this take's OCR archive is "
                "missing; use Redo",
            )
            return
        request_payload, response_payload = payloads
        total_units = sum(
            1
            for entry in response_payload.get("chunks") or []
            if isinstance(entry, dict) and "error" in entry
        )
        _settle(
            phase=ExtractPhase.RUNNING, chunks_total=total_units, chunks_done=0,
            error=None, retry_error=None,
        )

        def _on_unit(done: int, total: int) -> None:
            _settle(phase=ExtractPhase.RUNNING, chunks_total=total, chunks_done=done)

        t0 = time.monotonic()
        try:
            result = ocr_client.retry_missing(
                image_paths=session.photo_paths(),
                request_payload=request_payload,
                response_payload=response_payload,
                system=str(request_payload.get("system") or ""),
                progress_callback=_on_unit,
                policy=cfg.extract_policy(),
            )
        except OcrError as exc:
            logger.info(f"ℹ️  Retry of missing photos read nothing new: {exc}")
            _settle(phase=ExtractPhase.SUCCEEDED, retry_error=str(exc))
            return

        _record_retry_success(
            cfg, archive, session, result, total_units=total_units,
            started=t0, recovered=len(before) - len(result.missing_photos),
            missing_before=len(before),
        )
