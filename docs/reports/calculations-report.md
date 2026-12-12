# تقرير الحسابات والمعادلات — Tahseel-Copilot

> [!NOTE]
> كل المعادلات والثوابت والحدود اللي تحت دي **مراجعة 100% من الكود الفعلي** في `backend/` ومحدّثة بعد مراجعة الـ Edge Cases وتطبيق الإصلاحات ومزامنة ملفات `docs/audit/` مع الكود.

---

## 1. محرك الذمم والأعمار والمؤشرات المالية (Receivables & Aging Engine)

**الملفات الأساسية:** [receivables.py](../../backend/core/receivables.py)، [financial_loader.py](../../backend/services/financial_loader.py)، [schemas.py](../../backend/api/v1/schemas.py)

### قواعد الفلترة الزمنية والتوقيت والدقة (As-Of, Timezone & Decimal)
* **الساعة الافتراضية وتوقيت الشركة:** الإعداد `TenantSettingsSchema.timezone` (الافتراضي `"UTC"` للحفاظ على التوافق التام مع D62، وقابل للتضبيط لأي IANA timezone مثل `"Africa/Cairo"`) بيتحكم في `tenant_today(settings)` كساعة افتراضية لكل الـ endpoints لما ما يتبعتش `report_date`. كمان دالة `to_calendar_date(dt, tz_name)` بتطبّع كل الـ `datetime` ذات التوقيت (aware) قبل استخراج التاريخ عشان ما يحصلش ترحيل يوم بين 12 بالليل و2–3 الفجر بتوقيت القاهرة أو استبعاد سجلات حديثة بالغلط.
* **شروط الفترة:** لازم `period_start <= period_end` وكمان `period_start <= report_date <= period_end`.
* **الفلترة الزمنية (Point-in-Time):**
  * الفواتير المؤهلة فقط هي اللي `invoice_date <= report_date`.
  * المدفوعات المؤهلة فقط هي اللي `payment_date <= report_date` (ومرتبطة بفاتورة تاريخها `<= report_date`).
  * لو فيه دفعة مش مربوطة بفاتورة موجودة أو عميلها مختلف، [financial_loader.py](../../backend/services/financial_loader.py#L201-L214) بيرمي `FinancialDataIntegrityError` فورًا.
* **الفواتير الملغية والمرتجعات (`cancelled` / Credit Notes):** حسب نطاق الـ MVP (D45 / D52 / PRD §10.2)، الحالات المسموحة هي `open`, `paid`, `disputed` فقط والمبالغ لازم تكون `> 0`؛ أي صف ملغي أو إشعار دائن سالب في الاستيراد بيتـرفض بخطأ صريح ومستحيل يدخل `total_outstanding` أو `credit_sales`. وكمان لو فاتورة مستوردة بحالة `paid` بدون مدفوعات تغطيها، الـ preview بيطلّع تحذير واضح للمستخدم إن الأرصدة بتتحسب من دفتر المدفوعات.
* **دقة الأرقام:** كل الحسابات بتتم بـ `Decimal` في بايثون (دقة 28 رقم افتراضيًا بدون تقريب داخلي في المحرك)، وبتتبعّت في الـ JSON كـ `DecimalString` (`format(value, "f")`) بدون scientific notation. المبالغ المدخلة لازم تكون `> 0` وبحد أقصى خانتين عشريتين (`Numeric(14, 2)`).

### حسابات كل فاتورة (Per-Invoice)
* **إجمالي المدفوع:**
  $$\text{paid\_amount} = \sum \text{eligible\_payments.amount}$$
* **الرصيد المتبقي (Balance):**
  $$\text{balance} = \max(\text{invoice.amount} - \text{paid\_amount},\ 0)$$
  *(ملاحظة مهمة: حتى لو `status == "paid"`، المحرك بيحسب الرصيد فعليًا من دفتر المدفوعات، مش من النص!)*
* **الرصيد الدائن (Overpayment / Credit Balance):**
  $$\text{credit\_balance} = \max(\text{paid\_amount} - \text{invoice.amount},\ 0)$$
* **أيام التأخير (`days_overdue`):**
  * لو `due_date < report_date`: تكون `(report_date - due_date).days` (دايمًا ≥ 1).
  * لو `due_date >= report_date` (بما فيها المستحقة اليوم): تكون `None`.
  * في endpoints فواتير العميل ([customer_financials.py](../../backend/api/v1/customer_financials.py#L113-L117)) بتتعرَض `None` لو `balance <= 0`.

### شرائح أعمار الديون (Aging Buckets)
بتدخلها فقط الفواتير اللي `balance > 0`، والحدود الافتراضية شاملة الطرفين (Inclusive):

| الشريحة (Bucket) | الشرط |
|---|---|
| `Current` | `days_overdue is None` (يعني `due_date >= report_date`) |
| `1-30` | `1 <= days_overdue <= 30` |
| `31-60` | `31 <= days_overdue <= 60` |
| `61-90` | `61 <= days_overdue <= 90` |
| `Over 90` | `days_overdue >= 91` |

### التعامل مع الفواتير المتنازع عليها (Disputed) والإجماليات
* الفواتير المتنازع عليها (`status == "disputed"`) **بتدخل** في `total_outstanding` و `overdue_amount` و `overdue_ratio` وشرائح الـ Aging، لكن في نفس الوقت بتتحسب كـ subset منفصل في:
  * `disputed_outstanding`
  * `aging.disputed_subtotal[bucket]`
* **نسبة المتأخرات:**
  $$\text{overdue\_ratio} = \frac{\text{overdue\_amount}}{\text{total\_outstanding}} \quad (\text{أو } \text{None} \text{ لو } \text{total\_outstanding} = 0)$$

### مؤشر ADBT (متوسط أيام التأخير بعد الاستحقاق)
المشروع بيعتمد **ADBT** كمؤشر رئيسي لكفاءة التحصيل (ومفيش CEI في الكود طبقًا لقرار التصميم في [Tahseel_AI_Decision_Log.md](../../docs/governance/Tahseel_AI_Decision_Log.md#L330)).
* بنحدد `final_settlement_date` كأول تاريخ يوصل فيه مجموع مدفوعات الفاتورة التراكمي إلى `>= invoice.amount`.
* بتدخل في الحساب الفواتير اللي اتسدّت بالكامل خلال `[period_start, report_date]` (بما فيها المتنازع عليها لو اتسدت):
  $$\text{ADBT} = \frac{1}{|S|} \sum_{i \in S} (\text{final\_settlement\_date}_i - \text{due\_date}_i).\text{days}$$
  *(مش بيتعملها clamp لصفر؛ يعني الدفع المبكر بيدخل بالسالب ويحسّن المتوسط).*

### مؤشر DSO (أيام المبيعات المعلّقة)
* `days_in_period = (report_date - period_start).days + 1` (شامل البداية والنهاية).
* `credit_sales`: مجموع مبالغ الفواتير (`invoice.amount`) اللي تاريخ إصدارها بين `period_start` و `report_date`.
* `closing_ar = total_outstanding` عند `report_date`.
* `opening_ar`: لو متاح بيتحسب بالظبط عند `period_start - 1 day` عبر `calculate_opening_ar` في [financial_loader.py](../../backend/services/financial_loader.py#L392-L413)، ولو متمرّر `None` بيتفترض `0` مع flag اسمه `opening_ar_assumed = True`.
* المعادلة:
  $$\text{average\_ar} = \frac{\text{opening\_ar} + \text{closing\_ar}}{2}$$
  $$\text{DSO} = \begin{cases} \left(\dfrac{\text{average\_ar}}{\text{credit\_sales}}\right) \times \text{days\_in\_period} & \text{if } \text{credit\_sales} \neq 0 \\ \text{None} & \text{if } \text{credit\_sales} = 0 \end{cases}$$

---

## 2. اشتقاق حالة وعود السداد (Promise-to-Pay Status Derivation)

**الملفات:** [financial_loader.py](../../backend/services/financial_loader.py#L104-L280)، [customer_memory.py](../../backend/services/customer_memory.py#L140-L360)

الحالة بتُشتق ديناميكيًا عند أي تاريخ مرجعي (`reference_date`) عبر الدالة الموحّدة `derive_invoice_promises_as_of(...)` المستخدمة في `financial_loader` و `customer_memory` و `domain_tools`:
* **منع احتساب الدفعة مرتين (Sequential Payment Consumption):** لما يكون فيه أكتر من وعد على نفس الفاتورة (مثلًا وعد جزئي اتسدد في نفس اليوم واتعمل وعد جديد للباقي، أو وعد اتكسر بدفعة جزئية وتبعه وعد مستورد بأثر رجعي)، الدالة بترتب الوعود زمنيًا وتخصم المبالغ المستهلكة من كل دفعة بالتتابع، بحيث مستحيل نفس الدفعة تتحسب `kept` لوعدين (وإذا زاد مبلغ الدفعة عن الوعد الأول، الفائض فقط يغطي الوعد التاني).
* **فترة السماح (`promise_grace_days`):** من إعدادات الشركة، الافتراضي **`2` يوم** ([schemas.py](../../backend/configuration/schemas.py#L77)).
* **الموعد النهائي:** `deadline = promise_date + timedelta(days=grace_days)`.
* **نافذة المدفوعات المحتسبة للوعد:**
  * الحد الأدنى (`min_payment_date`): لو `to_calendar_date(created_at, tz_name) <= promise_date` يبقى المدفوعات من تاريخ إنشاء الوعد فقط؛ ولو وعد بأثر رجعي/مستورد (`created_date > promise_date`) يرجع لتاريخ الفاتورة `invoice_date`.
  * الحد الأقصى (`max_payment_date`): `min(deadline, reference_date)`.
* **القرار:** نجمع الرصيد المتاح غير المستهلك من المدفوعات المؤهلة على الفاتورة بالترتيب الزمني:
  1. **`kept`**: أول دفعة توصّل المجموع التراكمي إلى `>= promised_amount` ← وتاريخ الحل هو `payment.payment_date`.
  2. **`pending`**: المجموع أقل من المبلغ الموعود و `reference_date <= deadline` ← تاريخ الحل `None`.
  3. **`broken`**: المجموع أقل من المبلغ الموعود و `reference_date > deadline` ← تاريخ الحل هو `deadline`.

---

## 3. محرك درجة المخاطر (Risk Score Engine)

**الملفات:** [risk.py](../../backend/core/risk.py)، [services/risk.py](../../backend/services/risk.py)، [api/v1/risk.py](../../backend/api/v1/risk.py)

الدرجة النهائية رقم صحيح من **0 إلى 100** مقسّمة على **4 عوامل** (مجموع أوزانهم لازم يساوي `100` بالظبط في إعدادات الشركة)، على نافذة تاريخية مدتها سنة كاملة (`history_start = report_date - 1 year`):

| العامل (Factor) | الوزن الافتراضي ($w$) | السقف الافتراضي ($c$) | المعادلة والمنطق |
|---|---:|---:|---|
| 1. `days_overdue` | **30** | **60 يوم** | أقصى `days_overdue` بين الفواتير المفتوحة **غير المتنازع عليها** ($d_{\max}$): $w_0 \cdot \min(d_{\max}/c_0,\ 1)$ |
| 2. `historical_delay` | **25** | **45 يوم** | متوسط تأخير الفواتير المسددة في آخر سنة ($\bar{d}_{\text{hist}}$، مع تصفير الدفع المبكر). لو عدد الفواتير المسددة `< min_history_invoices` (الافتراضي **3**) تُطبّق نسبة نقص التاريخ (`insufficient_history_ratio = 0.4` ← 10 نقاط افتراضيًا). غير كده: $w_1 \cdot \min(\bar{d}_{\text{hist}}/c_1,\ 1)$ |
| 3. `broken_promises` | **25** | **3 وعود** | عدد الوعود اللي حالتها `broken` واتحسمت (`resolved_date`) خلال آخر سنة (وبعد `promise_date + grace_days`): $w_2 \cdot \min(\text{count}/c_2,\ 1)$ |
| 4. `recent_behavior` | **20** | **30 يوم** | متوسط تأخير الفواتير المسددة في آخر **90 يوم** ($\bar{d}_{\text{recent}}$):<br>• لو مفيش تسويات في آخر 90 يوم **وعنده** فاتورة متأخرة غير متنازع عليها ← ياخد **الوزن كامل (20)**.<br>• لو مفيش تسويات ومفيش متأخرات ← **0**.<br>• لو فيه تسويات: $\text{decline} = \max(\bar{d}_{\text{recent}} - \bar{d}_{\text{hist}},\ 0)$ ← $w_3 \cdot \min(\text{decline}/c_3,\ 1)$ (التحسن بياخد 0). |

### التقريب وتصنيف المستويات
* كل عامل بيتقرب لأقرب رقم صحيح (`ROUND_HALF_UP`) ومحصور بين `[0, weight]`، ثم:
  $$\text{score} = \sum_{k=0}^{3} \text{points}_k \in [0, 100]$$
* **مستويات الخطر (`level`):**
  * `0 – 30`: **`LOW`**
  * `31 – 60`: **`MEDIUM`**
  * `61 – 80`: **`HIGH`**
  * `81 – 100`: **`CRITICAL`**
* في `GET /customers/{id}/risk`: لو فيه سجل محفوظ وما اتطلبش `live=true` ولا `report_date` بيرجع آخر سجل محفوظ (`is_live=false`)، وغير كده بيحسبه لايف (`is_live=true`).

---

## 4. محرك الأولوية وطابور التحصيل (Priority & Collection Queue)

**الملفات:** [priority.py](../../backend/core/priority.py)، [services/priority.py](../../backend/services/priority.py)، [collection.py](../../backend/api/v1/collection.py)

* **شروط دخول الطابور:** العميل يدخل الطابور **فقط** لو عنده فاتورة واحدة على الأقل **غير متنازع عليها** و `balance > 0` و `days_overdue > 0`. (الفواتير المتنازع عليها مستبعدة تمامًا من `overdue_exposure` و `max_days_overdue` ومن حسابات الاستعجال).
* **نطاق الرؤية (Collector Scope):** الـ `COLLECTOR` بيشوف عملاءه المسندين له فقط، وبالتالي التطبيع (`highest_raw`) بيتعمل بالنسبة لمحفظته هو.

### مُضاعف الاستعجال (`urgency_multiplier`)
بيتحسب **أكبر مُضاعف** بين الشروط المتحققة (`max` مش ضرب!) مع الاحتفاظ بكل الأسباب في `urgency_reasons`:

| شرط الاستعجال (`UrgencyReason`) | المُضاعف الافتراضي | النافذة / الشرط الدقيق |
|---|---:|---|
| `broken_promise_recent` | **`2.0`** | وعد مكسور غير متنازع عليه اتحسم خلال آخر **7 أيام** (`report_date - 7d .. report_date`). |
| `escalation_trigger_crossed` | **`2.0`** | فاتورة متأخرة عدّت أي عتبة تصعيد `(30, 60, 90)` خلال آخر **7 أيام**. |
| `promise_due_soon` | **`1.5`** | وعد `pending` غير متنازع عليه ميعاده خلال الـ **3 أيام** الجاية (`report_date < promise_date <= report_date + 3d`). |
| `follow_up_overdue` | **`1.5`** | مفيش آخر تواصل، أو عدى أكتر من **7 أيام** (`follow_up_interval_days`) من `last_contact_date` (أحدث ملاحظة عميل أو توصية `EMAIL`/`WHATSAPP` معتمدة ولها مسودة). |
| `default` | **`1.0`** | لو ولا شرط من الأربعة اتحقق. |

### معادلة الأولوية والترتيب
$$\text{raw\_priority} = \text{Decimal}(\text{risk\_score}) \times \text{overdue\_exposure} \times \text{urgency\_multiplier}$$
$$\text{priority} = \begin{cases} 100 & \text{if } \max(\text{raw\_priority}) = 0 \\ \text{int}\!\left(\text{round}\!\left(\dfrac{100 \times \text{raw\_priority}}{\max(\text{raw\_priority})}\right)\right) & \text{otherwise} \end{cases}$$
*(الترتيب: `priority` تنازلي ← `raw_priority` تنازلي ← اسم العميل تصاعدي ← `customer_id` تصاعدي).*

### الإجراء المقترح (`suggested_action`) ومراجعة المدير
بيُختار بالترتيب الصارم ده (أول شرط يتحقق يكسب):
1. `tier == "strategic"` ← **`TALK_TO_SALES_REP`**
2. `risk_level == "CRITICAL"` أو `max_days_overdue >= 90` (آخر عتبة تصعيد) ← **`ESCALATE_TO_MANAGER`**
3. فيه وعد `pending` داخل فترة السماح (`promise_date + grace_days >= report_date`) ← **`WAIT`**
4. القناة المفضلة للعميل (`call` / `whatsapp` / `email`) ← **`CALL` / `WHATSAPP` / `EMAIL`**
5. `max_days_overdue <= 7` و `risk_level` هو `LOW` أو `MEDIUM` ← **`WHATSAPP`**
6. الافتراضي ← **`CALL`**

* **`requires_manager_review`:** بيبقى `True` لو `max_days_overdue > escalation_trigger_days[0]` (يعني **أكتر من 30 يوم** افتراضيًا)، بغض النظر عن كون العميل `strategic`.

---

## 5. محرك توقعات التدفق النقدي (7 و30 يوم) والـ Backtest

**الملفات:** [forecast.py](../../backend/core/forecast.py)، [api/v1/forecast.py](../../backend/api/v1/forecast.py)، [run_forecast_backtest.py](../../backend/scripts/run_forecast_backtest.py)

* **النافذة:** `window_days` إما **`7`** أو **`30`** يوم (`[as_of + 1d, as_of + window_days]`).
* **استبعاد المتنازع عليه:** الفواتير الـ `disputed` مستبعدة تمامًا وبتتجمع في `excluded_disputed_amount`.
* **فترة الثقة 90% بمعادلة Wilson (`z = 1.645` بدقة 50 خانة Decimal):**
  لكل احتمال تحصيل من $s$ نجاحات وسط $n$ حالة ($p = s/n$):
  $$\text{denom} = 1 + \frac{z^2}{n}, \quad \text{center} = \frac{p + \frac{z^2}{2n}}{\text{denom}}, \quad \text{hw} = \frac{z\sqrt{\frac{p(1-p)}{n} + \frac{z^2}{4n^2}}}{\text{denom}}$$
  $$\text{low} = \max(0,\ \text{center} - \text{hw}), \quad \text{point} = p, \quad \text{high} = \min(1,\ \text{center} + \text{hw})$$

### تدرج تقدير احتمال سداد كل فاتورة (3-Tier Fallback)
لكل فاتورة مفتوحة (عمرها النسبي `elapsed = as_of - target.due_date`) بنرجع لتاريخ آخر **365 يوم** ونشوف الفواتير التاريخية اللي كانت لسه مفتوحة عند نفس العمر النسبي، ونسبة اللي اتسدت بالكامل خلال `window_days`:
1. **المستوى 1 (تاريخ العميل نفسه):** يحتاج ≥ **5** فواتير مؤهلة.
2. **المستوى 2 (تاريخ الشركة كلها):** يحتاج ≥ **20** فاتورة مؤهلة.
3. **المستوى 3 (Over-90 Cohort Fallback):** لو المستويين الأول والتاني فشلوا والفاتورة متأخرة ≥ **91 يوم**، بيحسب على شريحة فواتير الشركة عند عمر ثابت `due_date + 91d` (حد أدنى **20** فاتورة) — وده بيجبر مستوى الثقة النهائي يبقى **`low`**.
4. لو التلاتة فشلوا: المبلغ بيدخل في `unforecasted_amount`، وطبقًا لقاعدة **All-or-Nothing**، لو `unforecasted_amount > 0` الأفق كله بيرجع `availability = "unavailable"` (`reason = "insufficient_history"`).

### دمج وعود السداد (Promise Tranches)
* بنحسب احتمال الوفاء بالوعد (`kept / (kept + broken)` في آخر 365 يوم: حد أدنى 5 للعميل أو 20 للشركة).
* الوعود الـ `pending` المربوطة بالفاتورة بتتخصم من `remaining_balance` بالترتيب:
  * الوعود اللي ميعادها داخل النافذة (`window_start .. window_end`) بتتضرب في احتمال الوفاء بالوعد (أو احتمال الفاتورة لو مفيش تاريخ وعود كافي).
  * الرصيد المتبقي غير الموعود (`unpromised_balance`) بيتضرب في احتمال الفاتورة.
* **مستوى الثقة (`confidence`):**
  * عرض النطاق: $\text{width} = \dfrac{\text{high\_total} - \text{low\_total}}{\text{non\_disputed\_open\_balance}}$
  * **`high`**: أقل عدد أدلة (`smallest_evidence_count`) ≥ 30 و `width <= 0.25`.
  * **`medium`**: أقل عدد أدلة ≥ 10 و `width <= 0.50`.
  * **`low`**: غير كده (أو لو استُخدم الـ Over-90 cohort fallback).

### تقييم الـ Backtest ([run_forecast_backtest.py](../../backend/scripts/run_forecast_backtest.py))
* بيعمل تقسيم زمني **70% تدريب / 30% تقييم**، بدون وعود (`promises=()`) لمنع تسريب المستقبل، ويمشي بنقاط أصل متحركة كل **30 يوم** لأفق 7 و30 يوم، ويقيس الكاش الفعلي (مسقوف برصيد الفاتورة عند نقطة الأصل) بـ 3 مقاييس:
  $$\text{MAE} = \frac{1}{M}\sum_{t=1}^{M}|\hat{y}_t - y_t|, \quad \text{WAPE} = \frac{\sum |\hat{y}_t - y_t|}{\sum y_t}, \quad \text{Coverage} = \frac{1}{M}\sum_{t=1}^{M}\mathbf{1}[\text{low}_t \le y_t \le \text{high}_t]$$

---

## 6. تقارير الداشبورد وملخص العميل

| الـ Endpoint | الملف | إيه اللي بيحسبه وبيجمّعه؟ |
|---|---|---|
| `GET /api/v1/dashboard/executive` | [dashboard.py](../../backend/api/v1/dashboard.py) | • `kpis`: `total_receivables`, `overdue_receivables`, `overdue_ratio`, `disputed_outstanding`, `adbt_days`, `dso` (بـ `opening_ar` فعلي مش مفترض)، `high_risk_exposure` (`HIGH + CRITICAL`).<br>• `risk_distribution`: عدد العملاء + إجمالي الرصيد المفتوح لكل مستوى خطر.<br>• `aging`: الـ 5 شرائح بالإجمالي والمتنازع عليه.<br>• `top_accounts`: أعلى **5** عملاء متأخرين (شامل المتنازع عليه مع عرضه منفصلًا).<br>• `expected_cash`: توقع 7 و30 يوم (الإتاحة المجمّعة `available` لو أي واحد فيهم متاح — `OR`). |
| `GET /api/v1/receivables/health-report` | [health_report.py](../../backend/services/health_report.py) | • `total_outstanding`, `overdue_outstanding`, `disputed_subtotal`.<br>• `aging` شامل `account_count` و `invoice_count` لكل شريحة.<br>• `risk_distribution` (أعداد العملاء فقط).<br>• `top_accounts`: أعلى **20** عميل من `calculate_collection_queue` حسب الأولوية (غير متنازع عليه).<br>• `expected_cash` لـ 7 و30 يوم. |
| `GET /api/v1/customers/{id}/invoices` & `/payments` & `/risk` & `/promises` | [customer_financials.py](../../backend/api/v1/customer_financials.py) | • إجمالي الرصيد والمتأخر والمتنازع عليه وعدد الفواتير المتنازع عليها المفتوحة + **`total_credit_balance`** و **`credit_balance`** لكل فاتورة (للعرض فقط بدون خصم من `total_outstanding` طبقًا لـ D45)، كما يظهر `credit_balance` أيضًا في عناصر `GET /api/v1/collection/queue`.<br>• المدفوعات مقطوعة عند `report_date` ومرتبة تنازليًا.<br>• الـ Risk محفوظ أو لايف، والوعود مشتقة ديناميكيًا عند `report_date` بدون تكرار احتساب الدفعات. |
| **أدوات الوكيل (`get_portfolio_kpis` و `get_customer_history`)** | [domain_tools.py](../../backend/services/domain_tools.py) | • `get_portfolio_kpis` يحسب الآن `opening_ar` الفعلي (`opening_ar_assumed=False`) ليتطابق DSO الوكيل مع الداشبورد.<br>• `get_customer_history` يستخدم `derive_invoice_promises_as_of` بنفس منطق `financial_loader`. |
| **سقف التذكير (Reminder Cap)** | [draft_guardrails.py](../../backend/services/draft_guardrails.py#L237-L293) | يعدّ التوصيات اللي حالتها `approved` أو `edited` وإجراءها تواصل (`WHATSAPP`/`EMAIL`/`CALL`) خلال نافذة `period_days` (افتراضي 7 أيام). لو `recent_count >= cap` يمنع المسودة إلا بتجاوز من Manager/Owner. |

---

## 7. فحص صحة الأرقام في مخرجات الذكاء الاصطناعي (`number_check.py`)

**الملف:** [number_check.py](../../backend/services/number_check.py)

ده محرك **حتمي 100%** (بدون LLM، بدون تقريب، بدون هامش خطأ، بدون تحويل وحدات) بيشتغل على كل إجابة للـ Copilot وكل مسودة رسالة:
1. **تجميع المصدر الموثوق (`provenance_from_result`):** ياخد القيم فقط من مخرجات الـ Tools الناجحة والمتحققة ضد الـ schema في نفس الـ run (بمؤشرات RFC-6901 JSON Pointer) — عمره ما ياخد أرقام من كلام المستخدم أو التاريخ.
2. **استخراج كل القيم من نص الـ LLM بالترتيب:**
   * تجاهل ترقيم قوائم Markdown (`1.` / `2)`) فقط.
   * التواريخ ISO (`YYYY-MM-DD`) كوحدة كاملة، والتواريخ غير الـ ISO تترفض فورًا (`invalid_date`).
   * المعرّفات (`UUID`، `INV-2024-001`، `SD-003`) كوحدة غير قابلة للتقسيم (أرقامها ما تثبتش مبالغ).
   * كلمات الأرقام بالإنجليزي والعربي (`five`, `ألف`, `خمسة` — ما عدا عبارات المجاملة زي `ألف شكر`) تترفض (`ambiguous_format`).
   * الأرقام والنسب المئوية مع توحيد أسماء الوحدات (`EGP`/`LE`/`ج.م`/`جنيه` ← `egp`، `day`/`يوم`/`أيام` ← `days`)، ورفض الأرقام الهندية (`٠-٩`) والصيغ الملتبسة (`1.234,56`).
3. **المطابقة الصارمة (`post_check`):** لازم تطابق `Decimal` تام + تطابق `unit` تام.
4. **محاولة إصلاح واحدة فقط (Single Repair):** لو الفحص فشل، الـ orchestrator أو مولّد المسودات بيعمل محاولة إصلاح واحدة بس (`tools=None`) مع التأكد إن الإصلاح ما اخترعش أرقام جديدة (`_repair_added_claims`). لو فشلت تاني ← **Fail Closed** (الـ Copilot يرجّع رسالة آمنة `unverified_numbers`، والمسودة تفشل بـ 502).

---

## 8. حالة التطابق مع `docs/audit/*.md` وإصلاحات الـ Edge Cases (تم الإغلاق)

> [!TIP]
> تم إغلاق جميع الفروقات التسعة بين الكود وملفات [dashboard_calculations_audit.md](../../docs/audit/dashboard_calculations_audit.md)، [collection_queue_calculations_audit.md](../../docs/audit/collection_queue_calculations_audit.md)، و [customer_profile_calculations_audit.md](../../docs/audit/customer_profile_calculations_audit.md)، كما تم التحقق من إصلاحات الـ edge cases باختبارات آلية في [test_calculation_edge_cases.py](../../backend/tests/test_calculation_edge_cases.py):

1. **التوقيت (`utc_today()` / `tenant_today()` / `to_calendar_date()`):** تم إضافة `timezone` اختياري في `TenantSettingsSchema` (افتراضي `"UTC"`، يدعم `"Africa/Cairo"`) وتطبيع كل التواريخ ذات الـ tzinfo قبل `.date()`.
2. **الفواتير الملغية والمرتجعات و `status="paid"` بدون دفعة:** الحالات الملغية والمبالغ السالبة مرفوضة صراحةً (D45/D52)، مع إضافة تحذير صريح في معاينة الاستيراد لو فاتورة `paid` بدون مدفوعات تغطيها.
3. **تعدد الوعود على نفس الفاتورة:** تم توحيد الاشتقاق عبر `derive_invoice_promises_as_of` لمنع احتساب نفس الدفعة مرتين، وإصلاح `domain_tools.get_customer_history` ليمرّر `promise_created_date` و `invoice_date`.
4. **الرصيد الدائن (`credit_balance`):** أصبح ظاهرًا للعرض فقط (بدون خصم من `total_outstanding`) في `CustomerInvoiceResponse`، `CustomerInvoiceListResponse.total_credit_balance`، و `CollectionQueueItemResponse.credit_balance`.
5. **تطابق DSO للـ Agent:** تم إصلاح `domain_tools.get_portfolio_kpis` ليحسب `opening_ar` الفعلي (`opening_ar_assumed=False`) مطابقًا للداشبورد.
6. **تزامن `docs/audit/*.md`:** جميع ملفات التدقيق الثلاثة أصبحت متطابقة بالكامل مع الكود الفعلي.
