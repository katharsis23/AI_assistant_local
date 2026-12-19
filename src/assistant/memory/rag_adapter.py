"""In-process adapter over the RAG library's retrieval-only facade.

The assistant never embeds text or talks to a vector service itself: this
class imports ``documentation_helper`` lazily, builds its ``RagRetriever`` from
``rag.provider_config`` and maps the library's ``SearchResult`` objects to
:class:`~assistant.models.RetrievedChunk`. Importing on first use keeps the
optional dependency optional, so every non-memory feature still runs on a host
without it (``docs/architecture/RAG_EDIT_PLAN.md`` edit 7).
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from importlib import metadata
from typing import Any

from pydantic import BaseModel, ConfigDict

from assistant.config.settings import Settings
from assistant.errors import ConfigError, InvalidRequest, MemoryIndexError
from assistant.logging import get_logger
from assistant.memory.protocol import Retriever
from assistant.models import RetrievedChunk

logger = get_logger("retriever")

#: Distribution name the adapter imports and checks at runtime.
DISTRIBUTION = "documentation-helper"
#: First release that ships the retrieval-only facade used here.
MINIMUM_VERSION = "0.2.0"


class RagBackendSettings(BaseModel):
    """Validated ``rag.provider_config`` for the in-process RAG library.

    Kept separate from :class:`~assistant.config.settings.RagSettings` so the
    assistant stays provider-agnostic: only this adapter knows the library's
    knobs, and a typo fails loudly at the first memory operation instead of
    being silently ignored.
    """

    model_config = ConfigDict(extra="forbid")

    embedding_model: str
    embedding_provider: str = "ollama"
    embedding_dim: int = 1024
    db_provider: str = "sqlite"
    db_path: str = "data/rag_store.db"
    uploads_dir: str = "data/rag_uploads"
    embedding_url: str = "http://localhost:11434"
    embed_batch_size: int | None = None


class RagRetriever(Retriever):
    """Adapter between the assistant and ``documentation_helper``."""

    def __init__(self, settings: Settings, *, retriever: Any | None = None) -> None:
        self._settings = settings
        self._library = retriever
        # An injected library belongs to the caller (tests, composition roots);
        # only a library this adapter built may be closed here.
        self._owns_library = retriever is None

    # =========================================================================
    # Retriever protocol
    # =========================================================================
    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        filters: Mapping[str, Any] | None = None,
    ) -> list[RetrievedChunk]:
        # A health probe (``top_k <= 0``) must work even when the library or the
        # embedding server is unavailable, so answer it before building anything.
        if top_k <= 0:
            return []

        library = self._ensure_library()
        try:
            results = await library.retrieve(
                query,
                top_k=top_k,
                filters=dict(filters) if filters is not None else None,
            )
        except ValueError as exc:
            # The library rejects unknown filter keys; that is a caller error.
            raise InvalidRequest(f"Invalid retrieval filter: {exc}") from exc
        return [self._to_chunk(result) for result in results]

    async def index_text(
        self,
        doc_id: str,
        text: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        library = self._ensure_library()
        try:
            await library.index_text(
                doc_id,
                text,
                dict(metadata) if metadata is not None else None,
            )
        except Exception as exc:
            raise MemoryIndexError(f"Failed to index memory {doc_id!r}: {exc}") from exc

    async def delete(self, doc_ids: Sequence[str]) -> None:
        library = self._ensure_library()
        try:
            await library.delete(list(doc_ids))
        except Exception as exc:
            raise MemoryIndexError(f"Failed to delete memory: {exc}") from exc

    async def delete_where(self, filters: Mapping[str, Any]) -> None:
        library = self._ensure_library()
        try:
            await library.delete_where(dict(filters))
        except ValueError as exc:
            raise InvalidRequest(f"Invalid memory filter: {exc}") from exc
        except Exception as exc:
            raise MemoryIndexError(f"Failed to delete memory: {exc}") from exc

    async def aclose(self) -> None:
        """Release the library, but only when this adapter built it."""
        library, self._library = self._library, None
        if not self._owns_library or library is None:
            return
        close = getattr(library, "close", None)
        if callable(close):
            close()

    # =========================================================================
    # Library construction
    # =========================================================================
    def _ensure_library(self) -> Any:
        if self._library is None:
            self._library = self._build()
        return self._library

    def _build(self) -> Any:
        retrieval, storage, embedding, ollama = self._import_library()
        backend = self._backend_settings()

        if backend.embedding_provider != "ollama":
            raise ConfigError(
                f"Unsupported rag embedding provider {backend.embedding_provider!r}; "
                "only 'ollama' is supported."
            )

        store = storage.StorageManager(
            db_provider=backend.db_provider,
            db_path=backend.db_path,
            uploads_dir=backend.uploads_dir,
            embedding_dim=backend.embedding_dim,
        )
        embeddings = embedding.LocalEmbeddingProvider(
            model_name=backend.embedding_model,
            backend=ollama.OllamaProvider(
                url=backend.embedding_url,
                model=backend.embedding_model,
                embed_batch_size=backend.embed_batch_size,
            ),
        )
        self._owns_library = True
        logger.info(
            "rag retriever ready model=%s dim=%d store=%s",
            backend.embedding_model,
            backend.embedding_dim,
            backend.db_path,
        )
        return retrieval.RagRetriever(
            embedding_provider=embeddings,
            vector_store=store,
        )

    def _backend_settings(self) -> RagBackendSettings:
        try:
            return RagBackendSettings.model_validate(
                dict(self._settings.rag.provider_config)
            )
        except ValueError as exc:
            raise ConfigError(
                f"Invalid rag.provider_config: {exc}. Set at least "
                "'embedding_model' (for example 'bge-m3')."
            ) from exc

    @staticmethod
    def _import_library() -> tuple[Any, Any, Any, Any]:
        """Import the library lazily and explain a missing or old install."""
        try:
            retrieval = importlib.import_module("documentation_helper.retrieval")
            storage = importlib.import_module(
                "documentation_helper.storage.storage_manager"
            )
            embedding = importlib.import_module(
                "documentation_helper.embedding_provider"
            )
            ollama = importlib.import_module("documentation_helper.llm.ollama_provider")
        except ImportError as exc:
            installed = _installed_version()
            if installed is None:
                raise ConfigError(
                    f"{DISTRIBUTION} is not installed; install "
                    f"{DISTRIBUTION}>={MINIMUM_VERSION} to enable memory."
                ) from exc
            raise ConfigError(
                f"{DISTRIBUTION} {installed} is installed but does not expose "
                f"the retrieval API; upgrade to >={MINIMUM_VERSION}."
            ) from exc
        return retrieval, storage, embedding, ollama

    @staticmethod
    def _to_chunk(result: Any) -> RetrievedChunk:
        """Map a library ``SearchResult`` onto the assistant's chunk model."""
        chunk = result.chunk
        doc_id = getattr(chunk, "doc_id", None)
        chunk_metadata = dict(getattr(chunk, "tags", None) or {})
        if doc_id:
            chunk_metadata["doc_id"] = doc_id
            identity = doc_id
        else:
            chunk_id = getattr(chunk, "chunk_id", None)
            identity = "" if chunk_id is None else str(chunk_id)
        return RetrievedChunk(
            id=identity,
            text=chunk.text,
            score=result.score,
            metadata=chunk_metadata,
        )


def _installed_version() -> str | None:
    """Return the installed distribution version, or ``None`` when absent."""
    try:
        return metadata.version(DISTRIBUTION)
    except metadata.PackageNotFoundError:
        return None
