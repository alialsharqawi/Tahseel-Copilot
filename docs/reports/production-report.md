# تقرير الجاهزية للإنتاج والنشر (Production & Deployment Report) — تحصيل

> [!IMPORTANT]
> **التقييم التنفيذي للجاهزية:**
> البنية التحتية للتطبيق **مصممة باحترافية عالية لبيئة VPS / Docker Compose** (عزل شبكات داخلي، Reverse Proxy بشهادات HTTPS تلقائية، صور Docker مثبتة بـ SHA-256 Digest، فصل صلاحيات قاعدة البيانات، وحدود حجم للرفع).
> ومع ذلك، **قبل فتح النظام لعملاء حقيقيين بأموال حقيقية** توجد **6 نقاط تشغيلية حرجة (P0)** يجب استكمالها (النسخ الاحتياطي الآلي، Rate Limiting، تعدد Workers، المراقبة والتنبيهات، حجب الـ Ports المحلية/أمان السيرفر، ومراجعة آخر 5 شاشات).

---

## 1. معمارية التشغيل الحالية (`compose.yaml` + `deploy/Caddyfile`)

```mermaid
flowchart TB
    Internet["المتصفح / الإنترنت (TCP 80 & 443)"] --> Caddy["Caddy 2 Reverse Proxy (Auto HTTPS + Security Headers + Upload Caps)"]

    subgraph FrontendProxyNet["الشبكة: frontend_proxy"]
        Caddy -->|"/* & /bff/*"| FE["Next.js 16 Frontend (:3000)"]
    end

    subgraph BackendProxyNet["الشبكة: backend_proxy"]
        Caddy -->|"/api/* & /health"| BE["FastAPI Backend (:8000)"]
        FE -->|"BACKEND_INTERNAL_URL (BFF)"| BE
    end

    subgraph DatabaseNet["الشبكة: database (معزولة تماماً)"]
        BE -->|"tahseel_app (Least Privilege)"| DB["PostgreSQL 17 + pgvector (:5432)"]
    end

    BE -->|"HTTPS"| OR["OpenRouter API (gemini-2.5-flash-lite + gpt-4o-mini)"]
```

### تفاصيل الحاويات الأربع في [compose.yaml](../../compose.yaml)

| الخدمة | الصورة / البناء | الشبكات | التخزين الدائم (`Volumes`) | فحص الصحة (`Healthcheck`) |
|---|---|---|---|---|
| **`proxy`** | `caddy:2-alpine` *(Pinned SHA256)* | `frontend_proxy`, `backend_proxy` | `caddy_data` (شهادات TLS)، `caddy_config` | فحص `/health` (منافذ `80` و `443` عامة) |
| **`frontend`** | `node:24-alpine` *(Pinned SHA256)* · `npm ci` + `npm run build` | `frontend_proxy`, `backend_proxy` | بدون تخزين (Stateless) | `GET http://127.0.0.1:3000/api/health` كل `10s` (مربوط بـ `127.0.0.1:3000` فقط) |
| **`backend`** | `python:3.11-slim` *(Pinned SHA256)* · `pip --require-hashes` | `database`, `backend_proxy` | `policy_documents` (`/var/lib/tahseel/documents`)، `embedding_cache` (`/var/cache/huggingface`) | `GET http://127.0.0.1:8000/health` كل `5s` (مربوط بـ `127.0.0.1:8000` فقط) |
| **`db`** | `pgvector/pgvector:0.8.7-pg17` *(Pinned SHA256)* | `database` | `postgres_data` (`/var/lib/postgresql/data`) | `pg_isready` كل `5s` (مربوط بـ `127.0.0.1:5433` فقط) |

---

## 2. الأمن المدمج حالياً في بيئة النشر ✅

1. **HTTPS تلقائي ورؤوس أمان ([Caddyfile](../../deploy/Caddyfile))**:
   - تحويل تلقائي من HTTP إلى HTTPS وإصدار وتجديد شهادات Let's Encrypt تلقائياً عبر متغير `DOMAIN`.
   - رؤوس أمان مفعّلة: `X-Content-Type-Options: nosniff`، `X-Frame-Options: DENY`، `Referrer-Policy: strict-origin-when-cross-origin`.
2. **حماية ضد رفع الملفات الضخمة (DoS Upload Protection)**:
   - حد أقصى **`6 MiB`** لرفع السياسات (`/api/v1/documents`) وحد **`22 MiB`** لاستيراد المستحقات (`/api/v1/imports/*` و `/bff/imports/*`) مع إرجاع `413 Payload Too Large` + حماية ثانية داخل الباك إند.
3. **عزل الشبكات والمنافذ**:
   - قاعدة البيانات على شبكة `database` الداخلية فقط؛ لا يمكن للفرونت إند ولا لـ Caddy الوصول إليها مباشرة.
   - منافذ `3000` و `8000` و `5433` مربوطة بـ `127.0.0.1` فقط، والإنترنت يصل لـ Caddy (`80`/`443`) فقط.
4. **أمن سلسلة التوريد والـ CI ([ci.yml](../../.github/workflows/ci.yml))**:
   - كل صور Docker مثبتة بـ `@sha256:...`، وحزم Python مثبتة بـ `--require-hashes`، وحزم Node بـ `npm ci`.
   - مسار CI آلي على كل Pull Request يشغّل: `ruff check/format`، `pytest` ضد PostgreSQL 17 حقيقي، حزمة تقييمات الذكاء الاصطناعي (`evals/run_evaluations.py`)، `eslint`، `vitest`، `tsc --noEmit`، و `next build`.
5. **تهيئة الـ AI الإنتاجية الحالية (`.env`)**:
   - الموديل الأساسي ومخطط الاستيراد: `google/gemini-2.5-flash-lite` (زمن استجابة حي `2.83s`، تكلفة ~\$0.10/\$0.40 لكل مليون توكن).
   - الموديل البديل التلقائي (`Fallback`): `openai/gpt-4o-mini` مع `LLM_RETRIES=2` و `LLM_TIMEOUT_SECONDS=30`.

---

## 3. قائمة الجاهزية للإنتاج الفعلي (Production Go-Live Checklist)

### أ. متطلبات حرجة قبل الإطلاق الفعلي (Must-Have — P0)

| # | البند | الوضع الحالي | الإجراء المطلوب قبل الإطلاق |
|---|---|---|---|
| 1 | **النسخ الاحتياطي الآلي خارج السيرفر** | ❌ يدوي فقط (`pg_dump` في `README.md`) | جدولة `pg_dump` يومي مشفّر + نسخ مجلد `policy_documents` إلى تخزين خارجي (S3 / Backblaze / R2) مع اختبار استرجاع شهري. |
| 2 | **تحديد معدل الطلبات (Rate Limiting)** | ❌ غير مفعّل | إضافة Rate Limit في Caddy أو FastAPI على `/api/v1/auth/login` (منع Brute-Force) وعلى نقاط الـ AI (`/copilot/ask`, `/recommendations/generate`, `/drafts`) للتحكم في فاتورة OpenRouter. |
| 3 | **تشغيل الحاويات بمستخدم غير `root`** | ❌ حاويتا `backend` و `frontend` تعملان بـ `root` افتراضياً | إضافة `USER appuser` غير متميز داخل `backend/Dockerfile` و `frontend/Dockerfile` مع ضبط صلاحيات `/var/lib/tahseel/documents` و `/var/cache/huggingface`. |
| 4 | **المراقبة، السجلات المركزية، والتنبيهات** | ❌ سجلات Docker المحلية فقط | إضافة Structured JSON Logging + تنبيهات Uptime على `/health` و `/api/health` + تنبيهات لأخطاء `5xx` وارتفاع زمن استجابة OpenRouter أو امتلاء القرص. |
| 5 | **استراتيجية الترحيل الآمن عند النشر** | ⚠️ تشغيل `alembic upgrade head` يتم يدوياً | توثيق وأتمتة خطوة نشر قياسية: *(1) نسخة احتياطية قبل الترحيل ← (2) `alembic upgrade head` بـ `DATABASE_URL` ← (3) إعادة تشغيل الخدمات بـ `APP_DATABASE_URL` (`tahseel_app`)*. |
| 6 | **إكمال مراجعة آخر 5 شاشات** | ⏳ تم إنهاء 6/11 شاشة | إتمام فحص الشاشات المتبقية (`/disputed-invoices`, `/import`, `/policies`, `/settings`, `/audit`) والتحقق من كل الأدوار قبل الإطلاق. |

### ب. تحسينات تشغيلية مهمة بعد الإطلاق أو أثناء التوسّع (Recommended — P1)

| # | البند | التوصية |
|---|---|---|
| 1 | **رؤوس أمان إضافية في Caddy** | إضافة `Strict-Transport-Security (HSTS)` و `Content-Security-Policy (CSP)` مضبوطة لخطوط Google Fonts. |
| 2 | **تحجيم الأداء والموارد (`deploy.resources`)** | وضع حدود `mem_limit` / `cpus` لكل حاوية في `compose.yaml`، تفعيل `output: "standalone"` في Next.js لتصغير صورة الفرونت، وضبط `--workers` للباك إند مع الانتباه لذاكرة نموذج `multilingual-e5-small` (~500MB لكل worker). |
| 3 | **حماية المفتاح والأسرار** | توليد `APP_SECRET_KEY` عشوائي قوي (>= 32 بايت)، كلمات مرور مختلفة تماماً لـ `POSTGRES_PASSWORD` و `TAHSEEL_APP_DB_PASSWORD`، وعدم ترك متغيرات `DEMO_*` في بيئة الإنتاج. |
| 4 | **سقف ميزانية OpenRouter** | تعيين **Monthly Credit Limit** على مفتاح OpenRouter الإنتاجي في لوحة OpenRouter نفسها كصمام أمان مالي إضافي. |
| 5 | **اختبارات E2E قبل النشر** | إضافة اختبارات Playwright خفيفة تغطي: تسجيل الدخول ← الداشبورد ← القائمة ← ملف العميل ← اعتماد توصية ← تحويل لمهمة. |
