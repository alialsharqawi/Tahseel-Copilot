from __future__ import annotations

from fastapi import APIRouter

from api.v1.auth import router as auth_router
from api.v1.audit_logs import router as audit_logs_router
from api.v1.collection import router as collection_router
from api.v1.configuration import router as configuration_router
from api.v1.customers import router as customers_router
from api.v1.customer_financials import (
    invoices_router as disputed_invoices_router,
    router as customer_financials_router,
)
from api.v1.dashboard import router as dashboard_router
from api.v1.documents import router as documents_router
from api.v1.drafts import router as drafts_router
from api.v1.customer_memory import router as customer_memory_router
from api.v1.agent_tools import router as agent_tools_router
from api.v1.forecast import router as forecast_router
from api.v1.risk import router as risk_router
from api.v1.users import router as users_router
from api.v1.imports import router as imports_router
from api.v1.recommendations import (
    customer_router as customer_recommendations_router,
    router as recommendations_router,
)
from api.v1.receivables import router as receivables_router
from api.v1.tasks import router as tasks_router

router = APIRouter(prefix="/api/v1")
router.include_router(auth_router)
router.include_router(collection_router)
router.include_router(users_router)
router.include_router(customers_router)
router.include_router(customer_financials_router)
router.include_router(disputed_invoices_router)
router.include_router(dashboard_router)
router.include_router(configuration_router)
router.include_router(documents_router)
router.include_router(drafts_router)
router.include_router(customer_memory_router)
router.include_router(agent_tools_router)
router.include_router(forecast_router)
router.include_router(risk_router)
router.include_router(imports_router)
router.include_router(recommendations_router)
router.include_router(customer_recommendations_router)
router.include_router(receivables_router)
router.include_router(tasks_router)
router.include_router(audit_logs_router)
