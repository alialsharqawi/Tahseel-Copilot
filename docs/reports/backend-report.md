# تقرير هندسة الباك إند (Backend Architecture Report) — تحصيل

> [!NOTE]
> **ملخص تنفيذي:**
> الباك إند مبني بـ **Python 3.11 + FastAPI + SQLAlchemy 2.0** بهندسة طبقية صارمة تفصل بين **الواجهات (`api/v1`)**، **المحركات المالية الحتمية (`core`)**، **الخدمات والذكاء الاصطناعي (`services`)**، **المصادقة والصلاحيات (`auth`)**، و**طبقة البيانات المعزولة للمؤسسات (`db`)**. كل الأرقام المالية تُحسب بـ `Decimal` بدقة قرشية مع عزل صارم متعدد المؤسسات (`Multi-Tenant Isolation`) وتدقيق غير قابل للتعديل.

---

## 1. البنية المعمارية والتقنيات المعتمدة

| العنصر | القيمة الفعلية في المشروع | المرجع |
|---|---|---|
| **لغة التشغيل والإطار** | Python `3.11` · FastAPI (`>=0.115`) · Uvicorn (`>=0.34`) | [requirements.txt](../../backend/requirements.txt)، [main.py](../../backend/main.py) |
| **طبقة البيانات** | SQLAlchemy `2.0.58+` · Alembic `1.20.1+` · `psycopg[binary]` v3 · `pgvector==0.5.1` | [session.py](../../backend/db/session.py) |
| **الأمن والمصادقة** | `PyJWT` (HMAC-SHA256) · `pwdlib[argon2]` (`argon2-cffi`) | [security.py](../../backend/auth/security.py) |
| **الذكاء الاصطناعي والملفات** | `httpx` (OpenRouter) · `sentence-transformers` (`multilingual-e5-small`) · `openpyxl` | [llm_client.py](../../backend/services/llm_client.py)، [embeddings.py](../../backend/services/embeddings.py) |
| **تثبيت الاعتماديات** | `requirements.lock` + `requirements-dev.lock` مع `--require-hashes` (أمان سلسلة التوريد) | [Dockerfile](../../backend/Dockerfile) |
| **الحجم الفعلي** | **18 راوتر API** (`51` Endpoint تحت `/api/v1` + `/health`) · **26 ملف خدمة** · **53 ملف اختبار** | [router.py](../../backend/api/v1/router.py) |

```mermaid
flowchart LR
    BFF["Next.js BFF / Proxy"] --> MW["PolicyUploadRequestSizeLimitMiddleware"]
    MW --> API["API v1 Routers (18 routers · 51 endpoints)"]
    API --> AUTH["Auth & RBAC (JWT + 3 Roles · 16 Permissions)"]
    API --> SVC["Services Layer (26 modules)"]
    SVC --> CORE["Deterministic Core Engines (Decimal)"]
    SVC --> AI["Agent Harness + RAG + OpenRouter LLMClient"]
    SVC --> TDA["TenantScopedDataAccess (Mandatory tenant_id)"]
    TDA --> DB["PostgreSQL 17 + pgvector (tahseel_app role)"]
```

---

## 2. جرد وحدات الـ API (`backend/api/v1/`) — 51 نقطة نهاية

| الوحدة | الملف | الوظيفة الأساسية |
|---|---|---|
| **المصادقة والمستخدمون** | [auth.py](../../backend/api/v1/auth.py)، [users.py](../../backend/api/v1/users.py) | تسجيل الدخول، الجلسة الحالية (`/auth/me`)، وإدارة فريق المؤسسة (إنشاء/تعديل/تعطيل — للمالك فقط). |
| **لوحة المعلومات والتقارير** | [dashboard.py](../../backend/api/v1/dashboard.py)، [receivables.py](../../backend/api/v1/receivables.py)، [forecast.py](../../backend/api/v1/forecast.py) | الداشبورد التنفيذي، تقرير صحة المستحقات، أعمار الديون، وتوقعات الكاش لـ 7 و 30 يوماً. |
| **العملاء والماليات والمخاطر** | [customers.py](../../backend/api/v1/customers.py)، [customer_financials.py](../../backend/api/v1/customer_financials.py)، [risk.py](../../backend/api/v1/risk.py) | دليل العملاء المثرى بالملخص المالي والمخاطرة الحية، الفواتير، المدفوعات، النزاعات (`/invoices/disputed`)، والمخاطر. |
| **التحصيل والتوصيات والمهام** | [collection.py](../../backend/api/v1/collection.py)، [recommendations.py](../../backend/api/v1/recommendations.py)، [tasks.py](../../backend/api/v1/tasks.py) | قائمة الأولويات اليومية، توليد/اعتماد/تعديل/رفض التوصيات الذكية، وإدارة مهام التحصيل المسندة للمحصّلين. |
| **ذاكرة العميل والوكيل والمسودات** | [customer_memory.py](../../backend/api/v1/customer_memory.py)، [agent_tools.py](../../backend/api/v1/agent_tools.py)، [drafts.py](../../backend/api/v1/drafts.py) | الملاحظات، نتائج المكالمات، وعود السداد (مع الحذف الناعم للمدير)، شات Copilot متعدد الجولات، وتوليد المسودات العربية. |
| **الاستيراد والسياسات والحوكمة** | [imports.py](../../backend/api/v1/imports.py)، [documents.py](../../backend/api/v1/documents.py)، [configuration.py](../../backend/api/v1/configuration.py)، [audit_logs.py](../../backend/api/v1/audit_logs.py) | معاينة وتأكيد استيراد Excel/CSV، رفع السياسات واستخراج/تأكيد القواعد، إعدادات المؤسسة، وسجل التدقيق. |

---

## 3. المحركات الحتمية ومنطق الأعمال (`backend/core/` & `backend/services/`)

- **دقة مالية 100% بدون `float`**: كل الحسابات في [receivables.py](../../backend/core/receivables.py)، [risk.py](../../backend/core/risk.py)، [priority.py](../../backend/core/priority.py)، و[forecast.py](../../backend/core/forecast.py) تستخدم `Decimal` وتستبعد الفواتير المتنازع عليها تلقائياً من المتأخرات القابلة للتحصيل والتوقعات.
- **مصفوفة الصلاحيات (`RBAC`)**: 3 أدوار (`OWNER`, `FINANCE_MANAGER`, `COLLECTOR`) مع **16 صلاحية دقيقة** في [permissions.py](../../backend/auth/permissions.py)؛ المحصّل يرى فقط العملاء المسندين إليه (`get_accessible_customer`) بينما يملك المالك وحده صلاحية `MANAGE_USERS`.
- **حماية الرفع والمدخلات**: Middleware مخصص لحجم الرفع ([request_size_limit.py](../../backend/core/request_size_limit.py)) بالإضافة إلى قيود Caddy، مع تحقق Pydantic صارم في [schemas.py](../../backend/api/v1/schemas.py) (32KB).
- **هندسة الذكاء الاصطناعي**: موثّقة بالتفصيل الكامل في [ai_architecture_report.md](./ai-architecture-report.md).

---

## 4. نقاط القوة مقابل الفجوات والتحسينات المطلوبة

| الجانب | نقاط القوة الحالية ✅ | فجوات وتوصيات للتحسين ⚠️ |
|---|---|---|
| **الأمن والعزل** | عزل صارم عبر `TenantScopedDataAccess` + كلمات مرور Argon2 + دور DB مقيد `tahseel_app` + مصادقة JWT. | لا يوجد **Rate Limiting** على `/api/v1/auth/login` أو نقاط الـ LLM (`/copilot/ask`, `/recommendations/generate`) لحماية النظام من Brute-Force أو استهلاك رصيد OpenRouter. |
| **الأداء والتزامن** | استخدام `pool_pre_ping=True` في SQLAlchemy، وحسابات batch في دليل العملاء (`GET /customers`). | 1) Uvicorn يعمل حالياً بـ **worker واحد** بدون `--workers` مضبوط للإنتاج.<br>2) نموذج `multilingual-e5-small` يُحمّل داخل نفس عملية الباك إند (على CPU)، ومع زيادة Workers سيكرّر استهلاك الذاكرة ما لم يُدار بعناية.<br>3) إعدادات pool الافتراضية (`pool_size=5, max_overflow=10`) غير مخصّصة بعد. |
| **المراقبة والتتبع** | تسجيل ممتاز لعمليات الـ AI في `agent_runs` وللقرارات في `audit_logs`. | لا يوجد **Structured JSON Logging** ولا `Request-ID` موحد ولا مقاييس Prometheus/OpenTelemetry لتتبع زمن الاستجابة والأخطاء في الإنتاج. |
| **إدارة الجلسات** | JWT قصير الأجل (`60` دقيقة افتراضياً) يُخزن في `HttpOnly` cookie عبر الـ BFF. | لا توجد آلية Refresh Token أو Revocation List لإلغاء توكن فوري عند تعطيل مستخدم قبل انتهاء الـ 60 دقيقة (رغم أن `get_current_user` يتحقق من حالة المستخدم في القاعدة). |
| **الاختبارات** | **53 ملف اختبار** Pytest + حزمة تقييم `evals/` + Lint بـ `ruff` في CI. | يُنصح بتشغيل فحوصات حمل (Load Tests) على نقاط الداشبورد وقائمة التحصيل عند آلاف العملاء. |
