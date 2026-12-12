"""Thin adapter over the RAG library (retrieval only).

The library is imported in-process and never called over HTTP. Its
``SearchResult`` objects are mapped to :class:`RetrievedChunk` here. The
retrieval and indexing entry points are ``async`` in the library (they embed
text) and are therefore awaited directly rather than pushed to a thread
(``CLASS_DIAGRAM.md`` §8; ``docs/architecture/RAG_EDIT_PLAN.md``).

The import is lazy and the package is optional at runtime: building the facade
must not require the library, and a health probe (``top_k=0``) never touches
it. A missing or misconfigured library surfaces as :class:`ConfigError` on the
first real recall, and indexing failures surface as :class:`MemoryIndexError`
so the chat turn keeps its persisted history (EC-11).
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from importlib import metadata
from types import SimpleNamespace
from typing import Any

from pydantic import BaseModel, SecretStr, ValidationError

from assistant.config.settings import Settings
from assistant.errors import ConfigError, InvalidRequest, MemoryIndexError
from assistant.memory.protocol import Retriever
from assistant.models import RetrievedChunk

_LIBRARY_HINT = (
    "The RAG library 'documentation-helper>=0.2.0' is not importable. Run "
    "`poetry install`, or add the library's 'src' directory to PYTHONPATH "
    "(docs/architecture/RAG_EDIT_PLAN.md)."
)

# Defaults of the library's own config, kept explicit so the assistant does not
# depend on the library's import-time global configuration.
_DEFAULT_EMBEDDING_URLS = {
    "ollama": "http://localhost:11434",
    "deepseek": "https://api.deepseek.com",
}


class RagBackendSettings(BaseModel):
    """Validated subset of ``rag.provider_config`` understood by the library.

    ``embedding_model`` is required: generation and embedding models are
    independent, and a chat model cannot produce embeddings (``MEMORY.md``).
    """

    db_provider: str = "sqlite"
    db_path: str = "data/rag_store.db"
    uploads_dir: str = "data/rag_uploads"
    embedding_provider: str = "ollama"
    embedding_model: str
    embedding_url: str | None = None
    embedding_dim: int = 1024
    embedding_api_key: SecretStr | None = None


class RagRetriever(Retriever):
    """Adapter between the assistant and the RAG library."""

    def __init__(self, settings: Settings, *, retriever: Any | None = None) -> None:
        self._settings = settings
        # ``retriever`` is an injection seam for tests; production builds the
        # library stack once, on first use.
        self._retriever = retriever
        self._owns_library = retriever is None

    # =========================================================================
    # Lazy library wiring
    # =========================================================================
    def _library(self) -> Any:
        """Returns the library retriever, building it on first use."""
        if self._retriever is None:
            self._retriever = self._build_library()
        return self._retriever

    def _build_library(self) -> Any:
        """Builds the library's embedding provider, store and façade."""
        modules = _import_library()
        config = _backend_settings(self._settings)

        storage = modules.storage.StorageManager(
            db_provider=config.db_provider,
            db_path=config.db_path,
            uploads_dir=config.uploads_dir,
            embedding_dim=config.embedding_dim,
        )
        try:
            backend = modules.factory.get_llm_provider(
                provider_name=config.embedding_provider,
                url=config.embedding_url
                or _DEFAULT_EMBEDDING_URLS.get(config.embedding_provider, ""),
                model=config.embedding_model,
                api_key=config.embedding_api_key,
            )
        except ValueError as exc:
            raise ConfigError(str(exc)) from exc

        if not hasattr(backend, "post_embedding"):
            raise ConfigError(
                f"Embedding provider {config.embedding_provider!r} does not "
                "support embeddings (missing `post_embedding`)."
            )

        embedding = modules.embedding.LocalEmbeddingProvider(
            model_name=config.embedding_model,
            backend=backend,
        )
        return modules.retrieval.RagRetriever(
            embedding_provider=embedding,
            vector_store=storage,
        )

    # =========================================================================
    # Retriever contract
    # =========================================================================
    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        filters: Mapping[str, Any] | None = None,
    ) -> list[RetrievedChunk]:
        """Returns ranked chunks; the library never generates an answer."""
        if top_k <= 0:
            # Health probes use ``top_k=0``: answer locally instead of calling
            # the embedding server, which may be down (EC-02/EC-03).
            return []

        library = self._library()
        try:
            results = await library.retrieve(
                query,
                top_k=top_k,
                filters=dict(filters) if filters else None,
            )
        except ValueError as exc:
            # e.g. an unknown or malformed metadata filter.
            raise InvalidRequest(f"Invalid retrieval filter: {exc}") from exc

        return [self._to_retrieved_chunk(result) for result in results]

    async def index_text(
        self,
        doc_id: str,
        text: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> None:
        """Embeds and stores one memory document (replacing older content)."""
        library = self._library()
        try:
            await library.index_text(
                doc_id,
                text,
                dict(metadata) if metadata else None,
            )
        except Exception as exc:  # embedding/storage failure is data (EC-11)
            raise MemoryIndexError(
                f"Could not index memory {doc_id!r}: {type(exc).__name__}: {exc}"
            ) from exc

    async def delete(self, doc_ids: Sequence[str]) -> None:
        """Deletes whole memory documents (e.g. one explicit fact)."""
        ids = [str(doc_id) for doc_id in doc_ids]
        if not ids:
            return
        library = self._library()
        try:
            await library.delete(ids)
        except Exception as exc:
            raise MemoryIndexError(
                f"Could not delete memories: {type(exc).__name__}: {exc}"
            ) from exc

    async def delete_where(self, filters: Mapping[str, Any]) -> None:
        """Deletes every memory document matching ``filters`` (chat purge)."""
        library = self._library()
        try:
            await library.delete_where(dict(filters))
        except ValueError as exc:
            raise InvalidRequest(f"Invalid memory filter: {exc}") from exc
        except Exception as exc:
            raise MemoryIndexError(
                f"Could not purge memories: {type(exc).__name__}: {exc}"
            ) from exc

    async def aclose(self) -> None:
        """Closes the library store this adapter owns, if it was opened."""
        if self._retriever is None or not self._owns_library:
            return
        close = getattr(self._retriever, "close", None)
        if callable(close):
            close()
        self._retriever = None

    # =========================================================================
    # Mapping
    # =========================================================================
    @staticmethod
    def _to_retrieved_chunk(result: Any) -> RetrievedChunk:
        """Maps one library ``SearchResult`` to the assistant's DTO."""
        chunk = result.chunk
        metadata = dict(chunk.tags)
        if chunk.doc_id is not None:
            metadata.setdefault("doc_id", chunk.doc_id)
        return RetrievedChunk(
            id=chunk.doc_id or str(chunk.chunk_id),
            text=chunk.text,
            score=float(result.score),
            metadata=metadata,
        )


def _import_library() -> SimpleNamespace:
    """Imports the optional RAG package, with an actionable error if missing."""
    try:
        return SimpleNamespace(
            retrieval=importlib.import_module("documentation_helper.retrieval"),
            storage=importlib.import_module(
                "documentation_helper.storage.storage_manager"
            ),
            embedding=importlib.import_module(
                "documentation_helper.embedding_provider"
            ),
            factory=importlib.import_module("documentation_helper.llm.llm_factory"),
        )
    except ImportError as exc:
        raise ConfigError(_missing_library_message(exc)) from exc


def _missing_library_message(exc: ImportError) -> str:
    """Explains a failed library import, naming the installed version.

    An installed but too old package (no ``documentation_helper.retrieval``) is
    the common case right after the dependency pin moves forward, so it must not
    be reported as a missing installation.
    """
    try:
        installed = metadata.version("documentation-helper")
    except metadata.PackageNotFoundError:
        return _LIBRARY_HINT

    missing = exc.name or "documentation_helper"
    if missing.startswith("documentation_helper"):
        return (
            f"documentation-helper {installed} is installed but does not provide "
            f"{missing!r}; the memory adapter needs >= 0.2.0. Run `poetry lock` "
            "and `poetry install` to pick up the current `dev` commit."
        )
    return (
        f"documentation-helper {installed} is installed but {missing!r} is "
        f"missing: {exc}"
    )


def _backend_settings(settings: Settings) -> RagBackendSettings:
    """Validates ``rag.provider_config`` into the adapter's typed settings."""
    try:
        return RagBackendSettings.model_validate(settings.rag.provider_config)
    except ValidationError as exc:
        raise ConfigError(f"Invalid rag.provider_config: {exc}") from exc
