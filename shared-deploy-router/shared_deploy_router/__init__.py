"""Stable-identity reverse proxy for blue/green redeploys."""

from shared_deploy_router.admin import RegisterBackend, build_admin_app
from shared_deploy_router.app import run, serve
from shared_deploy_router.demotion import Demotion, DemotionCause, DemotionHook
from shared_deploy_router.proxy import build_proxy_app
from shared_deploy_router.registry import Backend, ServiceConfig, ServiceState, build_services
from shared_deploy_router.settings import RouterSettings

__all__ = [
    "Backend",
    "Demotion",
    "DemotionCause",
    "DemotionHook",
    "RegisterBackend",
    "RouterSettings",
    "ServiceConfig",
    "ServiceState",
    "build_admin_app",
    "build_proxy_app",
    "build_services",
    "run",
    "serve",
]
