# تقرير الـ Pipelines الكاملة — Tahseel-Copilot

التقرير ده بيغطي كل المسارات (Pipelines) في المشروع من أول ضغطة اليوزر في الـ Frontend لحد حفظ الداتا في PostgreSQL، موثّقًا بالملفات والحدود وآليات الأمان الفعلية في الكود.

---

## 1. مسار استيراد البيانات (Receivables & Payments Import Pipeline)

**Endpoints:** `POST /api/v1/imports/preview` و `POST /api/v1/imports/confirm` (عبر BFF: `/bff/imports/preview` و `/bff/imports/confirm`)  
**الصلاحية:** `Permission.IMPORT_DATA_AND_POLICIES` (`OWNER`, `FINANCE_MANAGER`)  
**الملفات:** [imports.py](../../backend/api/v1/imports.py)، [data_import.py](../../backend/services/data_import.py)، [column_mapping.py](../../backend/services/column_mapping.py)

```mermaid
flowchart LR
    U["1. Upload CSV / XLSX\n(Max 10 MiB, 10k rows, 100 cols)"] --> P["2. Parse & Detect\n(UTF-8/CP1256/Latin-1,\nDelimiter, Excel openpyxl)"]
    P --> M1["3a. Deterministic\nHeader Alias Mapping"]
    M1 -->|"Missing Required Fields"| M2["3b. PII-Masked LLM Mapping\n(column_1..N + Safe Vocab +\n3 Masked Rows Only)"]
    M1 -->|"All 5 Required Matched"| V["4. Validate, Dedup &\nCalculate Receivables Preview"]
    M2 -->|"Fallback to Deterministic\non Error"| V
    V --> S["5. Stage Temp JSON (0600)\n+ Sign HS256 JWT (TTL 30m)"]
    S -->|"User Reviews & Confirms\n(with optional skip_rows)"| C["6. Lock Tenant FOR UPDATE\n+ Savepoint Upsert\nCustomers / Invoices / Payments"]
```

### تفاصيل المراحل:
1. **حدود وفك الملف ([data_import.py](../../backend/services/data_import.py#L24-L276)):**
   * يقرأ بحد أقصى `10 MiB` (`MAX_IMPORT_BYTES`)، `10,000` صف، `100` عمود، ومبالغ أقل من $10^{12}$.
   * **CSV:** يرفض الملفات اللي فيها null bytes، يشيل BOM، ويجرّب الترميزات بالترتيب: `utf-8-sig` ← `cp1256` (عربي ويندوز) ← `cp1252` ← `latin-1`، ويكتشف الفاصل تلقائيًا (`,` أو `;` أو `\t` أو `|`).
   * **Excel (`.xlsx` / `.xlsm`):** يقرأ عبر `openpyxl` بوضع `read_only=True, data_only=True` ويحوّل الـ floats لـ `Decimal` عشان مفيش أخطاء تقريب ثنائي.
2. **الـ Column Mapping بدون تسريب PII ([column_mapping.py](../../backend/services/column_mapping.py#L163-L331)):**
   * الحقول الـ 5 الإجبارية: `customer_name`, `invoice_number`, `invoice_date`, `due_date`, `invoice_amount` + 7 اختيارية (`paid_amount`, `payment_date`, `sales_rep`, `payment_terms`, `phone`, `email`, `status`).
   * الأول بيطابق بـ aliases حتمية محلية (`suggest_mapping`).
   * لو لسه فيه حقول إجبارية ناقصة، بيكلم `LLMClient(task="column_mapping")` (بيشترط تعيين `OPENROUTER_MODEL_COLUMN_MAPPING`) لكن بيبعتله بس:
     * أسماء وهمية `column_1..column_N`، ووصف مفلتر على قاموس محاسبي آمن عربي/إنجليزي فقط (أي كلمة مش في القاموس بتتحول لـ `<UNKNOWN>`).
     * أول 3 صفوف **مقنّعة بالكامل** لرموز نوع بس: `<BLANK>`, `<EMAIL>`, `<DATE>`, `<PHONE>`, `<NUMBER>`, `<TEXT>`.
   * لو الـ LLM فشل أو مش متضبط، بيرجع تلقائيًا للـ deterministic mapping.
3. **التنظيف والتحقق (Validation & Preview):**
   * ينضّف العملة (`EGP`, `LE`, `ج.م`, `جنيه`) والفواصل، ويقبل صيغ تواريخ ISO و `DD/MM/YYYY` و `DD-MM-YYYY`.
   * يكشف تكرار `invoice_number` داخل الملف أو مع الموجود في الداتابيز، ويدعم ملف مدفوعات منفصل (`payments_file`)، ويشغّل `calculate_receivables` عشان يطلع ملخص الأرصدة قبل الحفظ.
4. **تخزين الـ Preview المؤقت (30 دقيقة) ومنع الـ Replay ومسح PII:**
   * يحفظ الداتا في `<tempdir>/tahseel_import_previews/<uuid>.json` بكتابة atomic وصلاحيات `0600`، ويرجّع JWT موقّع بـ `APP_SECRET_KEY` (صالح `1800` ثانية) مربوط بـ `tenant_id` و `user_id`.
   * فور نجاح `session.commit()` في `/imports/confirm`، تُستدعى `consume_preview()` لتستبدل ملف الـ JSON فورًا بـ tombstone خالٍ من أي PII (`{"consumed": true, ...}` بصلاحيات `0600` و `os.replace`)؛ أي محاولة replay لنفس الـ JWT (حتى لو كل الصفوف كانت skipped) ترجع **409**، مع الحفاظ على إمكانية إعادة المحاولة بعد أخطاء `422`.
   * دالة التنظيف `_cleanup_expired_previews()` تشتغل في `encode_preview()` و `decode_preview()` وتمسح ملفات `.json` و `.tmp` المهجورة اللي عدى عليها `PREVIEW_TTL_SECONDS + 60` (وكمان تحذف أي JSON تالف).
5. **الحفظ الذري، تطبيع الأسماء العربية، وتسجيل التدقيق (Atomic Commit, Arabic Normalization & Audit Log):**
   * يعمل `SELECT ... FROM tenants WHERE id = :tid FOR UPDATE` عشان يمنع سباق استيراد متزامن، ويعيد فحص التكرارات، ويطابق أسماء العملاء أولًا بمطابقة دقيقة (`casefold`) ثم بمفتاح عربي مطبّع (`normalize_customer_name_key`: إزالة التشكيل والتطويل، توحيد `أ/إ/آ/ٱ → ا` و `ى → ي` و `ة → ه`، وتقليص المسافات) عشان عميل واحد ما يتقسّمش على سجلّين.
   * يدخل `begin_nested()` savepoint ينشئ/يحدّث `Customer` ثم `Invoice` ثم `Payment(method="import")` ويحدّث حالة الفاتورة لـ `paid` لو المدفوعات حتى `report_date` غطتها بالكامل.
   * داخل نفس الـ savepoint الذري، يسجّل صف `AuditLog` (`action="data_import.confirm"`, `entity_type="data_import"`) يحتوي على ملخص الأعداد (`customers_created`, `invoices_created`, `payments_created`, `rows_skipped`, `payment_rows_skipped`, `report_date`) بدون أي PII.

---

## 2. مسار السياسات والـ RAG وقواعد العمل (Policy Ingestion & Retrieval Pipeline)

**Endpoints:** `GET/POST /api/v1/documents` و `GET/POST/PATCH /api/v1/policy-rules` + `/confirm`  
**الملفات:** [documents.py](../../backend/api/v1/documents.py)، [document_storage.py](../../backend/services/document_storage.py)، [policy_documents.py](../../backend/services/policy_documents.py)، [embeddings.py](../../backend/services/embeddings.py)، [policy_retrieval.py](../../backend/services/policy_retrieval.py)

```mermaid
flowchart TD
    subgraph Ingestion ["A. Policy Document Ingestion"]
        D1["Upload .md / .txt\n(ASGI Limit 6 MiB, File Limit 5 MiB)"] --> D2["Section-Aware Parser\n(H1..H6 Stack, Keep §x.x & Conflict Notes)"]
        D2 --> D3["Duplicate Guard\n(tenant, name, type, effective_date)"]
        D3 --> D4["Token-Aware Sentence Chunker\n(Max 512 tokens, Overlap 48)"]
        D4 --> D5["Multilingual E5-Small CPU\n('passage: ' prefix -> 384-dim L2)"]
        D5 --> D6["Exclusive File Write (xb)\n+ Atomic DB Insert\n(documents + document_chunks)"]
    end

    subgraph Retrieval ["B. RAG Retrieval + Deterministic Rules + Conflict Check"]
        Q1["Query + Optional customer_id"] --> Q2["Embed Query ('query: ' prefix)\n+ pgvector Cosine Search\n(tenant + effective_date <= as_of)"]
        Q2 --> Q3["Filter relevance >= 0.8365\n& Attach Citations"]
        Q1 --> R1["Evaluate Active Confirmed\npolicy_rules (JSONB Decimal Ops)"]
        Q3 --> C1["3-Layer Conflict Detection\n(1. Text Ref, 2. Rule Outcome,\n3. Narrow LLM Classifier temp=0)"]
        R1 --> C1
        C1 --> OUT["Return Passages, Triggered Rules,\nno_relevant_policy_found,\nrequires_human_review"]
    end
```

### تفاصيل مهمة:
* **حد الحجم قبل التحليل:** Middleware اسمه `PolicyUploadRequestSizeLimitMiddleware` ([request_size_limit.py](../../backend/core/request_size_limit.py)) يوقف أي ريكويست فوق `6 MiB` بـ 413 قبل multipart parsing، والـ handler يفرض حد `5 MiB` للملف.
* **تقطيع ذكي يحافظ على السياق:** [policy_documents.py](../../backend/services/policy_documents.py) بيحمي الاختصارات العربية والإنجليزية (`ج.م.`, `د.`, `e.g.`, `L.E.`) أثناء تقسيم الجمل، ويحافظ على رقم القسم `§x.x` وكود الوثيقة `SD-NNN`، ولو فيه نص أطول من 512 توكن في الـ embedding بيتعمله sliding window (`480` توكن / overlap `48`) مع mean-pooling وتطبيع L2.
* **قواعد العمل المؤكدة (`policy_rules`):** إنشاء أو تعديل أي قاعدة ([configuration/service.py](../../backend/configuration/service.py#L172-L336)) يتحقق من وجود الوثيقة والـ section المفهرسين ويخليها `active=False` لحد ما يأكدها مسؤول بـ `POST /policy-rules/{id}/confirm` (مع سجل في `audit_logs`). وقت الاسترجاع بتتقيّم حتميًا بمقارنات `Decimal` دقيقة (`eq, ne, gt, gte, lt, lte, in`).
* **عتبات التشابه في الـ RAG والذاكرة (قابلة للضبط + ملاحظة العامية المصرية):** العتبات الافتراضية `0.8365` للسياسات و `0.83` لذاكرة العميل أصبحت قابلة للتعديل عبر متغيرات البيئة `POLICY_MIN_RELEVANCE` و `MEMORY_MIN_RELEVANCE` ([config.py](../../backend/core/config.py)). تجريبيًا على `multilingual-e5-small`، 5 من أصل 7 أسئلة بالعامية المصرية سقطت تحت `0.8365` (`0.8137–0.8355`) مع هامش حرج جدًا (`0.0005`) بين `MIX-001` (`0.8367`) و `NP-001` (`0.8362`)، مما يعني أن دعم العامية المصرية بشكل موثوق يحتاج لاحقًا خطوة إعادة صياغة/تطبيع للسؤال أو Reranker وليس مجرد خفض أعمى للعتبة.
* **كشف التعارض من 3 طبقات:**
  1. إشارات التعارض النصية (`deliberately conflicts with SD-NNN`).
  2. تعارض مخرجات قواعد `policy_rules` المتفعلة على نفس المفتاح.
  3. مصنّف LLM ضيّق (`temperature=0`) لو رجع ≥ 2 فقرات، بيعامل الفقرات كـ `untrusted_passages` ولو كشف تعارض يفعّل `requires_human_review = True`.

---

## 3. مسار ذاكرة العميل (Customer Memory Pipeline)

**Endpoints:** `/api/v1/customers/{id}/notes`، `/call-results`، `/promises`، `/recall`، `/agent/ask`  
**الملفات:** [customer_memory.py](../../backend/services/customer_memory.py)، [memory_retrieval.py](../../backend/services/memory_retrieval.py)، [memory_tool.py](../../backend/services/memory_tool.py)

1. **إنشاء ملاحظة أو نتيجة مكالمة:** بيتعملها Embedding فوري (`"passage: "`)؛ ولو موديل الـ embedding وقع بيرجع **503** ومش بيحفظ ملاحظة بدون vector (**Fail-Closed**). بيكتب `AuditLog` مسجّل فيه `text_length` بس بدون النص الخام حفاظًا على الخصوصية.
2. **إنشاء وعد سداد:** يرفض `promise_date < invoice_date` (422)، ويعيد تقييم الوعود السابقة على الفاتورة؛ لو فيه وعد لسه `pending` يرفض بـ **409** (محمي كمان بـ Partial Unique Index في Postgres).
3. **الحذف الناعم (Soft Delete):** متاح للـ `OWNER` و `FINANCE_MANAGER` فقط (`Permission.SOFT_DELETE_MEMORY`). بيضبط `deleted_at = now(UTC)` وبيسجّل `AuditLog`، و `TenantScopedDataAccess` بيخفيها أوتوماتيك من القوائم ومن البحث الدلالي.
4. **الاسترجاع الهجين (`recall_memory`):**
   * يجيب **أحدث 3 ملاحظات** للعميل (`DEFAULT_RECENT_NOTE_COUNT = 3`) بغض النظر عن التشابه.
   * يكمل عليهم لحد **8 ملاحظات** (`DEFAULT_MEMORY_LIMIT = 8`) من أقدم الملاحظات اللي تشابهها الدلالي مع السؤال `>= 0.83` (`DEFAULT_MIN_RELEVANCE`).
   * يرتب الكل بـ `(relevance, created_at)` تنازليًا.
5. **الحماية من Prompt Injection:** في endpoint `/customers/{id}/agent/ask` (المقفل على `recall_memory` فقط)، الـ orchestrator بيُجبر الموديل في أول لفة يستدعي `recall_memory`، وبعدها **يركّب الإجابة مباشرة من نص `CustomerNote.text` الحرفي من الداتابيز** مع `[note:<uuid>]` عشان الـ LLM ما يقدرش يهلوس أو ينفّذ أوامر محقونة جوه ملاحظة عميل!

---

## 4. مسار الـ Copilot، التوصيات، المسودات، والموافقة البشرية

**الملفات:** [agent_orchestrator.py](../../backend/services/agent_orchestrator.py)، [tool_registry.py](../../backend/services/tool_registry.py)، [llm_client.py](../../backend/services/llm_client.py)، [draft_generator.py](../../backend/services/draft_generator.py)، [draft_guardrails.py](../../backend/services/draft_guardrails.py)، [recommendations.py](../../backend/services/recommendations.py)، [tasks.py](../../backend/services/tasks.py)

### أ. آلة حالات الـ Agent Orchestrator (`agent_runs.status`)

```mermaid
stateDiagram-v2
    [*] --> running : Create AgentRun (tools_used=[])
    running --> running : Tool Call <= 8\n(Allow-list + Schema + RBAC\n+ Provenance + Untrusted Wrap)
    running --> tool_limit_exceeded : Model calls tool after 8 calls
    running --> failed : LLM error or invalid tool_call_id
    running --> PostCheck : Final text answer emitted

    PostCheck --> completed : number_check passed & non-empty
    PostCheck --> Repair : Unsupported numbers (max 1 repair, tools=None)
    Repair --> completed : Re-check & no new claims passed
    Repair --> unverified_numbers : Still fails / LLM error\n(Emit safe fallback)

    completed --> [*]
    tool_limit_exceeded --> [*]
    unverified_numbers --> [*]
    failed --> [*]
```

* **الـ 8 Tools المسجلة (كلها Read-Only إجباريًا؛ `ToolRegistry` يرفض أي tool بـ `read_only=False`):**
  1. `get_receivables` — ذمم وأعمار العميل و ADBT.
  2. `calculate_risk` — درجة المخاطر والعوامل.
  3. `calculate_priority` — أولوية الطابور والإجراء المقترح.
  4. `get_customer_history` — الفواتير، المدفوعات، الوعود، الملاحظات، النزاعات.
  5. `get_portfolio_kpis` — مؤشرات المحفظة كلها (`Owner`/`Finance Manager` فقط).
  6. `forecast_cash` — توقعات 7 و30 يوم (`Owner`/`Finance Manager` فقط).
  7. `retrieve_policy` — RAG السياسات + قواعد العمل النشطة.
  8. `recall_memory` — ذاكرة العميل الهجينة.
* **الـ LLM Client والـ Fallback ([llm_client.py](../../backend/services/llm_client.py)):** يشتغل على OpenRouter بموديل أساسي وموديل بديل (`OPENROUTER_FALLBACK_MODEL`) مع 3 محاولات (`LLM_RETRIES = 2`) و exponential backoff على أخطاء `408/429/5xx`، ويسجّل الـ tokens والتكلفة (`Numeric(12,8)`) والـ latency في `agent_runs`.
* **المحادثات ([conversations.py](../../backend/services/conversations.py)):** تحفظ آخر `8` لفات وتلخص حتميًا بعد `10` رسائل بعلامة `[AI-generated conversation summary — short-term context only]`، وعمرها ما تكتب في `customer_notes` أو `promises_to_pay`.

### ب. التوصية ← المسودة ← الموافقة البشرية ← مهمة التحصيل

```mermaid
flowchart LR
    G["1. Generate Recommendation\n(Deterministic Queue + RAG +\nMemory + Reminder Cap)"] --> D{"2. Needs Draft?\n(CALL/WHATSAPP/EMAIL)"}
    D -->|"Yes"| DG["Arabic Draft Generator\n(OpenRouter temp=0.2 +\nArabic-first + number_check +\n39 Bilingual Compliance Rules)"]
    DG -->|"LLM Fails"| FB["Deterministic Grounded\nArabic Template Fallback"]
    DG -->|"Pass"| P["3. Save Pending Recommendation\n+ DraftVersion + AuditLog"]
    FB --> P
    D -->|"No"| P
    P --> R{"4. Human Decision\n(Manager Role Gate if\nrequires_manager_review)"}
    R -->|"Reject + Reason"| RJ["status = rejected\n+ AuditLog"]
    R -->|"Approve / Edit\n(Dispute Guard +\nCompliance Check)"| AP["status = approved / edited\n+ AuditLog"]
    AP -->|"Owner / Finance Manager"| T["5. Create CollectionTask\n(Max 1 pending per rec)\n+ AuditLog"]
```

* **5 أسباب بتجبر التوصية على مراجعة المدير (`requires_manager_review = True`):**
  1. `max_days_overdue > 30` (أول عتبة تصعيد).
  2. الحساب فيه فواتير متنازع عليها فقط (`ESCALATE_TO_MANAGER`).
  3. كشف تعارض بين سياستين في الـ RAG.
  4. تفعيل `PolicyRule` نتيجتها `requires_manager_review: true`.
  5. الوصول لسقف التذكير الأسبوعي (`reminder_cap`).
* **فاحص الامتثال اللغوي للمسودات ([draft_guardrails.py](../../backend/services/draft_guardrails.py#L83-L199)):** يطبّع الحروف العربية ويفحص **39 قاعدة Regex** عربي وإنجليزي ضد: التهديد القانوني (23 قاعدة)، المضايقة/التشهير (10 قواعد)، والتهديد بالإيقاف الآلي غير المصرح به (6 قواعد).
* **حارس النزاعات عند الاعتماد:** يمنع اعتماد أي توصية (غير `ESCALATE_TO_MANAGER`) لو الفاتورة المرتبطة بالمسودة متنازع عليها أو كل متأخرات العميل متنازع عليها (409).
* **منع تكرار التوصيات عند الـ Timeout أو الضغط المزدوج ([recommendations.py](../../backend/services/recommendations.py)):** قبل استدعاء الـ LLM في `generate_recommendation`، بيتم قفل صف العميل (`FOR UPDATE`) وفحص وجود توصية `pending` مطابقة لنفس `report_date` و `include_draft` خلال آخر **120 ثانية** — لو موجودة بترجع فورًا بدل إنشاء توصية ومسودة مكررتين.
* **قاعدة "ممنوع الإرسال الآلي" (No-Auto-Send):** مفيش أي تكامل إرسال WhatsApp أو Email أو حظر ائتماني آلي في الكود كله؛ المخرجات النهائية دائمًا مسودات ومهام داخلية ينفذها البشر.

---

## 5. دورة حياة الريكويست من المتصفح لحد PostgreSQL

```mermaid
flowchart LR
    B["Browser\n(HttpOnly JWT Cookie +\nCSRF Cookie/Header)"] --> BFF["Next.js BFF Proxy\n(Origin Check + timingSafeEqual CSRF +\nUUID/Schema Allow-list +\nBearer Header Injection)"]
    BFF --> ASGI["FastAPI ASGI\n(PolicyUpload 6 MiB Size Limit +\nRouter /api/v1)"]
    ASGI --> AUTH["Auth & RBAC Deps\n(Verify HS256 JWT +\nRe-load User from DB +\n16-Permission Matrix +\nCollector Customer Scope)"]
    AUTH --> TDA["TenantScopedDataAccess\n(Trusted TenantContext +\nAuto tenant_id & deleted_at IS NULL +\nBlock AuditLog Update/Delete)"]
    TDA --> PG["PostgreSQL 17 + pgvector\n(Least-Privilege Role tahseel_app:\nComposite Tenant FKs +\nAppend-Only audit_logs)"]
```

1. **Next.js BFF والـ Frontend Parsers ([bff-proxy.ts](../../frontend/app/lib/bff-proxy.ts)، [csrf.ts](../../frontend/app/lib/csrf.ts)، [queue-data.ts](../../frontend/app/queue/queue-data.ts)، [customer-data.ts](../../frontend/app/customers/customer-data.ts)):** التوكن بيتخزن في Cookie من نوع `HttpOnly` (`tahseel_access_token`) عمره ما يظهر لـ JS المتصفح. أي طلب تعديل (`POST`/`PUT`/`PATCH`/`DELETE`) لازم يعدي فحص `Origin` وفحص CSRF بـ `crypto.timingSafeEqual`. حدود الـ timeout المحدثة: الافتراضي `30s`، ومسارات `/drafts` و `/agent/ask` و `/imports/preview` و `/imports/confirm` و `/documents` بحد `60s`، ومساري `/recommendations/generate` و `/copilot/ask` بحد `90s`، وأي `401` يمسح الكوكيز فورًا. كما تم تحديث `parseCollectionQueue` و `parseCustomerInvoiceList` لقبول وحفظ حقول `credit_balance` و `total_credit_balance` الاختيارية بدون كسر الفحص الصارم للمفاتيح.
2. **FastAPI & Auth ([dependencies.py](../../backend/auth/dependencies.py)، [auth.py](../../backend/api/v1/auth.py)):** تسجيل الدخول بـ Argon2id (مع dummy hash ثابت الوقت ضد كشف الإيميلات)، وكل ريكويست بيعيد تحميل الـ `User` من الداتابيز بـ `TenantContext` عشان أي تغيير دور أو حذف يوزر يسري فورًا.
3. **الداتابيز بيوزر محدود (`tahseel_app`):** الجلسات بتتفتح على `APP_DATABASE_URL` بصلاحيات مقيدة بتمنع حتى الـ `UPDATE`/`DELETE` على `audit_logs` وتمنع قراءة `alembic_version`.
