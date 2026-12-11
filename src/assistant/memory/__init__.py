"""Retrieval-only memory: contract, service and RAG adapter."""

from assistant.memory.protocol import Retriever
from assistant.memory.service import MemoryService

__all__ = ["MemoryService", "Retriever"]
