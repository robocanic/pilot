"""Compatibility names for the parallel-execution, ordered-commit coordinator."""

from backend.app.agent.tools.parallel import ParallelToolBatch, ParallelToolCoordinator

OrderedToolBatch = ParallelToolBatch
OrderedToolCoordinator = ParallelToolCoordinator

__all__ = ["OrderedToolBatch", "OrderedToolCoordinator"]
