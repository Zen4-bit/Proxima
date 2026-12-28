"""Proxima SDK"""
from proxima._common import ProximaAPIError, ProximaAuthError, ProximaResponse
from proxima.client import Proxima
from proxima.async_client import AsyncProxima
__version__ = "1.1.0"
__all__ = ["Proxima", "AsyncProxima", "ProximaResponse", "ProximaAPIError", "ProximaAuthError"]
