# تقرير هندسة قاعدة البيانات (Database Architecture Report) — تحصيل

> [!NOTE]
> **ملخص تنفيذي:**
> قاعدة البيانات تعمل على **PostgreSQL 17.12** مع إضافة **pgvector 0.8.7** كقاعدة موحّدة (تجمع البيانات المالية العلائقية + المتجهات الدلالية + ذاكرة المحادثات + سجل التدقيق). تم تصميمها بمستوى عالٍ من النزاهة المحاسبية والأمان: مفاتيح أجنبية مركّبة تمنع تداخل المؤسسات (`tenant_id`), قيود `CHECK` صارمة للأرقام والتواريخ، ودور تشغيل مقيد الصلاحيات (`tahseel_app`) يمنع تعديل أو حذف `audit_logs` على مستوى قاعدة البيانات نفسها.

---

## 1. المواصفات الحية الحالية (Live Verified Snapshot)

| الخاصية | القيمة الفعلية | المرجع |
|---|---|---|
| **محرك قاعدة البيانات** | PostgreSQL `17.12` (Debian, 64-bit) داخل `pgvector/pgvector:0.8.7-pg17` (Pinned SHA256) | [compose.yaml](../../compose.yaml) |
| **الإضافات المفعّلة** | `plpgsql` (`1.0`) · `vector` (`0.8.7` — يدعم `HNSW` و `IVFFlat`) | `database/init/001-enable-pgvector.sql` |
| **الترحيلات (`Alembic`)** | **10 ترحيلات** متسلسلة من `0001` حتى `0010_integrity_checks_indexes` (الحالة الحالية = أحدث إصدار) | `backend/alembic/versions/` |
| **عدد الجداول والفهارس** | **20 جدولاً** (`19` جدول تطبيق + `alembic_version`) · **53 فهرساً** | [models.py](../../backend/db/models.py) |
| **الحذف الناعم (`Soft Delete`)** | مفعّل على `customer_notes` و `promises_to_pay` عبر `deleted_at` (مُرشّح تلقائياً في `TenantScopedDataAccess`) | [0006_customer_memory_soft_delete.py](../../backend/alembic/versions/0006_customer_memory_soft_delete.py) |
| **حماية سجل التدقيق** | دور **`tahseel_app`** (`NOSUPERUSER`, `NOCREATEDB`, `NOBYPASSRLS`) يملك `SELECT, INSERT` فقط على `audit_logs` وممنوع تماماً من `UPDATE`/`DELETE` و `alembic_version` | [0009_audit_append_only.py](../../backend/alembic/versions/0009_audit_append_only.py) |

---

## 2. خريطة الجداول وعدد الصفوف الحية (Live Database)

```mermaid
erDiagram
    tenants ||--|| tenant_settings : configures
    tenants ||--o{ users : employs
    tenants ||--o{ customers : owns
    users ||--o{ customers : assigned_collector
    customers ||--o{ invoices : billed
    invoices ||--o{ payments : settled_by
    invoices ||--o{ promises_to_pay : promised_for
    customers ||--o{ risk_scores : scored
    customers ||--o{ customer_notes : has_memory_vector
    customers ||--o{ recommendations : receives
    recommendations ||--o{ draft_versions : drafts
    recommendations ||--o{ collection_tasks : spawns
    customers ||--o{ conversations : chat_threads
    conversations ||--o{ messages : contains
    tenants ||--o{ documents : uploads
    documents ||--o{ document_chunks : chunked_vector
    documents ||--o{ policy_rules : extracts
    tenants ||--o{ agent_runs : tracks_llm_cost
    tenants ||--o{ audit_logs : append_only_trail
```

| المجموعة | الجدول | الصفوف الحية حالياً | الدور الرئيسي |
|---|---|---|---|
| **المؤسسات والوصول** | `tenants` | `2` | المؤسسات المسجلة *(ملاحظة: يوجد مؤسستان تجريبيتان في البيئة المحلية)* |
| | `tenant_settings` | `2` | أوزان المخاطر، حدود التذكيرات، عتبات التصعيد، والمنطقة الزمنية |
| | `users` | `10` | حسابات المالك والمدير المالي والمحصّلين (كلمات مرور Argon2) |
| **النواة المالية** | `customers` | `240` | ملفات العملاء، حد الائتمان، الفئة (`strategic`/`regular`)، المحصّل المسؤول |
| | `invoices` | `3,000` | الفواتير (`amount`, `paid_amount`, `due_date`, `status` بما فيه `disputed`) |
| | `payments` | `5,000` | سجلات المدفوعات المرتبطة بالفاتورة والعميل والمؤسسة |
| | `risk_scores` | `136` | سجل درجات المخاطر التاريخية (`0–100`) |
| **التحصيل والذاكرة** | `promises_to_pay` | `61` | وعود السداد مع فهرس فريد يمنع تكرار وعد `pending` لنفس الفاتورة |
| | `customer_notes` | `24` | الملاحظات ونتائج المكالمات + متجه `vector(384)` للبحث الدلالي |
| | `recommendations` | `11` | توصيات التحصيل الذكية وحالة اعتمادها (`pending`/`approved`/`edited`/`rejected`) |
| | `draft_versions` | `11` | مسودات الرسائل العربية الأصلية والمعدّلة مع سبب التعديل |
| | `collection_tasks` | `6` | مهام المتابعة التنفيذية مع فهرس فريد يمنع تكرار مهمة `pending` لنفس التوصية |
| **السياسات والوكيل** | `documents` | `21` | مستندات السياسات المرفوعة مع حماية منع التكرار (SHA-256) |
| | `document_chunks` | `42` | مقاطع السياسات (`480` توكن) + متجه `vector(384)` |
| | `policy_rules` | `1` | قواعد السياسات المستخرجة والمؤكدة حتمياً |
| | `conversations` | `4` | جلسات محادثة `Copilot` لكل `(tenant, user, customer)` |
| | `messages` | `42` | رسائل المحادثات + الملخصات الحتمية الدورية (`is_summary`) |
| **الحوكمة والتكلفة** | `agent_runs` | `33` | سجل كل تشغيل للـ LLM بالتوكنز والتكلفة (`Decimal`) والأدوات المستخدمة |
| | `audit_logs` | `208` | سجل التدقيق غير القابل للتعديل (Append-Only) |
| | `alembic_version` | `1` | نسخة الترحيل الحالية (`0010_integrity_checks_indexes`) |

---

## 3. تطور النزاهة والأمان عبر الترحيلات الـ 10

- **`0001` – `0002`**: المخطط الأساسي + **مفاتيح أجنبية مركّبة تشمل `tenant_id`** (`(tenant_id, id)`) بحيث يستحيل فيزيائياً ربط فاتورة أو دفعة من مؤسسة بعميل من مؤسسة أخرى.
- **`0003` – `0004`**: تفرد البريد داخل المؤسسة + منع رفع نفس مستند السياسة مرتين.
- **`0005` – `0008`**: دقة عالية لتكلفة الـ LLM (`agent_runs`) + حذف ناعم للذاكرة (`deleted_at`) + مصدر وعد السداد + منع وعدين `pending` متزامنين على نفس الفاتورة.
- **`0009`**: فصل صلاحيات التشغيل عبر دور **`tahseel_app`** (تطبيق Append-Only حقيقي على `audit_logs`) + منع تكرار مهمة `pending` لنفس التوصية.
- **`0010`**: مفاتيح مركّبة `(tenant_id, customer_id, invoice_id)` بين المدفوعات/الوعود والفواتير + **6 قيود `CHECK`** (`amount > 0`, `paid_amount >= 0`, `due_date >= invoice_date`, `score BETWEEN 0 AND 100`) + **14 فهرساً مركّباً** للأداء.

---

## 4. نقاط القوة مقابل الفجوات وتوصيات التوسّع

| الجانب | الوضع الحالي ✅ | فجوات وتوصيات قبل التوسّع ⚠️ |
|---|---|---|
| **عزل المؤسسات (Multi-Tenancy)** | ممتاز على مستوى التطبيق (`TenantScopedDataAccess`) وعلى مستوى المفاتيح المركّبة (`Composite FKs`). | لا يوجد **PostgreSQL Row-Level Security (RLS)** مفعّل على الجداول؛ الاعتماد حالياً على انضباط الكود باستخدام `TenantScopedDataAccess` (إضافة RLS كطبقة دفاع ثانية اختيارية مستقبلاً ممتازة). |
| **أداء البحث المتجهي (`pgvector`)** | 53 فهرساً علائقياً ممتازاً (`0010`) تغطي كل الاستعلامات اليومية. | **لا يوجد حالياً فهرس `HNSW` أو `IVFFlat`** على عمودي المتجهات في `document_chunks` و `customer_notes` (البحث يتم بمسح كامل Exact Cosine Scan — سريع حالياً عند عشرات الصفوف، لكن يُنصح بإضافة `HNSW` عند تجاوز `5,000–10,000` مقطع/ملاحظة). |
| **النسخ الاحتياطي والاسترجاع** | أوامر `pg_dump` / `pg_restore` موثقة في `README.md`، مع حماية مجلد البيانات عبر Docker named volume (`postgres_data`). | **لا يوجد نظام نسخ احتياطي آلي مجدول (Automated Off-Site Backups)** إلى S3 / Object Storage مع اختبار استرجاع دوري. |
| **مراقبة القاعدة واتصالاتها** | `pool_pre_ping=True` يمنع الاتصالات الميتة. | ضبط `pool_size` و `max_overflow` وإضافة `PgBouncer` إذا تم رفع عدد `uvicorn workers` لاحقاً، وضبط `shared_buffers` و `work_mem` على السيرفر الفعلي. |
| **بيانات البيئة المحلية** | قاعدة البيانات الحية تحتوي على `2` tenants تجريبيين (`11111111-...` و `284ea24f-...`). | في الإنتاج الفعلي يجب البدء بقاعدة نظيفة تماماً (`alembic upgrade head` بدون تشغيل `seed_demo`). |
