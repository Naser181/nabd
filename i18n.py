"""Arabic interface strings (Modern Standard Arabic, banking terms). `t(text, lang)` falls back to the English text.

Retail DATA field names (CUSTOMER_NO, BRANCH_NAME, ...) are never translated: they stay as in the bank's sheet.
"""

AR = {
    # Settings -> Audit: AI explanation
    "AI review": "مراجعة الذكاء الاصطناعي", "unusual": "غير اعتيادي", "Unusual": "غير اعتيادي", "Normal": "اعتيادي",
    "Nothing unusual": "لا شيء غير اعتيادي", "All events": "كل الأحداث", "Unusual only": "غير الاعتيادي فقط", "Show": "عرض",
    "When": "الوقت", "User": "المستخدم", "Action": "الإجراء", "Detail": "التفاصيل", "AI explanation": "شرح الذكاء الاصطناعي",
    "Why it stands out": "سبب لفت الانتباه", "No events in this view.": "لا توجد أحداث في هذا العرض.",
    "Latest 300 events: logins, customer views, contacts, overrides, settings changes, scoring runs.":
        "آخر 300 حدث: تسجيلات الدخول، وفتح صفحات العملاء، والاتصالات، والتعديلات اليدوية، وتغييرات الإعدادات، وعمليات التقييم.",
    "Each row is explained in plain words, with why it matters. The AI marks a row Unusual when it stands out from normal activity: a burst by one user, an odd hour, the weekend, a rare or sensitive action, or repeated failed sign-ins.":
        "يُشرح كل سطر بكلمات واضحة مع سبب أهميته. ويعلّم الذكاء الاصطناعي السطر بأنه غير اعتيادي عندما يختلف عن النشاط المعتاد: كثافة نشاط من مستخدم واحد، أو وقت غير معتاد، أو عطلة نهاية الأسبوع، أو إجراء نادر أو حساس، أو محاولات دخول فاشلة متكررة.",
    "An anomaly-detection model (Isolation Forest) learns normal activity from this log, on this server only. It points a person to rows worth a look; it is never proof of wrongdoing.":
        "نموذج لكشف الحالات الشاذة (Isolation Forest) يتعلم النشاط المعتاد من هذا السجل على هذا الخادم فقط. يرشد الموظف إلى الأسطر التي تستحق المراجعة، ولا يُعد دليلًا على أي مخالفة.",
    # Dashboard hero donuts
    "clients need a call before day 1": "عميلًا يحتاجون إلى اتصال قبل اليوم الأول", "installments unpaid today": "قسطًا غير مسدد اليوم",
    "of": "من", "watched clients": "عميلًا تحت المتابعة", "unpaid on the report date": "غير مسددة في تاريخ التقرير",
    "High and Medium alerts, as a share of all clients Nabd watches": "تنبيهات المخاطر العالية والمتوسطة كنسبة من جميع العملاء تحت المتابعة",
    "Clients 0 days past due with an installment unpaid on the report date, as a share of watched clients":
        "عملاء بتأخير صفر يوم لديهم قسط غير مسدد في تاريخ التقرير، كنسبة من العملاء تحت المتابعة",
    # Settings -> Appearance
    "Appearance": "المظهر", "Screen": "الشاشة", "Light": "فاتح", "Dark": "داكن", "Save": "حفظ",
    "Appearance saved.": "تم حفظ المظهر.", "Light or dark screen, saved for your account": "شاشة فاتحة أو داكنة، تُحفظ لحسابك",
    "Choose how Nabd looks for you. Light is easier on the eyes during the working day; Dark suits low light. Your choice is saved to your account.":
        "اختر مظهر نبض المناسب لك. الوضع الفاتح أريح للعين خلال يوم العمل، والداكن يناسب الإضاءة المنخفضة. يُحفظ اختيارك في حسابك.",
    "Warm off-white page, white cards, dark text. The default.": "صفحة بلون أبيض دافئ وبطاقات بيضاء ونص داكن. الإعداد الافتراضي.",
    "Deep ink page and glass cards. For low light.": "صفحة داكنة وبطاقات زجاجية. للإضاءة المنخفضة.",
    # calendar: weekdays, months, cell labels
    "Sun": "الأحد", "Mon": "الاثنين", "Tue": "الثلاثاء", "Wed": "الأربعاء", "Thu": "الخميس", "Fri": "الجمعة", "Sat": "السبت",
    "Sunday": "الأحد", "Monday": "الاثنين", "Tuesday": "الثلاثاء", "Wednesday": "الأربعاء", "Thursday": "الخميس",
    "Friday": "الجمعة", "Saturday": "السبت",
    "January": "كانون الثاني", "February": "شباط", "March": "آذار", "April": "نيسان", "May": "أيار", "June": "حزيران",
    "July": "تموز", "August": "آب", "September": "أيلول", "October": "تشرين الأول", "November": "تشرين الثاني",
    "December": "كانون الأول", "lenders": "مقترضًا",
    # brand and header
    "Nabd": "نبض", "Nabd home": "الصفحة الرئيسية لنبض", "Bank al Etihad": "بنك الاتحاد", "Main": "القائمة الرئيسية",
    "Language": "اللغة", "Signed in as": "تم تسجيل الدخول باسم", "Sign out": "تسجيل الخروج",
    # top navigation and tooltips
    "Dashboard": "لوحة المعلومات", "Insights": "التحليلات", "Alerts": "التنبيهات", "Calendar": "التقويم",
    "Action Log": "سجل الإجراءات", "Settings": "الإعدادات",
    "Today at a glance: alerts, urgent due dates and progress": "نظرة سريعة على اليوم: التنبيهات والاستحقاقات العاجلة ومستوى الإنجاز",
    "Strategic conclusions and charts for management, portfolio health, the ROI estimate and the New lenders section":
        "استنتاجات استراتيجية ورسوم بيانية للإدارة، وصحة المحفظة، وتقدير العائد على الاستثمار، وقسم المقترضين الجدد",
    "Customers to contact before their next payment, ranked by risk": "العملاء الواجب التواصل معهم قبل قسطهم القادم، مرتبين حسب المخاطر",
    "Due dates by day, month or year: lenders, amounts, loan types, resolved and moved to collections":
        "تواريخ الاستحقاق يوميًا أو شهريًا أو سنويًا: المقترضون والمبالغ وأنواع القروض، وما سُدِّد وما أُحيل إلى التحصيل",
    "Every call and WhatsApp message by Awn, what customers said, and the solutions given":
        "كل مكالمة ورسالة واتساب أجراها عون، وما قاله العملاء، والحلول المقدمة",
    "The Eval Agent: a second opinion on your customers' risk decisions": "وكيل التقييم: رأي ثانٍ في قرارات المخاطر لعملائك",
    "Risk thresholds, signal limits, scorecard weights, connections, the ML model, the Eval Agent and the audit log":
        "حدود المخاطر وعتبات المؤشرات وأوزان بطاقة التقييم والربط ونموذج التعلم الآلي ووكيل التقييم وسجل التدقيق",
    # search
    "Search": "بحث", "Search results": "نتائج البحث", "Search by CUSTOMER_NO": "البحث برقم CUSTOMER_NO",
    "Search CUSTOMER_NO": "ابحث عن CUSTOMER_NO", "Search CUSTOMER_NO, e.g. 999000123": "ابحث عن CUSTOMER_NO، مثل 999000123",
    "Type a CUSTOMER_NO, e.g. 999000123": "اكتب CUSTOMER_NO، مثل 999000123",
    # filter bar and export
    "Filter by branch and RM": "التصفية حسب الفرع ومدير العلاقة", "Branch": "الفرع", "RM": "مدير العلاقة", "All": "الكل",
    "Apply": "تطبيق", "Clear filter": "إلغاء التصفية", "Filter": "تصفية",
    "Only clients of this branch (BRANCH_NAME)": "عملاء هذا الفرع فقط (BRANCH_NAME)",
    "Only clients of this relationship manager (RM_DESC)": "عملاء مدير العلاقة هذا فقط (RM_DESC)",
    "Show only the chosen branch and RM": "عرض الفرع ومدير العلاقة المختارين فقط",
    "Show every branch and RM again": "عرض جميع الفروع ومديري العلاقة مجددًا",
    "Export call list (CSV)": "تصدير قائمة الاتصال (CSV)",
    "Download every client in this list (not only the first 300) as a CSV call list. The export is recorded in the audit log.":
        "تنزيل جميع عملاء هذه القائمة (وليس أول 300 فقط) كقائمة اتصال بصيغة CSV. تُسجَّل عملية التصدير في سجل التدقيق.",
    # risk tiers and their tips
    "High": "مرتفع", "Medium": "متوسط", "Watch": "تحت المراقبة", "Low": "منخفض", "High + Medium": "مرتفع + متوسط",
    "Strong chance of missing a payment within 60 days: call before the due date.":
        "احتمال كبير لتفويت دفعة خلال 60 يومًا: اتصل قبل تاريخ الاستحقاق.",
    "Real chance of missing a payment: remind first, then call if it still looks at risk.":
        "احتمال فعلي لتفويت دفعة: ذكّر أولًا، ثم اتصل إن بقي الخطر قائمًا.",
    "Early signs only: no contact yet, re-scored daily.": "مؤشرات مبكرة فقط: لا تواصل بعد، ويُعاد التقييم يوميًا.",
    "No meaningful change in their payment pattern.": "لا تغيّر يُذكر في نمط السداد.",
    # statuses
    "New": "جديد", "Follow up": "متابعة", "Escalated": "مُصعَّد", "Plan agreed": "خطة متفق عليها",
    "Monitoring": "قيد المراقبة", "Resolved": "تمت التسوية",
    # one-click outcomes
    "Paid": "مدفوع", "Promised": "وعد بالسداد", "Plan": "خطة سداد", "No answer": "لا رد",
    "The installment is paid: resolved, and the alert is paused": "تم سداد القسط: سُوّيت الحالة وأُوقف التنبيه مؤقتًا",
    "Reached; the client will pay on time: keep monitoring": "تم التواصل؛ سيسدد العميل في الموعد: تستمر المراقبة",
    "Reached; an approved plan was agreed: alerts pause": "تم التواصل والاتفاق على خطة معتمدة: تتوقف التنبيهات مؤقتًا",
    "Not reached: follow up later": "لم يتم الوصول إليه: تُستأنف المتابعة لاحقًا",
    # Alerts page
    "Today's alerts": "تنبيهات اليوم", "Watch list": "قائمة المراقبة", "Escalated to team lead": "المُصعَّد إلى قائد الفريق",
    "New lenders the AI expects to struggle": "مقترضون جدد يتوقع الذكاء الاصطناعي تعثرهم",
    "All watched customers": "جميع العملاء تحت المراقبة", "New lenders": "المقترضون الجدد",
    "Risk": "المخاطر", "AI prediction": "تنبؤ الذكاء الاصطناعي", "Scenario": "السيناريو", "Next payment": "الدفعة القادمة",
    "Status": "الحالة", "Next step": "الخطوة التالية", "Collector": "المحصّل", "Due": "الاستحقاق",
    # control group
    "Control group: do not contact": "المجموعة الضابطة: لا تتواصل",
    "Held back from every contact (staff and Awn) so Nabd can measure its real effect. Leave this client alone.":
        "مستبعد من أي تواصل (الموظفون وعون) ليقيس نبض أثره الفعلي. لا تتواصل مع هذا العميل.",
    "Control group": "المجموعة الضابطة", "Measured effect": "الأثر المقيس",
    "Measured effect (control group)": "الأثر المقيس (المجموعة الضابطة)",
    "Needs control on and two monthly sheets.": "يتطلب تفعيل المجموعة الضابطة وكشفين شهريين.",
    "Contacted: became past due": "تم التواصل معهم: أصبحوا متأخرين", "Control: became past due": "الضابطة: أصبحوا متأخرين",
    "Difference (points)": "الفرق (نقاط مئوية)", "Not filtered": "غير مُصفّى",
    # customer page
    "← Alerts": "→ التنبيهات", "Log a contact": "تسجيل تواصل", "Save contact": "حفظ التواصل",
    "Override risk level": "تعديل مستوى المخاطر", "Save override": "حفظ التعديل",
    "Ask Jev to check this decision": "اطلب من Jev مراجعة هذا القرار", "Ask Jev": "اسأل Jev",
    # Dashboard
    "Early alerts · before the due date": "تنبيهات مبكرة · قبل تاريخ الاستحقاق", "Good to see you,": "أهلًا بك،",
    "Detect": "الرصد", "Payment pattern changes": "تغيّرات نمط السداد", "Alert": "التنبيه", "Before the due date": "قبل تاريخ الاستحقاق",
    "Contact": "التواصل", "Supportive call or SMS": "مكالمة داعمة أو رسالة نصية", "Support": "الدعم",
    "Agree a fitting plan": "الاتفاق على خطة مناسبة", "Stays current": "يبقى منتظمًا", "No collections needed": "لا حاجة إلى التحصيل",
    "Customers watched (nothing overdue)": "العملاء تحت المراقبة (لا مستحقات متأخرة)",
    "Active alerts (High + Medium)": "التنبيهات النشطة (مرتفع + متوسط)",
    "Installments unpaid on REPORT_DATE (0 days)": "أقساط غير مسددة في REPORT_DATE (صفر أيام)",
    "JOD unpaid on REPORT_DATE": "دينار غير مسدد في REPORT_DATE", "Due within the urgent window": "مستحقة ضمن المهلة العاجلة",
    "JOD due in 30 days from alerted customers": "دينار مستحق خلال 30 يومًا من العملاء المنبَّه عليهم",
    "Already late: in standard collections": "متأخرون حاليًا: في التحصيل الاعتيادي",
    "Work these first": "ابدأ بهؤلاء", "Open the full alert list →": "فتح قائمة التنبيهات كاملة ←",
    "Why customers were flagged": "أسباب التنبيه على العملاء", "Alert progress": "سير التنبيهات", "Risk levels": "مستويات المخاطر",
    # Calendar
    "Due-date calendar": "تقويم الاستحقاقات", "Calendar view": "عرض التقويم", "Daily": "يومي", "Monthly": "شهري", "Yearly": "سنوي",
    "Every lender due on one date": "جميع المقترضين المستحقين في تاريخ واحد",
    "Each day of the month, with amounts and outcomes": "كل يوم من الشهر، مع المبالغ والنتائج",
    "Each month of the year": "كل شهر من السنة", "Previous": "السابق", "Next": "التالي", "Report date": "تاريخ الكشف",
    "installments due (lender-months)": "أقساط مستحقة (مقترض-شهر)", "lenders due": "مقترضون مستحقون", "JOD due": "دينار مستحق",
    "resolved (paid)": "مسددة", "unpaid today (0 days)": "غير مسددة اليوم (صفر أيام)", "moved to collections": "أُحيلت إلى التحصيل",
    "at 30+ days": "بتأخر 30 يومًا فأكثر", "upcoming": "قادمة", "at risk": "معرضة للخطر",
    "Resolved (paid)": "مسددة", "Unpaid today (0 days)": "غير مسددة اليوم (صفر أيام)", "Moved to collections": "أُحيلت إلى التحصيل",
    "Upcoming": "قادمة", "By type of loan": "حسب نوع القرض",
    # Insights
    "Insights · for management": "التحليلات · للإدارة", "What Nabd is telling us": "ما يخبرنا به نبض", "Portfolio": "المحفظة",
    # Settings
    "Settings sections": "أقسام الإعدادات", "Model": "النموذج", "Eval Agent": "وكيل التقييم", "Audit": "التدقيق",
    "Audit log": "سجل التدقيق", "Model settings": "إعدادات النموذج",
    "Risk thresholds, signal limits, scorecard weights and the Awn and Jev connections":
        "حدود المخاطر وعتبات المؤشرات وأوزان بطاقة التقييم والربط مع عون وJev",
    "How the ML model was trained, tested and how accurate it is": "كيف دُرِّب نموذج التعلم الآلي واختُبر ومدى دقته",
    "Second opinion on every risk decision and ML model: agree, review or disagree":
        "رأي ثانٍ في كل قرار مخاطر ونموذج: موافقة أو مراجعة أو عدم موافقة",
    "Every sign-in, view, contact, override and settings change": "كل تسجيل دخول واطلاع وتواصل وتعديل وتغيير في الإعدادات",
    "Upload and import": "رفع واستيراد", "Connect Awn": "ربط عون", "Disconnect": "فصل الربط",
    "Save key": "حفظ المفتاح", "Test connection": "اختبار الاتصال", "Remove saved key": "حذف المفتاح المحفوظ",
    "Save settings": "حفظ الإعدادات", "Re-score all customers now": "إعادة تقييم جميع العملاء الآن",
    "Tiers": "مستويات المخاطر", "Signal thresholds": "عتبات المؤشرات", "Contact rules": "قواعد التواصل",
    "Scorecard weights": "أوزان بطاقة التقييم", "ROI assumptions": "افتراضات العائد على الاستثمار", "Awn (AI agent)": "عون (وكيل ذكاء اصطناعي)",
    # Daily digest
    "Daily digest": "الملخص اليومي", "email or Microsoft Teams": "بريد إلكتروني أو Microsoft Teams", "On": "مفعّل",
    "Configured, off": "مُعدّ، غير مفعّل", "Off": "غير مفعّل", "Preview": "معاينة", "Send test": "إرسال تجريبي",
    "Show today's digest here, without sending anything": "عرض ملخص اليوم هنا دون إرسال أي شيء",
    "Send the digest once now to check the delivery": "إرسال الملخص مرة واحدة الآن للتحقق من التسليم",
    "Delete the saved delivery settings": "حذف إعدادات التسليم المحفوظة", "Remove delivery": "حذف إعدادات التسليم",
    "Digest preview": "معاينة الملخص", "Send the daily digest": "إرسال الملخص اليومي",
    "Send the digest each day when the scheduled command runs": "إرسال الملخص يوميًا عند تشغيل المهمة المجدولة",
    "Delivery": "طريقة التسليم", "Email (SMTP)": "البريد الإلكتروني (SMTP)", "Microsoft Teams webhook": "Webhook في Microsoft Teams",
    "SMTP server": "خادم SMTP", "Port": "المنفذ", "Username": "اسم المستخدم", "Password": "كلمة المرور",
    "Saved: leave blank to keep it": "محفوظة: اتركها فارغة للإبقاء عليها", "From": "من", "To (comma-separated)": "إلى (مفصولة بفواصل)",
    "Teams incoming-webhook URL": "رابط Webhook الوارد في Teams", "Saved": "محفوظ", "leave blank to keep it": "اتركه فارغًا للإبقاء عليه",
    'Nabd address for the "Open Nabd" link': "عنوان نبض لرابط «افتح نبض»",
    "Save the delivery settings (checked before saving)": "حفظ إعدادات التسليم (يتم التحقق منها قبل الحفظ)",
    "Save digest settings": "حفظ إعدادات الملخص",
    # Action Log, model, Eval Agent
    "What we did, and what customers told us": "ما قمنا به، وما أخبرنا به العملاء", "Run Awn now": "تشغيل عون الآن",
    "Run Awn": "تشغيل عون", "not a real call": "ليست مكالمة حقيقية", "Not connected yet.": "غير مرتبط بعد.", "Mark handled": "تمت المعالجة",
    "Train the model": "تدريب النموذج", "Retrain now": "إعادة التدريب الآن", "The early-warning model": "نموذج الإنذار المبكر",
    "Is each output right?": "هل كل نتيجة صحيحة؟",
    # Follow-up tab
    "Follow-up": "المتابعة", "Follow-up sections": "أقسام المتابعة",
    "Promises, call-backs, plan checks and escalations until kept, broken or done, and Awn's calls":
        "الوعود بالسداد ومعاودة الاتصال والتحقق من الخطط والتصعيد حتى الوفاء أو الإخلال أو الإنجاز، ومكالمات عون",
    "Your clients.": "عملاؤك.",
    "Every promise, call-back, plan check and escalation, until it is kept, broken or done. The next monthly sheet closes the promises and plans it can check.":
        "كل وعد بالسداد ومعاودة اتصال وتحقق من خطة وتصعيد، حتى الوفاء به أو الإخلال به أو إنجازه. ويُغلق الكشف الشهري التالي الوعود والخطط التي يمكنه التحقق منها.",
    "Due today": "مستحقة اليوم", "Overdue": "متأخرة", "overdue": "متأخرة", "Today": "اليوم", "Closed": "مغلقة",
    "Open follow-ups due today": "مهام المتابعة المفتوحة المستحقة اليوم",
    "Open follow-ups past their due date: do these first": "مهام المتابعة المفتوحة التي تجاوزت موعدها: ابدأ بها",
    "Promise-kept rate": "نسبة الوفاء بالوعود", "promise-kept rate": "نسبة الوفاء بالوعود",
    "Promises kept ÷ (kept + broken), closed in the last 90 days": "الوعود المُوفى بها ÷ (المُوفى بها + المُخلّ بها)، المغلقة خلال آخر 90 يومًا",
    "Plans on track": "خطط منتظمة", "plans on track": "خطط منتظمة", "broken": "مُخلّ بها",
    "Plans confirmed by staff or up to date on the next monthly sheet, last 90 days; broken plans in brackets":
        "خطط أكّدها الموظفون أو ظهرت منتظمة في الكشف الشهري التالي، خلال آخر 90 يومًا؛ والخطط المُخلّ بها بين قوسين",
    "Average days to close": "متوسط أيام الإغلاق",
    "Average days from a task being created to being closed, last 90 days": "متوسط الأيام من إنشاء المهمة حتى إغلاقها، خلال آخر 90 يومًا",
    "Due today or overdue, overdue first": "المستحقة اليوم أو المتأخرة، والمتأخرة أولًا",
    "Open follow-ups due after today": "مهام المتابعة المفتوحة المستحقة بعد اليوم",
    "Closed in the last 30 days, with their results": "المغلقة خلال آخر 30 يومًا، مع نتائجها",
    "Awn calls": "مكالمات عون", "Export (CSV)": "تصدير (CSV)",
    "Download this follow-up list as CSV. The export is recorded in the audit log.":
        "تنزيل قائمة المتابعة هذه بصيغة CSV. تُسجَّل عملية التصدير في سجل التدقيق.",
    "Task": "المهمة", "Due date": "تاريخ الاستحقاق", "Action": "الإجراء", "Result": "النتيجة", "Past due": "متأخر السداد",
    "Monthly sheet": "الكشف الشهري", "Team lead": "قائد الفريق", "No follow-ups in this list.": "لا توجد مهام متابعة في هذه القائمة.",
    "No follow-ups yet on this data": "لا توجد مهام متابعة بعد على هذه البيانات",
    "A follow-up is created when a call outcome is logged (promise, no answer, plan, escalation) or when Awn calls a client. Neither has happened since this Retail DATA sheet was loaded, so every list is empty.": "تُنشأ مهمة المتابعة عند تسجيل نتيجة اتصال (وعد، لا رد، خطة، تصعيد) أو عندما يتصل عون بالعميل. لم يحدث أي منهما منذ تحميل كشف البيانات هذا، لذا جميع القوائم فارغة.",
    "clients are High or Medium and waiting for a first contact.": "عميلاً بمستوى مرتفع أو متوسط بانتظار أول تواصل.",
    "Awn last ran on": "آخر تشغيل لعون في", "Awn has not run yet.": "لم يعمل عون بعد.",
    "Awn calls the clients whose installment is due, and every outcome becomes a follow-up here. Awn is not connected to the call centre yet, so no real calls are made.": "يتصل عون بالعملاء المستحق قسطهم، وتصبح كل نتيجة مهمة متابعة هنا. عون غير مرتبط بمركز الاتصال بعد، لذا لا تُجرى مكالمات حقيقية.",
    "Credit risk cannot log calls; collectors and team leads create follow-ups from the Alerts list.": "لا يمكن لإدارة مخاطر الائتمان تسجيل المكالمات؛ ينشئ المحصلون وقادة الفرق مهام المتابعة من قائمة التنبيهات.",
    "Open my call list": "فتح قائمة اتصالاتي",
    "Appian branch tasks": "مهام الفروع في Appian", "Deadline (2 working days)": "المهلة (يوما عمل)",
    "Clients Awn handed to their branch: 2 working days to resolve in Appian": "عملاء حوّلهم عون إلى فروعهم: يوما عمل للحل في Appian",
    "When a client asks for a person, agrees a plan or declines on Awn's call, Nabd sends a task to the client's branch in Appian. The branch has 2 working days to resolve it: reschedule, change the due date, postpone, a grace period of up to 15 days, or paid; otherwise it closes as not paid.":
        "عندما يطلب العميل التحدث إلى موظف، أو يتفق على خطة، أو يرفض خلال مكالمة عون، يرسل نبض مهمة إلى فرع العميل في Appian. للفرع يوما عمل لحلها: إعادة جدولة، أو تغيير تاريخ الاستحقاق، أو تأجيل، أو فترة سماح حتى 15 يومًا، أو دفع؛ وإلا تُغلق كغير مدفوعة.",
    "Appian is not connected yet": "Appian غير مرتبط بعد", "team leads and credit risk can close tasks here to show the flow.": "يمكن لقادة الفرق وإدارة مخاطر الائتمان إغلاق المهام هنا لعرض سير العمل.",
    "Action taken": "تم اتخاذ إجراء", "Not paid": "لم يدفع", "Grace days": "أيام السماح", "Grace days (up to 15)": "أيام السماح (حتى 15)",
    "Open in Appian": "افتح في Appian", "Close the branch task for": "إغلاق مهمة الفرع للعميل", "days": "أيام",
    "No branch tasks yet. They appear when Awn hands a client to their branch.": "لا توجد مهام فروع بعد. تظهر عندما يحوّل عون عميلًا إلى فرعه.",
    "Nabd risk analysis: payment commitment": "تحليل نبض للمخاطر: الالتزام بالسداد", "commitment (paid + action taken)": "التزام (مدفوع + إجراء متخذ)",
    "By channel": "حسب القناة", "By branch_code": "حسب رمز الفرع", "Results": "النتائج", "Commitment": "الالتزام",
    "The Retail DATA sheet builds Nabd's history: risk moves, real outcomes and better models":
        "يبني كشف Retail DATA سجل نبض: تغيّر المخاطر والنتائج الفعلية ونماذج أفضل",
    "Retail DATA: daily load": "Retail DATA: التحميل اليومي", "Daily load": "التحميل اليومي", "Last run": "آخر تشغيل",
    "Upload by hand": "التحميل اليدوي",
    "every day at 07:00, before the 09:00 calls, Nabd loads the newest Retail DATA export IT puts in this folder, retrains, re-scores every client and moves the file to done/. Nabd keeps every day of the last 31 days and the last day of each month.":
        "كل يوم الساعة 07:00، قبل مكالمات الساعة 09:00، يحمّل نبض أحدث ملف Retail DATA تضعه تكنولوجيا المعلومات في هذا المجلد، ويعيد التدريب والتقييم لكل عميل، وينقل الملف إلى done/. يحتفظ نبض بكل يوم من آخر 31 يومًا وبآخر يوم من كل شهر.",
    "Awn direct": "عون مباشر", "Promised to pay": "وعد بالدفع", "WhatsApp": "واتساب", "Branch resolution": "حل الفرع",
    "Will pay on time": "سيدفع في الموعد", "Asked for a person": "طلب التحدث مع موظف", "No reply": "لم يرد",
    "WhatsApp replies": "ردود واتساب", "WhatsApp reply": "رد واتساب",
    "WhatsApp reminders by the client's reply. Asked for a person: the branch resolved it in Appian (also counted under Branch resolution).":
        "تذكيرات واتساب حسب رد العميل. طلب التحدث مع موظف: حلّ الفرع المهمة في Appian (وتُحتسب أيضًا ضمن حل الفرع).",
    "In progress": "قيد التنفيذ", "none": "لا شيء", "branch tasks overdue": "مهام فروع متأخرة",
    "No results yet: they arrive as installments Awn called about reach their due date or their branch closes the task.": "لا نتائج بعد: تصل عندما تبلغ الأقساط التي اتصل بشأنها عون تاريخ استحقاقها أو يغلق الفرع المهمة.",
    "Every installment Awn called about, once it has a result: paid, action taken by the branch, or not paid. Also as JSON at /api/nabd/analytics.": "كل قسط اتصل بشأنه عون بعد أن تصبح له نتيجة: مدفوع، أو إجراء اتخذه الفرع، أو لم يُدفع. متاح أيضًا بصيغة JSON على /api/nabd/analytics.",
    "Outcome of alerts": "نتيجة التنبيهات", "Group": "المجموعة",
    "Every High and Medium alert in one group, from not contacted yet to a kept promise or plan.": "كل تنبيه مرتفع ومتوسط في مجموعة واحدة، من لم يُتصل به بعد إلى وعد أو خطة تم الالتزام بها.",
    "Not contacted yet": "لم يُتصل به بعد", "Contacted, no commitment yet": "تم الاتصال، لا التزام بعد",
    "Promised or plan agreed, not kept yet": "وعد أو خطة متفق عليها، لم يُلتزم بها بعد", "Kept the promise or plan": "التزم بالوعد أو الخطة",
    "clients need a call within 7 working days": "عميلًا يحتاجون إلى اتصال خلال 7 أيام عمل",
    "alerts unpaid today or due by": "تنبيهات غير مسددة اليوم أو مستحقة حتى", "high-risk clients": "عميلًا عالي المخاطر",
    "Risk exposure": "التعرض للمخاطر", "outstanding": "رصيد قائم", "portfolio at risk": "من المحفظة معرضة للمخاطر",
    "flagged of": "عميلًا مُنبَّهًا من أصل", "monitored clients": "عميلًا تحت المراقبة",
    "High/Medium Clients Flagged": "عملاء مرتفعو/متوسطو المخاطر المُنبَّه عليهم",
    "Customer Experience Index": "مؤشر تجربة العملاء", "last 30 days": "آخر 30 يومًا",
    "Customer Experience Index by part": "مؤشر تجربة العملاء حسب المكوّن",
    "A service-quality score from what Nabd records, not a client survey: the average of the four parts below.":
        "مقياس لجودة الخدمة مبني على ما يسجّله نبض، وليس استبيانًا للعملاء: متوسط المكوّنات الأربعة أدناه.",
    "How well clients were served in the last 30 days: the average of the four parts below, each a share from 0 to 100.":
        "مدى جودة خدمة العملاء في آخر 30 يومًا: متوسط المكوّنات الأربعة أدناه، كلٌّ منها نسبة من 0 إلى 100.",
    "CX Index = average of Reached, Good outcome, Served on time and Not over-contacted":
        "مؤشر التجربة = متوسط: تم الوصول، نتيجة جيدة، خدمة في الوقت، عدم الإفراط في التواصل",
    "Good outcome": "نتيجة جيدة", "Served on time": "خدمة في الوقت",
    "Not over-contacted": "عدم الإفراط في التواصل", "Left out, no data yet": "مستبعد، لا بيانات بعد",
    "Part": "المكوّن", "Count": "العدد", "Out of": "من أصل", "Share": "النسبة",
    "No contacts in the last 30 days yet.": "لا يوجد تواصل في آخر 30 يومًا بعد.",
    "Contact attempts that reached the client: Awn calls and collectors' contacts: {n} of {d} ({p})":
        "محاولات تواصل وصلت إلى العميل، مكالمات عون وتواصل المحصّلين: {n} من {d} ({p})",
    "Reached contacts that ended paid, with a plan agreed or a promise to pay on time: {n} of {d} ({p})":
        "تواصل انتهى بالسداد أو بخطة متفق عليها أو بوعد بالسداد في الموعد: {n} من {d} ({p})",
    "Branch tasks closed within the 2-working-day deadline: {n} of {d} ({p})":
        "مهام الفروع المغلقة خلال مهلة يومَي عمل: {n} من {d} ({p})",
    "Clients contacted at most 3 times (calls, WhatsApp and collectors together): {n} of {d} ({p})":
        "عملاء تم التواصل معهم 3 مرات أو أقل (مكالمات وواتساب ومحصّلون معًا): {n} من {d} ({p})",
    "Outstanding balance of High and Medium clients ÷ outstanding balance of all monitored clients":
        "الرصيد القائم للعملاء مرتفعي ومتوسطي المخاطر ÷ الرصيد القائم لجميع العملاء تحت المراقبة",
    "High and Medium alerts with an installment unpaid today or due within the next 7 working days (Sunday to Thursday; due dates estimated like the Calendar), as a share of watched clients": "تنبيهات مرتفعة ومتوسطة لديها قسط غير مسدد اليوم أو مستحق خلال أيام العمل السبعة القادمة (الأحد إلى الخميس؛ تواريخ الاستحقاق تقديرية كما في التقويم)، كنسبة من العملاء تحت المتابعة",
    "Clients the model rates High; risk exposure is their outstanding balance on every facility": "العملاء الذين يصنفهم النموذج مرتفعي المخاطر؛ التعرض للمخاطر هو رصيدهم القائم على جميع التسهيلات",
    "Flagged clients (High + Medium) ÷ monitored clients": "العملاء المُنبَّه عليهم (مرتفع + متوسط) ÷ العملاء تحت المراقبة", "Retraining… under a minute": "جارٍ إعادة التدريب… أقل من دقيقة",
    "Retrains automatically every day at 12:00 AM and re-scores every client (Windows Task Scheduler: Nabd nightly retrain). Use Retrain now only when you cannot wait for tonight.": "يُعاد التدريب تلقائياً كل يوم الساعة 12:00 منتصف الليل ويُعاد تقييم جميع العملاء (مجدول مهام Windows: Nabd nightly retrain). استخدم إعادة التدريب الآن فقط إذا لم تستطع الانتظار حتى الليلة.",
    "Close the follow-up for": "إغلاق مهمة المتابعة للعميل", "Note (optional)": "ملاحظة (اختيارية)",
    "Promise to pay": "وعد بالسداد", "Check that the promised payment arrived": "التحقق من ورود الدفعة الموعود بها",
    "Call again": "معاودة الاتصال", "The client was not reached: call again": "لم يتم الوصول إلى العميل: أعد الاتصال به",
    "Plan check": "التحقق من الخطة",
    "Confirm the plan in the core system, then check the first installment": "تأكيد الخطة في النظام البنكي الرئيسي، ثم التحقق من القسط الأول",
    "Escalation": "تصعيد", "Team lead: review the case and decide the next step": "قائد الفريق: مراجعة الحالة وتحديد الخطوة التالية",
    "Awn hand-off": "تحويل من عون",
    "Awn transferred the call: a colleague calls the client back today": "حوّل عون المكالمة: يعاود أحد الزملاء الاتصال بالعميل اليوم",
    "Kept": "تم الوفاء", "Broken": "أُخلّ به", "On track": "منتظمة", "Confirmed": "مؤكدة", "Done": "تم الإنجاز",
    "Contacted again": "تم التواصل مجددًا", "Replaced by a newer task": "استُبدلت بمهمة أحدث",
    "Reached": "تم الوصول إليه", "Try again later": "إعادة المحاولة لاحقًا",
    "Open the contact form and log what the client said": "فتح نموذج التواصل وتسجيل ما قاله العميل",
    "The promised payment arrived: close as kept": "وردت الدفعة الموعود بها: إغلاق المهمة كوعد تم الوفاء به",
    "The payment did not arrive: the client goes back to the top of the call list":
        "لم ترد الدفعة: يعود العميل إلى رأس قائمة الاتصال",
    "Still not reached: call again in a few days (Settings, retry days)": "لم يتم الوصول إليه بعد: أعد الاتصال بعد أيام (الإعدادات، أيام إعادة المحاولة)",
    "The plan is set up in the core system: close as confirmed": "الخطة مُدخلة في النظام البنكي الرئيسي: إغلاق المهمة كخطة مؤكدة",
    "Handled: close this task": "تمت المعالجة: إغلاق هذه المهمة",
    "Promise broken": "وعد مُخلّ به", "Follow-ups due today": "مهام متابعة مستحقة اليوم",
    "Open follow-ups due today or overdue: promises to check, call-backs, plan checks and escalations":
        "مهام المتابعة المفتوحة المستحقة اليوم أو المتأخرة: وعود للتحقق منها، ومعاودة اتصال، وتحقق من الخطط، وتصعيد",
    "AI calls": "مكالمات الذكاء الاصطناعي", "WhatsApp reminders": "تذكيرات واتساب",
    "Awaiting a colleague": "بانتظار أحد الزملاء", "All hand-offs": "جميع التحويلات",
    # customer page: follow-ups, promised date, demo numbers
    "Open follow-ups": "مهام المتابعة المفتوحة", "Open the Follow-up tab →": "فتح تبويب المتابعة ←",
    "Open follow-up tasks for this client, from their contact outcomes": "مهام المتابعة المفتوحة لهذا العميل، الناتجة عن نتائج التواصل معه",
    "Promised date (optional)": "تاريخ السداد الموعود (اختياري)",
    "With Reached - will pay on time: the date the client promised. Empty: Nabd checks after the Settings promise days.":
        "مع نتيجة «تم التواصل - سيسدد في الموعد»: التاريخ الذي وعد به العميل. إن تُرك فارغًا: يتحقق نبض بعد عدد أيام الوعد المحدد في الإعدادات.",
    "test number": "رقم اختبار",
    "Test number (070 is not issued in Jordan): replace with the core system's mobile before going live":
        "رقم اختبار (البادئة 070 غير مُصدَرة في الأردن): استبدله برقم الهاتف المحمول من النظام البنكي الرئيسي قبل التشغيل الفعلي",
}


# Executive dashboard (leads and credit risk). Sentence templates keep their {placeholders}: the numbers are filled in after.
AR.update({
    "Executive overview": "نظرة تنفيذية", "Report date": "تاريخ التقرير", "no monthly sheet yet": "لا يوجد كشف شهري بعد",
    "Last scored": "آخر تقييم", "never": "لم يتم بعد", "changes are against the sheet of": "التغيّرات مقارنةً بكشف",
    "Headline numbers": "الأرقام الرئيسية", "vs": "مقابل", "up": "ارتفاع", "down": "انخفاض", "same": "ثبات",
    "better": "أفضل", "worse": "أسوأ", "no change": "بلا تغيير",
    "First sheet: no comparison yet": "الكشف الأول: لا مقارنة بعد", "No promises to compare yet": "لا وعود للمقارنة بعد",
    "No monthly sheet yet: no comparison": "لا يوجد كشف شهري بعد: لا مقارنة",
    "{a} clients need a call within 7 working days; {u} installments are unpaid today.":
        "{a} عميلًا يحتاجون إلى اتصال خلال 7 أيام عمل؛ و{u} قسطًا غير مسدد اليوم.",
    "{a} clients need a call before their next payment; {u} fall due within {d} days.":
        "{a} عميلًا يحتاجون إلى اتصال قبل قسطهم القادم؛ يستحق منها {u} خلال {d} أيام.",
    "No client needs a call today: {w} clients are up to date.": "لا يحتاج أي عميل إلى اتصال اليوم: {w} عميلًا ملتزمون بالسداد.",
    # KPIs and their tooltips
    "Clients watched": "العملاء تحت المراقبة", "High + Medium alerts": "تنبيهات عالية ومتوسطة",
    "Exposure of alerted clients": "تعرّض العملاء المنبَّه عليهم", "Unpaid today": "غير مسدد اليوم",
    "Promise-kept rate": "نسبة الوفاء بالوعود", "Moved to collections": "أُحيلوا إلى التحصيل",
    "Financed clients up to date on every facility (NUMBER_OF_DUEDAY = 0): Nabd scores each one. Opens every alert level.":
        "عملاء التمويل الملتزمون في كل تسهيلاتهم (NUMBER_OF_DUEDAY = 0): يقيّم نبض كلًّا منهم. يفتح جميع مستويات التنبيه.",
    "Clients to contact before their next payment. Change: against the levels on the previous sheet (prev_tier).":
        "عملاء يجب التواصل معهم قبل قسطهم القادم. التغيّر: مقارنةً بمستوياتهم في الكشف السابق (prev_tier).",
    "Balance of High and Medium clients, as on the Alerts list (|JOD| on every facility): {jod} JOD. Opens Insights.":
        "رصيد عملاء المخاطر العالية والمتوسطة كما في قائمة التنبيهات (|JOD| في كل تسهيل): {jod} دينار. يفتح التحليلات.",
    "Installments that fell due on the report date and are unpaid at 0 days past due: {jod} JOD. Opens the calendar on that day.":
        "أقساط استحقت في تاريخ التقرير ولم تُسدَّد بعد وبلا أيام تأخر: {jod} دينار. يفتح التقويم على ذلك اليوم.",
    "Promises closed in the last 90 days that were kept ({k} kept, {b} broken). Change: promises due since the previous sheet against those due before it. Opens Follow-up.":
        "الوعود المغلقة خلال آخر 90 يومًا التي تم الوفاء بها ({k} وُفي بها، {b} أُخلّ بها). التغيّر: الوعود المستحقة منذ الكشف السابق مقابل ما قبله. يفتح المتابعة.",
    "Clients past due on the latest sheet: standard collections handles them. {m} of them were up to date on the previous sheet. Opens the calendar month.":
        "عملاء متأخرون في أحدث كشف: يتولاهم التحصيل الاعتيادي. {m} منهم كانوا ملتزمين في الكشف السابق. يفتح شهر التقويم.",
    # key insights and recommended actions
    "Key insights and risks": "أبرز الاستنتاجات والمخاطر", "Computed from the numbers on this page": "محسوبة من أرقام هذه الصفحة",
    "Good": "جيد", "Note": "ملاحظة", "Recommended actions": "الإجراءات الموصى بها",
    "{n} clients have an installment unpaid on the report date ({jod} JOD) and are still at 0 days past due.":
        "لدى {n} عميلًا قسط غير مسدد في تاريخ التقرير ({jod} دينار) وما زالوا بلا أيام تأخر.",
    "Clients past due rose from {a} to {b} of financed clients between {d1} and {d2}.":
        "ارتفعت نسبة العملاء المتأخرين من {a} إلى {b} من عملاء التمويل بين {d1} و{d2}.",
    "Clients past due fell from {a} to {b} of financed clients between {d1} and {d2}.":
        "انخفضت نسبة العملاء المتأخرين من {a} إلى {b} من عملاء التمويل بين {d1} و{d2}.",
    "Clients past due held at {b} of financed clients between {d1} and {d2}.":
        "ثبتت نسبة العملاء المتأخرين عند {b} من عملاء التمويل بين {d1} و{d2}.",
    "{branch} holds {share} of all High alerts ({n} of {total}).": "يضم فرع {branch} نسبة {share} من جميع التنبيهات العالية ({n} من {total}).",
    "{product} has the highest alert rate: {rate} of its watched clients, against {avg} across the portfolio.":
        "لدى {product} أعلى نسبة تنبيهات: {rate} من عملائه تحت المراقبة، مقابل {avg} في المحفظة كلها.",
    "{c} of {n} alerts ({pct}) have been contacted so far; {k} kept their promise or plan.":
        "تم التواصل مع {c} من {n} تنبيهًا ({pct}) حتى الآن؛ ووفى {k} بوعدهم أو خطتهم.",
    "{w} clients are up to date and watched; {a} of them ({pct}) are High or Medium alerts.":
        "{w} عميلًا ملتزمون وتحت المراقبة؛ منهم {a} ({pct}) بتنبيه عالٍ أو متوسط.",
    "Call the {n} unpaid-today clients first": "اتصل أولًا بالعملاء الـ{n} غير المسددين اليوم",
    "{jod} JOD fell due on {date} and is still unpaid at 0 days past due.": "استحق {jod} دينار في {date} وما زال غير مسدد بلا أيام تأخر.",
    "Work the {n} alerts due within {d} days": "عالج التنبيهات الـ{n} المستحقة خلال {d} أيام",
    "Review {product} underwriting": "راجع معايير منح {product}",
    "{rate} of its watched clients are alerts, against {avg} across the portfolio.":
        "{rate} من عملائه تحت المراقبة لديهم تنبيه، مقابل {avg} في المحفظة كلها.",
    "Brief {branch} on its {n} High alerts": "أطلع فرع {branch} على تنبيهاته العالية الـ{n}",
    "{share} of all High alerts sit in this one branch.": "{share} من جميع التنبيهات العالية في هذا الفرع وحده.",
    "Upload next month's sheet": "حمّل كشف الشهر القادم",
    "Trends, KPI changes and risk movement appear after the second monthly Retail DATA sheet; credit risk uploads it in Settings.":
        "تظهر الاتجاهات وتغيّرات المؤشرات وحركة المخاطر بعد كشف Retail DATA الشهري الثاني؛ تحمّله إدارة مخاطر الائتمان من الإعدادات.",
    "Contact the {n} alerts nobody has reached": "تواصل مع التنبيهات الـ{n} التي لم يصلها أحد",
    "{pct} of alerts have no contact logged yet.": "{pct} من التنبيهات بلا أي تواصل مسجل بعد.",
    "Clear the {n} follow-ups due today": "أنجز مهام المتابعة الـ{n} المستحقة اليوم",
    "Promises to check, call-backs and escalations; {o} are overdue.": "وعود للتحقق منها ومعاودة اتصال وتصعيد؛ {o} منها متأخرة.",
    "Read the drivers behind the alerts": "اطّلع على أسباب التنبيهات",
    "Insights shows why clients were flagged, how well the model targets them and the measured effect.":
        "تعرض التحليلات سبب تنبيه العملاء ودقة استهداف النموذج لهم والأثر المقيس.",
    "Open Alerts": "فتح التنبيهات", "Open Insights": "فتح التحليلات", "Open Settings": "فتح الإعدادات",
    "Open Follow-up": "فتح المتابعة", "Open its alerts": "فتح تنبيهاته",
    # charts, tables and empty states
    "Show as table": "عرض كجدول", "Measure": "المقياس", "Clients": "العملاء", "clients": "عميل",
    "Select to open its alerts": "اختر لفتح تنبيهاته", "Trend across monthly sheets": "الاتجاه عبر الكشوف الشهرية",
    "Share of financed clients on each imported REPORT_DATE. Each panel has its own scale; hover a date for its value.":
        "نسبة عملاء التمويل في كل REPORT_DATE مستورد. لكل لوحة مقياسها الخاص؛ مرّر فوق التاريخ لرؤية قيمته.",
    "Moved to collections (past due)": "أُحيلوا إلى التحصيل (متأخرون)", "Unpaid on the report date (0 days)": "غير مسدد في تاريخ التقرير (0 يوم)",
    "Financed clients": "عملاء التمويل", "First sheet: no trend yet": "الكشف الأول: لا اتجاه بعد",
    "After the next monthly Retail DATA upload this card shows, for every REPORT_DATE, the share of clients moved to collections and the share unpaid on the report date, and every KPI above shows its change.":
        "بعد تحميل كشف Retail DATA الشهري القادم تعرض هذه البطاقة، لكل REPORT_DATE، نسبة العملاء المحالين إلى التحصيل ونسبة غير المسددين في تاريخ التقرير، ويُظهر كل مؤشر أعلاه تغيّره.",
    "Where the risk is: branches": "أين تتركز المخاطر: الفروع",
    "Rank branches by alerted clients or by the JOD they owe": "رتّب الفروع حسب العملاء المنبَّه عليهم أو حسب ما يدينون به بالدينار",
    "Top 10 branches. Select a branch to open its alerts.": "أعلى 10 فروع. اختر فرعًا لفتح تنبيهاته.",
    "High + Medium alerts by branch": "التنبيهات العالية والمتوسطة حسب الفرع", "No alerts.": "لا توجد تنبيهات.",
    "Exposure of alerted clients by branch, JOD": "تعرّض العملاء المنبَّه عليهم حسب الفرع، بالدينار",
    "No exposure from alerted clients.": "لا تعرّض من العملاء المنبَّه عليهم.", "Exposure, JOD": "التعرّض، بالدينار",
    "Product mix": "مزيج المنتجات",
    "Rank products by alerted clients or by the JOD alerted clients owe on them":
        "رتّب المنتجات حسب العملاء المنبَّه عليهم أو حسب ما يدينون به عليها بالدينار",
    "High + Medium alerts by SUB_TYPE; the table adds each product's alert rate.":
        "التنبيهات العالية والمتوسطة حسب SUB_TYPE؛ ويضيف الجدول نسبة التنبيه لكل منتج.",
    "High + Medium alerts by SUB_TYPE": "التنبيهات العالية والمتوسطة حسب SUB_TYPE",
    "Exposure of alerted clients by SUB_TYPE, JOD": "تعرّض العملاء المنبَّه عليهم حسب SUB_TYPE، بالدينار",
    "Alert rate": "نسبة التنبيه", "Outcome funnel": "مسار النتائج",
    "From alert to a kept commitment: each step counts the alerted clients who reached it.":
        "من التنبيه إلى الالتزام المُوفى به: كل خطوة تعدّ العملاء المنبَّه عليهم الذين بلغوها.",
    "Step": "الخطوة", "Share of alerts": "النسبة من التنبيهات", "Alerts (High + Medium)": "التنبيهات (عالية + متوسطة)",
    "Contacted": "تم التواصل", "Promised to pay or agreed a plan": "وعد بالسداد أو اتفق على خطة",
    "Kept the promise or plan": "وفى بالوعد أو الخطة", "Risk mix": "مزيج المخاطر",
    "Clients on both sheets: their level on the previous sheet and now.": "العملاء الموجودون في الكشفين: مستواهم في الكشف السابق والآن.",
    "Share of clients who owe the bank, by level, on this sheet. Movement appears after the next sheet.":
        "نسبة العملاء المدينين للبنك حسب المستوى في هذا الكشف. تظهر الحركة بعد الكشف القادم.",
    "Level": "المستوى", "Previous sheet": "الكشف السابق", "This sheet": "هذا الكشف", "Already late": "متأخر بالفعل",
    "No scored clients yet.": "لا يوجد عملاء مقيَّمون بعد.",
    # collectors' dashboard
    "Your customers. Nabd watches customers who are up to date and alerts you when their payment patterns change, so you can help before a payment is missed.":
        "عملاؤك. يراقب نبض العملاء الملتزمين وينبهك عند تغيّر أنماط سدادهم، لتساعدهم قبل أن يفوتهم قسط.",
    "Open alerts whose next payment falls inside the urgent window.": "التنبيهات المفتوحة التي يقع قسطها القادم ضمن الفترة العاجلة.",
    "Nothing urgent right now.": "لا شيء عاجل الآن.",
    # Early-warning workflow results: dashboard card, Insights, Appian branch tasks, client page
    "Workflow": "مسار المتابعة",
    "The early-warning workflow for this client: Awn call, WhatsApp reminder or branch task in Appian, then the result that feeds the Nabd risk analysis":
        "مسار الإنذار المبكر لهذا العميل: اتصال عون أو تذكير واتساب أو مهمة للفرع في Appian، ثم النتيجة التي تغذّي تحليل مخاطر نبض",
    "Awn call started": "بدأ اتصال عون", "Waiting for the due date": "بانتظار تاريخ الاستحقاق", "Open branch task": "مهمة فرع مفتوحة",
    "Reschedule": "إعادة جدولة", "Change Due Date": "تغيير تاريخ الاستحقاق", "Postpone": "تأجيل", "Grace Period": "فترة سماح",
    "Branch deadline": "مهلة الفرع", "Started": "البدء",
    "Nabd records the branch answer for every task as soon as it opens; team leads and credit risk can also close a task here.":
        "يسجّل نبض ردّ الفرع لكل مهمة فور فتحها؛ ويمكن لقادة الفرق وإدارة مخاطر الائتمان إغلاق المهمة هنا أيضًا.",
    "Every closed branch task, all branches: the same numbers as Insights and the Dashboard":
        "كل مهام الفروع المغلقة في جميع الفروع: الأرقام نفسها في التحليلات ولوحة المعلومات",
    "Branch results": "نتائج الفروع", "at the branch": "في الفرع", "Action taken by type": "الإجراءات المتخذة حسب النوع",
    "average": "بمتوسط",
    "Whole percentages add up to 100: Not paid is rounded, Paid and Action taken share the rest, so Commitment = Paid + Action taken.":
        "النسب الصحيحة مجموعها 100: تُقرَّب نسبة غير المسدد، ويتقاسم المسدد والإجراء المتخذ الباقي، فيكون الالتزام = المسدد + الإجراء المتخذ.",
    "Commitment (paid + action taken)": "الالتزام (مسدد + إجراء متخذ)", "results": "نتيجة",
    "Every installment Awn called about, once it has a result: paid, action taken by the branch, or not paid. Same numbers as Insights, all branches.":
        "كل قسط اتصل عون بشأنه بعد أن تصبح له نتيجة: مسدد، أو إجراء اتخذه الفرع، أو غير مسدد. الأرقام نفسها في التحليلات، لجميع الفروع.",
    "Early-warning results": "نتائج الإنذار المبكر",
    "What happened after Awn called: paid, an action agreed at the branch, or not paid. These results feed the Nabd risk analysis.":
        "ما حدث بعد اتصال عون: سداد، أو إجراء متفق عليه في الفرع، أو عدم سداد. تغذّي هذه النتائج تحليل مخاطر نبض.",
    "all branches": "جميع الفروع", "Commitment = (paid + action taken) ÷ all results": "الالتزام = (مسدد + إجراء متخذ) ÷ كل النتائج",
    "payment commitment": "التزام بالسداد", "actions taken": "إجراء متخذ", "No results yet": "لا نتائج بعد",
    "All channels": "كل القنوات", "Channel": "القناة", "By branch_code on Insights": "حسب branch_code في التحليلات",
    # Kill switch
    "Kill switch": "مفتاح الإيقاف الطارئ", "Model ON": "النموذج يعمل", "Model OFF": "النموذج متوقف",
    "Turn the model off": "إيقاف النموذج", "Turn the model on": "تشغيل النموذج",
    "Only the credit risk team can change it.": "فريق مخاطر الائتمان وحده يمكنه تغييره.",
    "Off stops the model at once: no scoring, retraining, Retail DATA import, Awn calls, WhatsApp reminders, daily workflow or Jev requests start, from the app or the scheduled tasks. Scores already made stay visible; results Awn and Appian send back are still recorded. On resumes normal operation.":
        "الإيقاف يوقف النموذج فورًا: لا يبدأ أي تقييم أو إعادة تدريب أو استيراد لبيانات Retail DATA أو اتصالات عون أو تذكيرات واتساب أو سير العمل اليومي أو طلبات Jev، من التطبيق أو من المهام المجدولة. تبقى التقييمات السابقة ظاهرة، وتُسجَّل النتائج التي يرسلها عون وAppian. التشغيل يعيد العمل الطبيعي.",
    "Turn the model off? No predictions or automated actions will run until it is turned back on.":
        "إيقاف النموذج؟ لن تعمل أي تنبؤات أو إجراءات آلية حتى يُعاد تشغيله.",
    "Turn the model back on? Scoring, Awn and Jev will run again.": "إعادة تشغيل النموذج؟ سيعود التقييم وعون وJev للعمل.",
    "The kill switch has stopped predictions and automated actions. Scores shown are from the last run.":
        "أوقف مفتاح الإيقاف الطارئ التنبؤات والإجراءات الآلية. التقييمات المعروضة من آخر تشغيل.",
    "Model ON: scoring, retraining, Awn and Jev run again.": "النموذج يعمل: عاد التقييم وإعادة التدريب وعون وJev للعمل.",
    "Model OFF: no scoring, retraining, Awn calls, WhatsApp reminders or Jev requests will start.":
        "النموذج متوقف: لن يبدأ أي تقييم أو إعادة تدريب أو اتصالات عون أو تذكيرات واتساب أو طلبات Jev.",
    "Not saved: the kill switch is unchanged.": "لم يُحفظ: مفتاح الإيقاف الطارئ لم يتغير.",
    "Wrong password: the kill switch is unchanged.": "كلمة المرور غير صحيحة: مفتاح الإيقاف الطارئ لم يتغير.",
    "Your password, to confirm it is you": "كلمة المرور الخاصة بك، للتأكد من هويتك",
    "Dual control: two people approve every change, you and a second Credit Risk user or Team Lead.":
        "رقابة مزدوجة: يوافق شخصان على كل تغيير، أنت ومستخدم ثانٍ من إدارة المخاطر الائتمانية أو قائد فريق.",
    "Second approver: username": "الموافق الثاني: اسم المستخدم", "Second approver: password": "الموافق الثاني: كلمة المرور",
    "The second approver must be a different Credit Risk user or Team Lead: the kill switch is unchanged.":
        "يجب أن يكون الموافق الثاني مستخدمًا آخر من إدارة المخاطر الائتمانية أو قائد فريق: مفتاح الإيقاف الطارئ لم يتغير.",
    "The second approver's password is wrong: the kill switch is unchanged.":
        "كلمة مرور الموافق الثاني غير صحيحة: مفتاح الإيقاف الطارئ لم يتغير.",
})


def t(text, lang):
    return AR.get(text, text) if lang == "ar" else text
