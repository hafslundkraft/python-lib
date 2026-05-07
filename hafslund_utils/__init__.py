"""Public package interface for hafslund_utils."""

from .azure import (
    GRAPH_API_BASE_URL,
    GRAPH_API_RESOURCE_URL,
    MGMT_API_BASE_URL,
    MGMT_API_RESOURCE_URL,
    AzureClient,
    az,
    get_all_mgmt_groups,
    get_all_subscriptions,
    get_parent_scopes,
)
from .logger import initialize_logger

__all__ = [
    "AzureClient",
    "GRAPH_API_BASE_URL",
    "GRAPH_API_RESOURCE_URL",
    "MGMT_API_BASE_URL",
    "MGMT_API_RESOURCE_URL",
    "az",
    "get_all_mgmt_groups",
    "get_all_subscriptions",
    "get_parent_scopes",
    "initialize_logger",
]

__version__ = "1.3.2"
