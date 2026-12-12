# تقرير هندسة الفرونت إند (Frontend Architecture Report) — تحصيل

> [!NOTE]
> **ملخص تنفيذي:**
> الفرونت إند مبني بـ **Next.js 16.4.6 (App Router) + React 19.3.1 + TypeScript 5.9.3** بنمط معماري أمني متقدم **BFF (Backend-for-Frontend)** يمنع تماماً وصول توكنات الـ JWT إلى JavaScript المتصفح، مع دعم أصيل ثنائي اللغة (العربية RTL والإنجليزية LTR) ونظام تصميم موحد **Ledger Executive** ([DESIGN.md](../../DESIGN.md)).

---

## 1. البنية المعمارية والتقنيات المعتمدة

| العنصر | القيمة الفعلية في المشروع | المرجع |
|---|---|---|
| **الإطار واللغة** | Next.js `16.4.6` · React `19.3.1` · TypeScript `5.9.3` · Node `>=24.15.0` | [package.json](../../frontend/package.json) |
| **طبقة BFF الأمنية** | **33 مسار Route Handler** تحت `frontend/app/bff/` + `/api/health` | [bff-proxy.ts](../../frontend/app/lib/bff-proxy.ts)، [csrf.ts](../../frontend/app/lib/csrf.ts) |
| **الشاشات (`App Router`)** | **11 صفحة** (تسجيل الدخول + 9 شاشات تشغيلية وإدارية + مسار recall القديم) | `frontend/app/**/page.tsx` |
| **التدويل (`i18n`)** | نظام ثنائي اللغة مخصص بالكامل (`ar` RTL / `en` LTR) بأكثر من **1,120 مفتاحاً لكل لغة** (`2,258` سطراً) + صيغ جمع عربية سليمة | [dictionaries.ts](../../frontend/app/i18n/dictionaries.ts)، [plurals.ts](../../frontend/app/components/ui/plurals.ts) |
| **التصميم والخطوط** | **Ledger Executive** (`IBM Plex Sans Arabic` + `Inter`) · CSS مخصص (`6,164` سطراً) بخصائص منطقية 100% | [layout.tsx](../../frontend/app/layout.tsx)، [globals.css](../../frontend/app/globals.css) |
| **الاختبارات والجودة** | **50 ملف اختبار Vitest (`387` اختباراً ناجحاً)** + ESLint 9 + `tsc --noEmit` + اختبار آلي للـ RTL CSS | [globals.css.test.ts](../../frontend/app/globals.css.test.ts) |

```mermaid
flowchart LR
    Browser["المتصفح (React 19 Client UI)"] -->|"HttpOnly Session Cookie + X-CSRF-Token"| BFF["Next.js BFF (33 Route Handlers)"]
    BFF -->|"Origin Check + CSRF Validation"| Guard["origins.ts + csrf.ts"]
    Guard -->|"Authorization: Bearer JWT (Server-to-Server)"| API["FastAPI Backend (:8000)"]
```

---

## 2. أمن الفرونت إند (BFF Security Pattern)

- **لا يوجد `localStorage` للـ JWT**: يتم تخزين التوكن في Cookie من نوع **`HttpOnly; SameSite=Lax`** عبر `/bff/auth/login` ولا يراه كود المتصفح نهائياً (حماية قوية ضد XSS Token Theft).
- **حماية CSRF مزدوجة**: كل طلب كتابي (`POST`/`PATCH`/`DELETE`) يتحقق من تطابق `X-CSRF-Token` مع الكوكي ومن سماح الـ `Origin` في [origins.ts](../../frontend/app/lib/origins.ts) (`ALLOWED_ORIGINS`).
- **إدارة انتهاء الجلسة**: [auth-provider.tsx](../../frontend/app/components/auth-provider.tsx) يدعم `preserveOnUnauthorized` حتى لا يفقد المستخدم نصه المكتوب في شات المساعد أو النماذج عند انتهاء الجلسة، ويعرض شريط تنبيه لفتح تسجيل الدخول في تبويب جديد.

---

## 3. خريطة الشاشات وحالة المراجعة والتطوير

| # | المسار | الشاشة | حالة المراجعة والتحديث (Ledger Executive) |
|---|---|---|---|
| 1 | `/` | تسجيل الدخول | ✅ مُراجع ومحدّث (مع إخفاء `Tenant ID` الاختياري داخل `<details>`) |
| 2 | `/dashboard` | لوحة المعلومات التنفيذية وتقرير الصحة | ✅ مُراجع ومحدّث (أرقام متطابقة 100% + `ⓘ` + زر «بدء التحصيل اليومي») |
| 3 | `/queue` | قائمة التحصيل (الأولوية · التوصيات · المهام) | ✅ مُراجع ومحدّث (تبويبات `.le-tabs` + شارة `✦ AI` + ربط `?tab=ai` و `?tab=tasks`) |
| 4 | `/customers` | دليل العملاء | ✅ مُراجع ومحدّث (KPIs + فلاتر + جدول مالي ثري + إزالة رابط `recall` المشتت) |
| 5 | `/customers/[customerId]` | ملف العميل (Command Center — 4 تبويبات) | ✅ مُراجع ومحدّث بالكامل (تحليلات بيانية + فواتير + خط زمني + شات Sticky + تحويل التوصية لمهمة) |
| 6 | `/disputed-invoices` | الفواتير محل النزاع | ⏳ مضاف لها السطر التعريفي — بانتظار المراجعة البصرية شاشة بشاشة |
| 7 | `/import` | استيراد المستحقات | ⏳ مضاف لها السطر التعريفي — بانتظار المراجعة البصرية شاشة بشاشة |
| 8 | `/policies` | السياسات والقواعد | ⏳ مضاف لها السطر التعريفي — بانتظار المراجعة البصرية شاشة بشاشة |
| 9 | `/settings` | الإعدادات والمستخدمون | ⏳ مضاف لها السطر التعريفي — بانتظار المراجعة البصرية شاشة بشاشة |
| 10 | `/audit` | سجل التدقيق | ⏳ مضاف لها السطر التعريفي — بانتظار المراجعة البصرية شاشة بشاشة |
| — | `/customers/recall` | ذاكرة العملاء القديمة | ♻️ مسار قديم (مُدمج بالكامل داخل شات ملف العميل؛ يمكن الإبقاء على Redirect له أو حذفه لاحقاً) |

---

## 4. نقاط القوة مقابل الفجوات والتحسينات المطلوبة

| الجانب | نقاط القوة الحالية ✅ | فجوات وتوصيات للتحسين ⚠️ |
|---|---|---|
| **التصميم والـ RTL** | 100% خصائص CSS منطقية (`margin-inline`, `border-inline-start`...) مفحوصة آلياً، أرقام `tabular-nums`، و `InfoTip` لا يُقصّ داخل الجداول. | ملف [globals.css](../../frontend/app/globals.css) وصل إلى **`6,164` سطراً** في ملف واحد؛ تقسيمه لاحقاً لوحدات CSS (Tokens / Shell / Tables / Modals / Pages) سيسهّل الصيانة بشكل كبير. |
| **هيكلة المكوّنات** | مكونات UI مشتركة نظيفة (`StatusBadge`, `InfoTip`, `icons`, `plurals`) بدون مكتبات ثقيلة خارجية (`0` مكتبات UI ضخمة). | ملف [customers/[customerId]/page.tsx](../../frontend/app/customers/%5BcustomerId%5D/page.tsx) كبير (`~3,460` سطراً) وملف [dashboard/page.tsx](../../frontend/app/dashboard/page.tsx) (`1,770` سطراً)؛ يُستحسن تفكيك التبويبات الداخلية لمكونات مستقلة لاحقاً. |
| **الاعتماد على الـ Client** | واجهة تفاعلية سريعة وتعمل بسلاسة مع التبديل الفوري بين العربية والإنجليزية. | أغلب الصفحات `"use client"` وتجلب البيانات بعد التحميل (Client Fetch) ولا يوجد `next.config.mjs` مخصّص (`output: "standalone"` غير مفعّل في Docker مما يزيد حجم صورة الفرونت). |
| **تجربة الاستجابة والأخطاء** | حالات Loading و Error و Retry واضحة مع الحفاظ على المدخلات. | إضافة **Skeleton Loaders** بدل النصوص البسيطة أثناء التحميل + توحيد Toast Notifications غير المزعجة ستزيد الإحساس بالاحترافية. |
| **الاختبارات** | **387 اختباراً ناجحاً** (وحدة + تكامل BFF + واجهات + RTL CSS) في أقل من 3 ثوانٍ. | لا توجد اختبارات **E2E (Playwright)** حقيقية في الـ CI تختبر التدفق الكامل مع المتصفح والباك إند الحقيقي. |
