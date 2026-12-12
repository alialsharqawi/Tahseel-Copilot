# تقرير الـ ERD وتصميم قاعدة البيانات — Tahseel-Copilot

> [!IMPORTANT]
> **تصحيح مهم لعدد الجداول:** بفحص الكود الفعلي في [models.py](../../backend/db/models.py) والـ migrations، قاعدة البيانات فيها **19 جدول فعليًا**: جدول جذر واحد (`tenants`) + **18 جدول** تابعين للـ tenant (`TenantScoped`). كمان الـ ORM (`models.py`) والـ 9 Migrations متطابقين **100%** بدون أي انحراف.

---

## 1. مخطط الـ ERD الكامل (19 جدول — Mermaid)

```mermaid
erDiagram
    tenants ||--o| tenant_settings : "1:0..1 settings (PK+FK)"
    tenants ||--o{ users : "owns"
    tenants ||--o{ customers : "owns"
    tenants ||--o{ documents : "owns"
    tenants ||--o{ audit_logs : "owns"

    users |o--o{ customers : "assigned_collector"
    users |o--o{ invoices : "disputed_by"
    users ||--o{ promises_to_pay : "recorded_by"
    users ||--o{ customer_notes : "author_id"
    users ||--o{ agent_runs : "user_id"
    users |o--o{ recommendations : "decided_by"
    users ||--o{ draft_versions : "created_by"
    users ||--o{ collection_tasks : "assigned_to / created_by"
    users ||--o{ conversations : "user_id"
    users ||--o{ documents : "uploaded_by"
    users |o--o{ policy_rules : "confirmed_by"
    users |o--o{ tenant_settings : "updated_by"
    users ||--o{ audit_logs : "user_id"

    customers ||--o{ invoices : "customer_id"
    customers ||--o{ payments : "customer_id"
    customers ||--o{ promises_to_pay : "customer_id"
    customers ||--o{ risk_scores : "customer_id"
    customers ||--o{ customer_notes : "customer_id"
    customers ||--o{ recommendations : "customer_id"
    customers ||--o{ collection_tasks : "customer_id"
    customers |o--o{ conversations : "customer_id (opt)"
    customers |o--o{ document_chunks : "customer_id (opt)"

    invoices ||--o{ payments : "invoice_id"
    invoices ||--o{ promises_to_pay : "invoice_id (max 1 pending)"

    agent_runs ||--o{ recommendations : "agent_run_id"
    recommendations ||--o{ draft_versions : "recommendation_id"
    recommendations ||--o{ collection_tasks : "recommendation_id (max 1 pending)"

    conversations ||--o{ messages : "conversation_id"

    documents ||--o{ document_chunks : "document_id"
    documents ||--o{ policy_rules : "source_document_id"

    tenants {
        uuid id PK
        text name
        text industry
        timestamptz created_at
    }
    tenant_settings {
        uuid tenant_id PK_FK
        jsonb settings
        uuid updated_by FK
        timestamptz updated_at
    }
    users {
        uuid id PK
        uuid tenant_id FK
        text name
        text email "UQ lower per tenant"
        text password_hash
        text role "OWNER|FINANCE_MANAGER|COLLECTOR"
        timestamptz created_at
    }
    customers {
        uuid id PK
        uuid tenant_id FK
        text name
        text phone
        text email
        numeric credit_limit "14,2"
        text payment_terms
        text tier "strategic|regular"
        text sales_rep
        uuid assigned_collector FK
        text preferred_channel "call|whatsapp|email"
        text contact_person
        text status "active|inactive"
    }
    invoices {
        uuid id PK
        uuid tenant_id FK
        uuid customer_id FK
        text invoice_number "UQ per tenant"
        date invoice_date
        date due_date
        numeric amount "14,2"
        numeric paid_amount "14,2"
        text status "open|paid|disputed"
        text dispute_reason
        uuid disputed_by FK
        timestamptz disputed_at
    }
    payments {
        uuid id PK
        uuid tenant_id FK
        uuid customer_id FK
        uuid invoice_id FK
        numeric amount "14,2"
        date payment_date
        text method
    }
    promises_to_pay {
        uuid id PK
        uuid tenant_id FK
        uuid customer_id FK
        uuid invoice_id FK
        numeric promised_amount "14,2"
        date promise_date
        text status "pending|kept|broken"
        text source "ui|import"
        uuid recorded_by FK
        timestamptz resolved_at
        timestamptz deleted_at "soft delete"
    }
    risk_scores {
        uuid id PK
        uuid tenant_id FK
        uuid customer_id FK
        smallint score
        text level "LOW|MEDIUM|HIGH|CRITICAL"
        jsonb factors
        timestamptz calculated_at
    }
    customer_notes {
        uuid id PK
        uuid tenant_id FK
        uuid customer_id FK
        text note_type "collector|sales_rep|call_outcome"
        text text
        vector embedding "pgvector 384d"
        uuid author_id FK
        text source "ui|import"
        timestamptz deleted_at "soft delete"
    }
    conversations {
        uuid id PK
        uuid tenant_id FK
        uuid user_id FK
        uuid customer_id FK
    }
    messages {
        uuid id PK
        uuid tenant_id FK
        uuid conversation_id FK
        text role "user|assistant|tool"
        text content
        jsonb tool_calls
        boolean is_summary
    }
    agent_runs {
        uuid id PK
        uuid tenant_id FK
        uuid user_id FK
        text run_type
        jsonb input
        jsonb output
        jsonb tools_used
        text status
        text model
        int prompt_tokens
        int completion_tokens
        numeric cost_estimate "12,8"
        int latency_ms
    }
    recommendations {
        uuid id PK
        uuid tenant_id FK
        uuid customer_id FK
        uuid agent_run_id FK
        text action
        jsonb reasons
        jsonb citations
        boolean requires_manager_review
        text status "pending|approved|edited|rejected"
        uuid decided_by FK
        timestamptz decided_at
        text decision_reason
    }
    draft_versions {
        uuid id PK
        uuid tenant_id FK
        uuid recommendation_id FK
        text tone "formal|friendly|firm"
        text original_text
        text edited_text
        text edit_reason
        jsonb check_result
        uuid created_by FK
    }
    collection_tasks {
        uuid id PK
        uuid tenant_id FK
        uuid customer_id FK
        uuid recommendation_id FK
        uuid assigned_to FK
        text priority "HIGH|MEDIUM|LOW"
        text action
        timestamptz due_at
        text status "pending|done|cancelled"
        text notes
        uuid created_by FK
    }
    documents {
        uuid id PK
        uuid tenant_id FK
        text name
        text type
        text storage_path
        uuid uploaded_by FK
        date effective_date
    }
    document_chunks {
        uuid id PK
        uuid tenant_id FK
        uuid document_id FK
        uuid customer_id FK
        text policy_type
        text section
        int page
        date effective_date
        text text
        vector embedding "pgvector 384d"
    }
    policy_rules {
        uuid id PK
        uuid tenant_id FK
        text name
        text rule_type "escalation|grace_period|limit|review_required"
        jsonb condition
        jsonb outcome
        uuid source_document_id FK
        text source_section
        uuid confirmed_by FK
        timestamptz confirmed_at
        boolean active
    }
    audit_logs {
        uuid id PK
        uuid tenant_id FK
        uuid user_id FK
        text action
        text entity_type
        text entity_id
        jsonb before
        jsonb after
        timestamptz created_at
    }
```

> [!TIP]
> عشان بس المخطط يبقى مقروء، رسمنا أسهم `tenants` للرؤوس الأساسية فقط، لكن فعليًا **كل الجداول الـ 18 الأخرى** (بما فيها `invoices`, `payments`, `messages`, `document_chunks`, إلخ) فيها عمود `tenant_id NOT NULL REFERENCES tenants(id)` + Composite Foreign Keys `(tenant_id, fk)`.

---

## 2. ملخص الـ 19 جدول في 5 مجموعات

### المجموعة أ: المنصة والحوكمة (3 جداول)
1. **`tenants`:** الشركة (`id`, `name`, `industry`, `created_at`).
2. **`users`:** المستخدمون، `role` محصور بـ CHECK (`OWNER`, `FINANCE_MANAGER`, `COLLECTOR`)، و Unique Functional Index على `(tenant_id, lower(email))`.
3. **`audit_logs`:** سجل التدقيق (`action`, `entity_type`, `entity_id` نصّي، `before`/`after` JSONB) — محمي كـ **Append-Only** في الكود وفي Postgres.

### المجموعة ب: الذمم والمخاطر (5 جداول)
4. **`customers`:** بيانات العميل، `credit_limit NUMERIC(14,2)`، `tier` (`strategic`/`regular`)، `preferred_channel` (`call`/`whatsapp`/`email`)، `status` (`active`/`inactive`)، والمحصّل المسند (`assigned_collector`).
5. **`invoices`:** الفواتير، `uq_invoices_tenant_invoice_number` على `(tenant_id, invoice_number)`، فهرس `ix_invoices_tenant_customer_due` على `(tenant_id, customer_id, due_date)`، `status` (`open`/`paid`/`disputed`)، وبيانات النزاع.
6. **`payments`:** المدفوعات، فهرس `ix_payments_tenant_invoice` على `(tenant_id, invoice_id)`.
7. **`promises_to_pay`:** وعود السداد، `status` (`pending`/`kept`/`broken`)، `source` (`ui`/`import`)، `deleted_at` للـ soft delete، فهرس `(tenant_id, customer_id, deleted_at)`، و Partial Unique Index يضمن وعد `pending` واحد نشط لكل فاتورة.
8. **`risk_scores`:** سجل درجات الخطر (`SMALLINT score`، `level`، `factors JSONB`، `calculated_at` بدون `created_at`).

### المجموعة ج: ذاكرة العميل والمحادثات (3 جداول)
9. **`customer_notes`:** ملاحظات (`collector`/`sales_rep`/`call_outcome`)، `source` (`ui`/`import`)، عمود `embedding VECTOR`، `deleted_at` للـ soft delete، فهرس `ix_customer_notes_tenant_id`.
10. **`conversations`:** جلسات الـ Copilot (`user_id` إجباري، `customer_id` اختياري).
11. **`messages`:** رسائل المحادثة (`role`: `user`/`assistant`/`tool`، `tool_calls JSONB`، `is_summary BOOLEAN`).

### المجموعة د: الوكيل والتوصيات والمهام (4 جداول)
12. **`agent_runs`:** تشغيلات الـ AI، `input`/`output`/`tools_used` JSONB، عدادات التوكنز و `cost_estimate NUMERIC(12,8)` و `latency_ms`.
13. **`recommendations`:** التوصيات (`action` من 6 إجراءات، `reasons`/`citations` JSONB، `requires_manager_review`، `status`: `pending`/`approved`/`edited`/`rejected`، وقرار المستخدم).
14. **`draft_versions`:** المسودات (`tone`: `formal`/`friendly`/`firm`، `original_text`، `edited_text`، `edit_reason`، `check_result JSONB`).
15. **`collection_tasks`:** المهام (`priority`: `HIGH`/`MEDIUM`/`LOW`، `action`، `due_at`، `status`: `pending`/`done`/`cancelled`) + Partial Unique Index يضمن مهمة `pending` واحدة لكل توصية.

### المجموعة هـ: السياسات والـ RAG والإعدادات (4 جداول)
16. **`documents`:** ميتاداتا ملفات السياسات (`type` من 6 أنواع، `storage_path`، `effective_date`) + فهرسين partial unique لمنع التكرار سواء `effective_date` موجود أو `NULL`.
17. **`document_chunks`:** مقاطع السياسات (`policy_type`، `section`، `page`، `effective_date`، `text`، `embedding VECTOR`) + فهرس `ix_document_chunks_tenant_id`.
18. **`policy_rules`:** قواعد العمل المهيكلة (`rule_type`: `escalation`/`grace_period`/`limit`/`review_required`، `condition`/`outcome` JSONB، `source_document_id`، `source_section`، `confirmed_by`/`confirmed_at`، `active` — بدون `created_at`).
19. **`tenant_settings`:** جدول **1:0..1** مع `tenants` (مفتاحه الأساسي هو `tenant_id` نفسه بدون `id` منفصل، ومعه `settings JSONB` و `updated_by` و `updated_at`).

---

## 3. أنماط PostgreSQL والأمان المتقدمة

* **قواعد عامة (`models.py`):** لا يوجد `PostgreSQL ENUM` (كل الـ enums هي `TEXT` + `CHECK` constraint لتسهيل التعديل)، وكل الـ 80 Foreign Key شغالة بـ `ON DELETE NO ACTION` (مفيش cascade حذف عشوائي).
* **Composite Tenant-Scoped Foreign Keys ([0002_tenant_scoped_foreign_keys.py](../../backend/alembic/versions/0002_tenant_scoped_foreign_keys.py)):**
  * اتضاف `UNIQUE (tenant_id, id)` على 7 جداول أب (`users`, `customers`, `invoices`, `agent_runs`, `recommendations`, `conversations`, `documents`) + **31 Composite FK** من نوع `FOREIGN KEY (tenant_id, col) REFERENCES parent(tenant_id, id)` — مما يمنع ربط صفوف بين شركتين على مستوى محرك الداتابيز نفسه (ومع `MATCH SIMPLE` الأعمدة الاختيارية بتسمح بـ `NULL` عادي).
* **الـ Partial Unique Indexes:**
  1. `uq_promises_to_pay_tenant_invoice_active`: على `(tenant_id, invoice_id) WHERE deleted_at IS NULL AND status = 'pending'`.
  2. `uq_collection_tasks_tenant_recommendation_pending`: على `(tenant_id, recommendation_id) WHERE status = 'pending'`.
  3. `uq_documents_tenant_name_type_effective_date` و `uq_documents_tenant_name_type_null_effective_date`: للتغلب على إن `NULL != NULL` في Postgres ومنع تكرار الوثائق في الحالتين.
* **الـ Soft Delete والوصول المقيد ([tenant_access.py](../../backend/db/tenant_access.py)):**
  * `CustomerNote` و `PromiseToPay` بس اللي ليهم `deleted_at`.
  * `TenantScopedDataAccess` بيفرض `tenant_id` و `deleted_at IS NULL` تلقائيًا في كل `get` و `list` و `search_vectors`، ويمنع `update`/`delete` على `AuditLog` و `CustomerNote`، ويمنع تعديل `id` أو `tenant_id`.
* **`pgvector` والبحث الدلالي:**
  * عمودي `customer_notes.embedding` و `document_chunks.embedding` من نوع `VECTOR()` بدون بُعد ثابت في SQL (الموديل الفعلي 384 بُعد)، ومفيش فهرس ANN (HNSW/IVFFlat) متكريّت لسه — البحث بيستخدم `cosine_distance` (`<=>`) مفلترًا بـ `tenant_id` و `deleted_at IS NULL` في نفس الـ `WHERE`.
* **دور `tahseel_app` للـ Append-Only Audit ([0009_audit_append_only.py](../../backend/alembic/versions/0009_audit_append_only.py)):**
  * دور Postgres بدون superuser (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`) وبدون `CREATE` على `public`.
  * صلاحياته: `SELECT, INSERT, UPDATE, DELETE` على الجداول العادية، **وممنوع تمامًا** من `alembic_version`، وله فقط **`SELECT, INSERT` على `audit_logs`** (يعني `UPDATE`/`DELETE`/`TRUNCATE` مرفوضة من الداتابيز نفسها).

---

## 4. تسلسل تطور الـ Migrations (`0001` – `0009`)

| الرقم | الملف | التغيير الأساسي |
|---|---|---|
| `0001` | [0001_initial_schema.py](../../backend/alembic/versions/0001_initial_schema.py) | تفعيل `vector` وإنشاء الـ 19 جدول والقيود الأساسية و4 فهارس B-tree. |
| `0002` | [0002_tenant_scoped_foreign_keys.py](../../backend/alembic/versions/0002_tenant_scoped_foreign_keys.py) | إضافة 7 `uq_<table>_tenant_id` و31 Composite FK لمنع التداخل بين الشركات. |
| `0003` | [0003_unique_tenant_user_email.py](../../backend/alembic/versions/0003_unique_tenant_user_email.py) | فهرس فريد case-insensitive لبريد المستخدمين `(tenant_id, lower(email))`. |
| `0004` | [0004_document_duplicate_guard.py](../../backend/alembic/versions/0004_document_duplicate_guard.py) | فهرسين partial unique لمنع تكرار ملفات السياسات. |
| `0005` | [0005_agent_run_cost_precision.py](../../backend/alembic/versions/0005_agent_run_cost_precision.py) | توسيع `agent_runs.cost_estimate` من `NUMERIC(10,4)` إلى `NUMERIC(12,8)`. |
| `0006` | [0006_customer_memory_soft_delete.py](../../backend/alembic/versions/0006_customer_memory_soft_delete.py) | إضافة `promises_to_pay.deleted_at` وفهرس تفرد للوعد النشط. |
| `0007` | [0007_promise_source_provenance.py](../../backend/alembic/versions/0007_promise_source_provenance.py) | إضافة `promises_to_pay.source` (`ui` / `import`). |
| `0008` | [0008_promise_pending_unique.py](../../backend/alembic/versions/0008_promise_pending_unique.py) | تعديل شرط التفرد على الوعود ليكون `WHERE deleted_at IS NULL AND status = 'pending'` للسماح بوعود جديدة بعد حل القديم. |
| `0009` | [0009_audit_append_only.py](../../backend/alembic/versions/0009_audit_append_only.py) | تفرد مهمة `pending` واحدة لكل توصية + إنشاء دور `tahseel_app` وفرض append-only على `audit_logs`. |
| `0010` | [0010_integrity_checks_and_indexes.py](../../backend/alembic/versions/0010_integrity_checks_and_indexes.py) | إضافة `uq_invoices_tenant_customer_id` و FK ثلاثي `(tenant_id, customer_id, invoice_id)` على `payments` و `promises_to_pay` + 6 قيود `CHECK` مالية/رقمية (`amount > 0`, `paid_amount >= 0`, `due_date >= invoice_date`, `promised_amount > 0`, `score BETWEEN 0 AND 100`) + 14 فهرس B-tree مركب على `(tenant_id, ...)` للجداول عالية القراءة. |

---

## 5. حالة التطابق مع مستندات الداتابيز (`05_Database_Design.md` و `erd.dot`) — تم التحديث

> [!TIP]
> تم تحديث كل من [05_Database_Design.md](../../docs/lms/parts/05_Database_Design.md) و [erd.dot](../../docs/diagrams/erd.dot) ليتطابقا بالكامل مع `models.py` وجميع الـ migrations (`0001`–`0010`):

1. تمت إضافة عمود `promises_to_pay.source` (`0007`) و `deleted_at` (`0006`) في الجدول والمخطط.
2. تم توثيق الفهارس المضافة في `0003`–`0010` (بما فيها الـ 14 فهرس B-tree مركب والـ 6 قيود CHECK والـ FK الثلاثي لمطابقة العميل بين الفاتورة والدفعات/الوعود) وتحديث قسم 5 من `proposed` إلى `implemented`.
3. تم تحديث توثيق دور `tahseel_app` (migration `0009`) وموديل `intfloat/multilingual-e5-small` و `cosine_distance` وإعداد `timezone` في `tenant_settings` — مع الإبقاء على `VECTOR()` غير محدد الأبعاد لأن `test_tenant_access.py` و `test_models.py` تختبر متجهات 2D و `dim is None`.
4. تم استكمال الأسهم المفقودة في `erd.dot` (`tenants -> users`، `tenants -> tenant_settings (1:0..1)`، `users -> audit_logs`) وتوضيح قيود `(max 1 pending)` والـ FK الثلاثي `(tenant_id, customer_id, invoice_id)`.
