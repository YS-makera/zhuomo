"""AI semantic annotation, alternative part recommendation, NL config, and 6-provider client."""

from zhuomo.ai.alternatives import recommend_alternatives_with_ai
from zhuomo.ai.nl_config import generate_nl_override
from zhuomo.ai.providers import PROVIDER_REGISTRY, OpenAICompatClient, ProviderSpec, list_providers_status
from zhuomo.ai.semantic import (
    annotate_circuit_with_ai,
    build_circuit_summary,
    build_static_semantic_context,
)

__all__ = [
    "PROVIDER_REGISTRY",
    "OpenAICompatClient",
    "ProviderSpec",
    "annotate_circuit_with_ai",
    "build_circuit_summary",
    "build_static_semantic_context",
    "generate_nl_override",
    "list_providers_status",
    "recommend_alternatives_with_ai",
]
