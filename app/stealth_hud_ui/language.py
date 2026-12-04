"""Application language preference, independent of the compositor."""
from pathlib import Path
import os
import tempfile

from gi.repository import GLib

PATH = Path(GLib.get_user_config_dir()) / "stealth-hud" / "ui-language"


def read_language():
    try:
        return "ar" if PATH.read_text(encoding="utf-8").strip() == "ar" else "en"
    except (OSError, UnicodeError):
        return "en"


LANGUAGE = read_language()


def save_language(language):
    if language not in ("ar", "en"):
        raise ValueError("Unknown language")
    PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=PATH.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(language + "\n")
            stream.flush()
            os.replace(temporary, PATH)
        finally:
            temporary.unlink(missing_ok=True)


def tr(message):
    return ARABIC.get(message, message) if LANGUAGE == "ar" else message


ARABIC = dict(line.split("|", 1) for line in """
Candidate Profile / CV (.md / .txt)|ملف المرشح / السيرة الذاتية (.md / .txt)
Choose Candidate Profile File|اختَر ملف المرشح
Role & Interview Notes (.md / .txt)|ملاحظات الوظيفة والمقابلة (.md / .txt)
Choose Role & Interview Notes File|اختَر ملف ملاحظات الوظيفة والمقابلة
Inline Role & Interview Notes|ملاحظات الوظيفة والمقابلة المكتوبة هنا
Inline Notes|الملاحظات المكتوبة هنا
English Level|مستوى الإنجليزية
B1/B2 Plain Spoken|إنجليزية محكية بسيطة (B1/B2)
Natural C1|إنجليزية محكية طبيعية (C1)
Show 1-Line Question Simplifier|اعرض تبسيط السؤال في سطر واحد
Simplifier Language|لغة تبسيط السؤال
Speakable Cues (3 Lines)|تلميحات سهلة النطق (3 سطور)
Concise Spoken|إجابة شفهية مختصرة
Context Budget|حدود نص السياق
This CLI command needs stdin to accept the full context.|أمر التشغيل ده يحتاج الإدخال القياسي لاستقبال السياق كاملًا.
Context exceeds the limit. Only text within the listed limits is sent.|النص تجاوز الحد. هيتبعت بس الجزء اللي جوّه الحدود الموضّحة.
{path} · {count} characters|{path} · ‏{count} حرف
Arabic|العربية
Profile: {count} / {limit}|ملف المرشح: {count} / {limit}
Role Notes: {count} / {limit}|ملاحظات الوظيفة: {count} / {limit}
Highlight Key Terms & Opening|تمييز الخلاصة والمصطلحات
Quick Refine|تحسين سريع للإجابة
Shorter|اختصر
Deeper|تفاصيل أكثر
My Project|مثال من مشروعي
Generate an answer before refining it.|أنشئ إجابة قبل تحسينها.
Answer Backend|محرّك الإجابات
API (Gemini / Groq)|واجهة API ‏(Gemini / Groq)
ChatGPT (Codex CLI)|‏ChatGPT ‏(سطر أوامر Codex)
Antigravity CLI|سطر أوامر Antigravity
Custom CLI|أداة سطر أوامر مخصّصة
CLI Model (Optional)|نموذج سطر الأوامر (اختياري)
CLI Model|نموذج الأداة
Custom CLI Model|نموذج أداة مخصّص
Default (CLI Config)|الافتراضي (إعداد الأداة)
None (Disabled)|بدون (معطّل)
Custom…|مخصّص…
Custom Gemini Model|نموذج Gemini مخصّص
Custom Fallback Gemini Model|نموذج Gemini احتياطي مخصّص
Refresh Models|تحديث النماذج
Refreshing models…|جاري تحديث النماذج…
CLI model saved.|تم حفظ نموذج الأداة.
Enter a valid CLI model ID.|أدخل معرّفًا صالحًا لنموذج الأداة.
Could not refresh CLI models.|تعذّر تحديث قائمة نماذج الأداة.
CLI Command Template (Optional Override)|قالب أمر التشغيل (تجاوز اختياري)
Ready|جاهز
Not found|غير موجود
Check setup|راجع الإعدادات
Unavailable|غير متاح
Daily Provider Usage (UTC)|الاستخدام اليومي للمزوّدين (UTC)
Groq remaining: {requests} requests, {tokens} tokens. Audio: {seconds:.1f} s. Gemini: {count} local requests.|المتبقي في Groq: ‏{requests} طلب، ‏{tokens} رمز. الصوت: {seconds:.1f} ثانية. طلبات Gemini المحلية: {count}.
Save your Gemini API key before generating answers.|احفظ مفتاح Gemini قبل إنشاء الإجابات.
Save your Groq API key before starting.|احفظ مفتاح Groq قبل بدء الاستماع.
Enter a Groq API key to test the connection.|أدخل مفتاح Groq لاختبار الاتصال.
The selected answer CLI was not found.|أداة سطر الأوامر المختارة غير موجودة.
The selected answer CLI does not support screen images.|أداة سطر الأوامر المختارة لا تدعم صور الشاشة.
Enter a valid CLI command template.|أدخل قالبًا صالحًا لأمر التشغيل.
The Codex CLI template must use read-only exec.|يجب أن يستخدم قالب Codex الأمر exec في وضع القراءة فقط.
The Antigravity CLI template must use sandboxed plan mode.|يجب أن يستخدم قالب Antigravity وضع التخطيط المعزول.
Antigravity CLI requires deny rules for commands and file access.|تتطلب أداة Antigravity قواعد منع لتشغيل الأوامر والوصول إلى الملفات.
The answer CLI reported an error. Check its sign-in and settings.|أبلغت أداة سطر الأوامر عن خطأ. راجع تسجيل الدخول والإعدادات.
Could not read the answer CLI version.|تعذّرت قراءة إصدار أداة سطر الأوامر.
Could not start the selected answer CLI.|تعذّر تشغيل أداة سطر الأوامر المختارة.
Could not prepare the image for the answer CLI.|تعذّر تجهيز الصورة لأداة سطر الأوامر.
The answer CLI returned no text.|لم تُرجع أداة سطر الأوامر أي نص.
The answer CLI returned too much output.|تجاوزت مخرجات أداة سطر الأوامر الحد المسموح.
The answer CLI did not respond in time.|لم تستجب أداة سطر الأوامر في الوقت المحدّد.
Could not test the AI provider connections.|تعذّر اختبار الاتصالات بمزوّدي الذكاء الاصطناعي.
Groq and the answer CLI checks succeeded.|نجح التحقق من Groq وأداة سطر الأوامر.
Pre-Flight|الفحص المسبق
Run Pre-Flight Check|شغّل الفحص المسبق
Pre-Flight Check|الفحص المسبق
Running checks…|جارٍ إجراء الفحوصات…
Checks complete.|اكتملت الفحوصات.
Pass|ناجح
Warn|تنبيه
Fail|فشل
Mutter & Daemon|‏Mutter وخدمة GNOME
Mutter patch and teleprompter viewport are active.|تعديل Mutter ومساحة عرض شريط التلقين جاهزان.
Could not confirm the Mutter patch or teleprompter viewport.|تعذّر التحقق من تعديل Mutter أو مساحة عرض شريط التلقين.
The GNOME Shell extension is disconnected.|إضافة GNOME Shell غير متصلة.
PipeWire Audio|صوت PipeWire
Playback|صوت الجهاز
Microphone|الميكروفون
Could not complete the PipeWire capture check.|تعذّر إكمال فحص التقاط صوت PipeWire.
Could not find both the playback monitor and a physical microphone.|تعذّر العثور على مصدر صوت الجهاز والميكروفون الفعلي معًا.
{source} did not deliver enough PCM data.|لم يُرسل {source} بيانات صوت PCM كافية.
Both sources captured audio. The microphone is muted.|تم التقاط الصوت من المصدرَين. الميكروفون مكتوم.
Both sources captured audio. Microphone volume is unavailable.|تم التقاط الصوت من المصدرَين. مستوى الميكروفون غير متاح.
Both sources captured audio. Microphone volume is {volume}%.|تم التقاط الصوت من المصدرَين. مستوى الميكروفون {volume}٪.
Vosk Offline Voice-Follow|متابعة الصوت محليًا عبر Vosk
Vosk is available.|‏Vosk متاح.
Vosk or its offline model is unavailable.|‏Vosk أو نموذجه المحلي غير متاح.
Groq Speech Recognition|التعرّف على الكلام عبر Groq
Active Answer Backend|محرّك الإجابات النشط
No API key saved for this check.|لا يوجد مفتاح API محفوظ لهذا الفحص.
The pre-flight check timed out.|انتهت مهلة الفحص المسبق.
{provider} responded in {ms} ms.|استجاب {provider} خلال {ms} مللي ثانية.
Could not check the selected AI provider.|تعذّر فحص مزوّد الذكاء الاصطناعي المختار.
Windows|النوافذ
Teleprompter|شريط التلقين
Profiles & Rules|ملفات التعريف والقواعد
Stealth & Capture|الإخفاء والالتقاط
AI Companion|مساعد الذكاء الاصطناعي
Live AI Companion|مساعد الذكاء الاصطناعي المباشر
Audio from the selected sources goes to Groq for transcription. Transcripts and interview context go to the selected answer backend.|يُرسل الصوت من المصادر المختارة إلى Groq لتحويله إلى نص. ويُرسل النص وسياق المقابلة إلى محرّك الإجابات المختار.
Session|الجلسة
Start Listening|ابدأ الاستماع
Stop Listening|أوقف الاستماع
Live Actions|إجراءات الجلسة
AI Mode|وضع الذكاء الاصطناعي
Interview Mode (Humanized + .md Persona)|وضع المقابلة (أسلوب طبيعي + ملف السيرة)
Assessment Mode (Direct + Locked Teleprompter)|وضع التقييم (إجابات مباشرة + قفل التلقين)
Interview Mode|وضع المقابلة
Assessment Mode|وضع التقييم
Session Export & Review|تصدير ومراجعة الجلسة
Save Transcript (.md)|حفظ نص الجلسة (.md)
Review Performance|مراجعة الأداء
Review sends the transcript to the selected answer backend.|ترسل المراجعة نص الجلسة إلى محرّك الإجابات المختار.
Interview Review|مراجعة المقابلة
Save Review (.md)|حفظ المراجعة (.md)
Transcript saved.|تم حفظ نص الجلسة.
Review saved.|تم حفظ المراجعة.
Generating review…|جاري إعداد التقييم…
No transcript entries to save yet.|لا يوجد نص مسجّل للحفظ بعد.
No transcript entries to review yet.|لا يوجد نص مسجّل للمراجعة بعد.
Gemini returned no review.|لم يُرجع Gemini تقييمًا.
Gemini returned an invalid review.|أرجع Gemini مراجعة بتنسيق غير صالح.
Could not save the transcript.|تعذّر حفظ نص الجلسة.
Could not save the review.|تعذّر حفظ المراجعة.
Could not generate the interview review.|تعذّر إنشاء مراجعة المقابلة.
Save your Gemini API key before requesting a review.|احفظ مفتاح Gemini API قبل طلب المراجعة.
Answer Now|أجب الآن
AI: Answer Now|الذكاء الاصطناعي: أجب الآن
AI: Solve Screen|الذكاء الاصطناعي: حل الشاشة
AI: Switch Answer Style|الذكاء الاصطناعي: تبديل أسلوب الإجابة
Solve Screen|حل الشاشة
Capturing screen for AI…|جاري التقاط الشاشة للذكاء الاصطناعي…
Could not capture screen for AI.|تعذّر التقاط الشاشة للذكاء الاصطناعي.
Could not prepare the screen for Gemini.|تعذّر تجهيز الشاشة لـGemini.
Save your Gemini API key before solving the screen.|احفظ مفتاح Gemini API قبل تحليل الشاشة.
Reading screen text…|جاري قراءة نص الشاشة…
Using Gemini vision for screen image…|استخدام رؤية Gemini لصورة الشاشة…
No readable text found on screen. Install tesseract or save a Gemini API key.|لم يُعثر على نص مقروء في الشاشة. ثبّت tesseract أو احفظ مفتاح Gemini API.
Answer style: {style}|أسلوب الإجابة: {style}
Clear History|امسح السجل
Recent Transcript|آخر نص مسجّل
Interviewer|المُحاوِر
You|أنت
API Keys (Saved Locally)|مفاتيح API (محفوظة محليًا)
Groq API Key|مفتاح Groq API
Gemini API Key|مفتاح Gemini API
API Connections|اتصالات API
Save Keys|احفظ المفاتيح
Test Connection|اختبر الاتصال
Model & Trigger Settings|إعدادات النماذج وطريقة بدء الإجابة
Settings changes apply the next time you start listening.|تسري تغييرات الإعدادات عند بدء الاستماع مرة أخرى.
Gemini Model|نموذج Gemini
Answer Style|أسلوب الإجابة
Concise (Bullets)|مختصر (نقاط سريعة)
STAR (Behavioral)|منظم بأسلوب STAR (مواقف)
Technical Deep Dive|تقني تفصيلي
Fallback Gemini Model|نموذج Gemini الاحتياطي
Use Groq Backup on Rate Limit|استخدام Groq كبديل تلقائي عند حد الطلبات
Switched to fallback model…|تم التحويل إلى النموذج الاحتياطي…
Switched to Groq backup model…|تم التحويل إلى بديل Groq الاحتياطي…
Fallback model saved.|تم حفظ النموذج الاحتياطي.
Enter a valid Groq model ID.|أدخل مُعرّفًا صالحًا لنموذج Groq.
Groq returned an invalid answer stream.|أرجع Groq بث إجابة بتنسيق غير صالح.
Groq STT Model|نموذج Groq لتحويل الكلام إلى نص
Trigger Mode|طريقة بدء الإجابة
Auto on Interviewer Pause|تلقائي عند توقف المُحاوِر عن الكلام
Manual (“Answer Now” Only)|يدوي (بزر «أجب الآن» فقط)
Listen to My Mic for Context|استمع إلى المايك لإضافة كلامي إلى السياق
Auto-Show Teleprompter on Answer|أظهر شريط التلقين تلقائيًا عند الإجابة
Pause Detection (ms)|مدة التوقف عن الكلام (ملّي ثانية)
Voice-Follow Auto-Scroll|التمرير التلقائي مع الكلام
Reading Speed (WPM)|سرعة القراءة (كلمة في الدقيقة)
Requires Listen to My Mic for Context.|يتطلّب تفعيل الاستماع إلى المايك لإضافة كلامك إلى السياق.
Interview Context (Role / Resume Notes)|سياق المقابلة (الوظيفة أو ملاحظات السيرة الذاتية)
Interview Context (Profile & Job Guide)|سياق المقابلة (ملفك الشخصي وتفاصيل الوظيفة)
Interview Context|سياق المقابلة
Context File (.md / .txt)|ملف السياق (.md / .txt)
Candidate Profile & Projects (.md / .txt)|ملف معلوماتك ومشاريعك (.md / .txt)
Job Description & Guide (.md / .txt)|ملف تفاصيل الوظيفة والتوجيه (.md / .txt)
Choose File…|اختر ملفًا…
Choose a Context File|اختر ملف سياق
Choose Profile & Projects File|اختر ملف معلوماتك ومشاريعك
Choose Job Description & Guide File|اختر ملف تفاصيل الوظيفة والتوجيه
Additional Profile Notes|ملاحظات إضافية عنك وعن مشاريعك
Extra Personal or Project Notes|ملاحظات شخصية أو للمشاريع (اختياري)
Supported Files|الملفات المدعومة
All Files|كل الملفات
Clear|مسح
No file selected|لم يتم اختيار ملف
{path} · {count} characters loaded|{path} · تم تحميل {count} حرفًا
Could not read the selected context file.|تعذّرت قراءة ملف السياق المحدّد.
The selected context file was not found.|ملف السياق المحدّد غير موجود.
The selected context file exceeds 512 KiB.|حجم ملف السياق المحدّد أكبر من 512 كيبيبايت.
The selected context file must be UTF-8 text.|لازم يكون ملف السياق المحدّد نصًا بترميز UTF-8.
Role and Resume Notes|الوظيفة وملاحظات السيرة الذاتية
Save Context|احفظ السياق
Could not load AI Companion settings.|تعذّر تحميل إعدادات المساعد.
Could not load AI Companion keys.|تعذّر تحميل مفاتيح المساعد.
Could not load AI Companion settings or keys.|تعذّر تحميل إعدادات المساعد أو مفاتيحه.
Could not save the AI Companion keys.|تعذّر حفظ مفاتيح المساعد.
Could not save the AI Companion settings.|تعذّر حفظ إعدادات المساعد.
API keys saved locally.|تم حفظ مفاتيح API محليًا.
Enter a valid Gemini model ID.|أدخل مُعرّفًا صالحًا لنموذج Gemini.
Gemini model saved.|تم حفظ نموذج Gemini.
Interview context is limited to {count} characters.|الحد الأقصى لسياق المقابلة هو {count} حرفًا.
Interview context saved.|تم حفظ سياق المقابلة.
Enter both API keys to test the connection.|أدخل مفتاحَي API لاختبار الاتصال.
Could not test the API connections.|تعذّر اختبار اتصالات API.
Groq and Gemini connections succeeded.|نجح الاتصال بـGroq وGemini.
The system Python httpx package is unavailable.|حزمة httpx غير متاحة في Python النظام.
{provider} rejected the API key or access to the model.|رفض {provider} مفتاح API أو صلاحية الوصول إلى النموذج.
{provider} rate limit reached. Try again in {seconds} seconds.|تم بلوغ حد الطلبات لدى {provider}. حاول مجددًا بعد {seconds} ثانية.
{provider} rate limit reached. Try again shortly.|تم بلوغ حد الطلبات لدى {provider}. حاول مرة أخرى بعد قليل.
{provider} returned HTTP {status}.|أرجع {provider} رمز HTTP ‏{status}.
{provider} did not respond in time.|لم يردّ {provider} في الوقت المحدد.
Could not connect to {provider}.|تعذّر الاتصال بـ{provider}.
Groq returned an invalid transcript.|أرجع Groq نصًا بتنسيق غير صالح.
Gemini returned an invalid answer stream.|أرجع Gemini بث إجابة بتنسيق غير صالح.
Gemini returned no answer.|لم يُرجع Gemini إجابة.
Connect the Teleprompter before starting the AI Companion.|وصّل شريط التلقين قبل بدء تشغيل المساعد.
Save both API keys before starting.|احفظ مفتاحَي API قبل البدء.
Connecting to audio…|جاري الاتصال بالصوت…
Start Quiet on Login (Standby)|البدء في وضع السكون عند تسجيل الدخول
Could not start the AI Companion.|تعذّر بدء تشغيل المساعد.
Could not find the PipeWire audio devices.|تعذّر العثور على أجهزة الصوت في PipeWire.
Select a playback device in Sound Settings before starting.|اختر جهاز إخراج من إعدادات الصوت قبل البدء.
Select a microphone in Sound Settings or turn off microphone context.|اختر ميكروفونًا من إعدادات الصوت أو أوقِف استخدام المايك لإضافة كلامك إلى السياق.
The PipeWire recording stream ended.|انتهى بث التسجيل من PipeWire.
Audio device switched — Listening…|تم تبديل جهاز الصوت — جاري الاستماع…
Reconnecting audio…|جاري إعادة الاتصال بالصوت…
Could not start pw-record.|تعذّر تشغيل pw-record.
Listening…|جاري الاستماع…
Transcribing…|جاري تحويل الكلام إلى نص…
No interviewer speech yet.|لسه مفيش كلام من المُحاوِر.
Streaming Answer…|جاري بث الإجابة…
AI Answer|إجابة الذكاء الاصطناعي
The Teleprompter could not display the answer.|تعذّر عرض الإجابة على شريط التلقين.
Appearance & Language|المظهر واللغة
App Language|لغة التطبيق
Close and reopen Stealth HUD to apply the language.|أغلق Stealth HUD وافتحه لتطبيق اللغة.
Could not save the language preference.|تعذّر حفظ تفضيل اللغة.
Active Profile|ملف التعريف النشط
About Stealth HUD|عن Stealth HUD
Main Menu|القائمة الرئيسية
Reload Config|إعادة تحميل الإعدادات
Panic: Interview Mode|الطوارئ: وضع المقابلة
Live Share Preview|معاينة المشاركة المباشرة
Open Live Share Preview|فتح معاينة المشاركة المباشرة
Sharing Active|المشاركة نشطة
Idle|خامل
Disconnected|غير متصل
Configuration could not be loaded. Check config.json.|تعذّر تحميل الإعدادات. تحقق من config.json.
The Stealth HUD extension is disconnected.|إضافة Stealth HUD غير متصلة.
This session is using stock Mutter. Stealth controls are unavailable.|الجلسة تستخدم Mutter الرسمي. عناصر الإخفاء غير متاحة.
Open Config Folder|فتح مجلد الإعدادات
Open Extensions|فتح الإضافات
Open Folder|فتح المجلد
Retry|إعادة المحاولة
Copied to clipboard|تم النسخ إلى الحافظة
Screenshot captured|تم التقاط صورة للشاشة
No screenshot was captured.|لم تُلتقط صورة للشاشة.
The extension could not capture the screen.|تعذّر على الإضافة التقاط الشاشة.
The extension could not apply this action.|تعذّر على الإضافة تنفيذ هذا الإجراء.
The folder could not be opened.|تعذّر فتح المجلد.
The config folder is not available.|مجلد الإعدادات غير متاح.
Could not save the configuration file.|تعذّر حفظ ملف الإعدادات.
That window’s exclusion could not be changed.|تعذّر تغيير استبعاد هذه النافذة.
Enable stealth-hud@local in GNOME Extensions.|فعّل stealth-hud@local من تطبيق إضافات GNOME.
Panic Mode requires the Phase 4 extension update. The Shell shortcut is also available.|وضع الطوارئ يحتاج تحديث إضافة المرحلة الرابعة. يمكنك أيضًا استخدام اختصار GNOME Shell.
Switch to the target window now. Capture starts in 3 seconds.|انتقل إلى النافذة المطلوبة الآن. يبدأ الالتقاط بعد ٣ ثوانٍ.
Reload Saved Configuration?|إعادة تحميل الإعدادات المحفوظة؟
Unsaved note edits will be discarded.|ستُفقد تعديلات الملاحظات غير المحفوظة.
Reload|إعادة التحميل
Cancel|إلغاء
Controls for the Stealth HUD GNOME extension.|عناصر التحكم في إضافة Stealth HUD لسطح مكتب GNOME.
Session Controls|عناصر تحكم الجلسة
Quick Actions|إجراءات سريعة
Share Preview|معاينة المشاركة
Open Windows|النوافذ المفتوحة
Search by title or app ID|ابحث بعنوان النافذة أو معرّف التطبيق
No Windows to Show|لا توجد نوافذ للعرض
Open a window or change the search filter.|افتح نافذة أو غيّر عبارة البحث.
Untitled Window|نافذة بلا عنوان
Unknown Application|تطبيق غير معروف
Focused|نشطة
Locked (Self)|مقفلة (التطبيق نفسه)
Rule: {name}|القاعدة: {name}
Live Controls|عناصر التحكم المباشر
Show Camera Teleprompter|إظهار شريط التلقين عند الكاميرا
Show on Login|إظهار تلقائيًا عند تسجيل الدخول
Viewport Budget|سعة مساحة العرض
Waiting for viewport data|في انتظار بيانات مساحة العرض
Viewport capacity is unavailable|سعة مساحة العرض غير متاحة
Notes and Stream Navigation|التنقّل في الملاحظات والبث
Previous Card|البطاقة السابقة
Next Card|البطاقة التالية
Return to Notes|الرجوع للملاحظات
Stream|بث
Notes|ملاحظات
{lines} lines × {chars} chars (~{total} chars) · {mode} mode|{lines} سطر × {chars} حرف (حوالي {total} حرف) · وضع {mode}
{width} × {height} px|{width} × {height} بكسل
Layout & Appearance|التخطيط والمظهر
Position|الموضع
Top (Under Camera)|أعلى الشاشة (تحت الكاميرا)
Custom (Pinned Anywhere)|مخصّص (مثبّت في أي مكان)
X Position (px)|الموضع الأفقي X (بكسل)
Y Position (px)|الموضع الرأسي Y (بكسل)
Pinned Position|الموضع المثبّت
Drag the top bar of the teleprompter on screen to pin it anywhere|اسحب الشريط العلوي للتليبرومتر على الشاشة لتثبيته في أي مكان
Save Pinned Position|حفظ الموضع المثبّت
Reset to Top|إرجاع لأعلى الشاشة
Alignment|المحاذاة
Center (Under Camera)|في المنتصف (تحت الكاميرا)
Full Width|العرض الكامل
Left|يسار
Right|يمين
Use Percentage Width|العرض بالنسبة المئوية
Width (px)|العرض (بكسل)
Width (%)|العرض (٪)
Height (px)|الارتفاع (بكسل)
Font Size (px)|حجم الخط (بكسل)
Line Height|ارتفاع السطر
Background Opacity|عتامة الخلفية
Text Padding|هوامش النص الداخلية
Top|أعلى
Bottom|أسفل
Click-Through Mode|السماح بالنقر عبر الشريط
Save Pending Layout Changes|حفظ تغييرات التخطيط
Save Layout|حفظ التخطيط
Notes Folder|مجلد الملاحظات
Local Notes Folder|مجلد الملاحظات المحلي
Choose…|اختيار…
Use Default|استخدام الافتراضي
Note Cards|بطاقات الملاحظات
Use hyphens or asterisks for bullets. Save to apply card edits.|استخدم الشرطات أو النجوم للتعداد. احفظ لتطبيق تعديلات البطاقات.
Selected Card|البطاقة المختارة
Card Title|عنوان البطاقة
Manage Cards|إدارة البطاقات
Add|إضافة
Delete|حذف
Move Up|نقل لأعلى
Move Down|نقل لأسفل
Apply Cards|تطبيق البطاقات
Save Cards|حفظ البطاقات
Select on HUD|عرض في شريط التلقين
New Card|بطاقة جديدة
Untitled Card|بطاقة بلا عنوان
Unsupported Card|بطاقة غير مدعومة
The notes file changed outside this window. Reload Config before editing again.|اتغيّر ملف الملاحظات خارج النافذة. أعد تحميل الإعدادات قبل التعديل.
A card can contain up to 512 title characters and 32,768 body characters.|عنوان البطاقة حتى ٥١٢ حرفًا، ونصها حتى ٣٢٬٧٦٨ حرفًا.
Manage Profiles|إدارة ملفات التعريف
Profile to Edit|ملف التعريف المراد تعديله
Profiles|ملفات التعريف
New Profile|ملف تعريف جديد
Delete Custom Profile|حذف ملف تعريف مخصص
Delete Custom Profile?|حذف ملف التعريف المخصص؟
Off Mode|وضع الإيقاف
User auto-rules are disabled. Stealth HUD itself remains protected.|القواعد التلقائية معطّلة. يظل تطبيق Stealth HUD نفسه محميًا.
Auto-Exclusion Rules|قواعد الاستبعاد التلقائي
Add Rule|إضافة قاعدة
App ID|معرّف التطبيق
Title Substring|جزء من العنوان
Title Regex|تعبير نمطي للعنوان
Case Insensitive|تجاهل حالة الأحرف
Locked|مقفلة
Edit|تعديل
No Rules|لا توجد قواعد
Add a rule to match windows automatically.|أضف قاعدة لمطابقة النوافذ تلقائيًا.
Give the profile a unique name.|اختر اسمًا فريدًا لملف التعريف.
Profile name|اسم ملف التعريف
Create|إنشاء
A profile with this name already exists.|فيه ملف تعريف بالاسم ده بالفعل.
That profile has already been removed.|ملف التعريف اتحذف بالفعل.
That profile no longer exists.|ملف التعريف ده لم يعد موجودًا.
That rule changed outside this window. Reload Config to continue.|القاعدة اتغيّرت خارج النافذة. أعد تحميل الإعدادات للمتابعة.
That rule no longer exists.|القاعدة دي لم تعد موجودة.
Delete Rule?|حذف القاعدة؟
Edit Rule|تعديل القاعدة
Save Rule|حفظ القاعدة
Match a Window|مطابقة نافذة
Rule Type|نوع القاعدة
Pattern|النمط
Pattern Validation|التحقق من النمط
Pick from Open Windows…|اختيار من النوافذ المفتوحة…
Choose a window|اختر نافذة
Open windows are unavailable.|النوافذ المفتوحة غير متاحة.
Untitled|بلا عنوان
Unknown|غير معروف
Stealth Behavior|سلوك الإخفاء
Cursor Stealth Mode|وضع إخفاء المؤشر
Freeze (Recommended)|تجميد (موصى به)
Hide|إخفاء
Normal|عادي
Auto-Arm on Screen Share|تفعيل تلقائي عند مشاركة الشاشة
Notification Shield|حجب الإشعارات
Hide Excluded Windows from Overview & Alt+Tab|إخفاء النوافذ المستبعدة من النظرة العامة وAlt+Tab
Show Top Bar Indicator|إظهار مؤشر الشريط العلوي
Cloak Top Bar Indicator from Screen Share|إخفاء مؤشر الشريط العلوي عن مشاركة الشاشة
Local Security Border|الإطار المحلي
Enable Local-Only Border|تفعيل إطار يظهر محليًا فقط
Border Color|لون الإطار
Border Width (px)|عرض الإطار (بكسل)
Silent Screenshot|لقطة شاشة صامتة
Exclude Stealth Elements by Default|استبعاد العناصر المخفية افتراضيًا
Save Screenshots to Disk|حفظ لقطات الشاشة على القرص
Copy Screenshots to Clipboard|نسخ لقطات الشاشة إلى الحافظة
Save Directory|مجلد الحفظ
Capture Full Screen|التقاط الشاشة بالكامل
Capture Region|التقاط منطقة
Capture Active Window|التقاط النافذة النشطة
Capture|التقاط
Test Screen Share|اختبار مشاركة الشاشة
Inspect the video sent through the system screen sharing portal.|عاين الفيديو اللي بتبعته بوابة مشاركة الشاشة.
Keyboard Shortcuts|اختصارات لوحة المفاتيح
Recording Audio|صوت التسجيل
Records digital system audio in any profile. Start a new recording after turning it on.|يسجّل صوت النظام رقميًا في أي بروفايل. ابدأ تسجيل جديد بعد التشغيل.
Audio to Record|الصوت اللي هيتسجّل
System Audio|صوت الجهاز
System Audio + Microphone|صوت الجهاز + المايك
Recording Input|مدخل التسجيل
Turn On|تشغيل
Turn Off|إيقاف
System Input|مدخل الصوت الافتراضي
Use Recording Input as Default|استخدم مدخل التسجيل كافتراضي
Restore Microphone|ارجع للمايك
For apps without a microphone chooser. Start a new recording after changing this.|للتطبيقات اللي مفيهاش اختيار مايك. ابدأ تسجيل جديد بعد التغيير.
Checking audio…|جاري فحص الصوت…
Recording mix unavailable|مزيج التسجيل غير متاح
{name} is the default input|{name} هو المدخل الافتراضي
{name} is available|{name} متاح للتسجيل
Pin Above|ثبّت فوق النوافذ
Unpin|فك التثبيت
That window could not be pinned.|تعذّر تثبيت النافذة.
Recording mix needs to be turned off and on again|مزيج التسجيل محتاج إيقاف وتشغيل تاني
Recording mix is off|مزيج التسجيل متوقف
Recording in use by: {apps}|يتم التسجيل حاليًا بواسطة: {apps}
Audio Status Notice|ملاحظة حالة الصوت
An older recording mix is active. Turn it off and on when no recording is running to upgrade.|يوجد مزيج تسجيل قديم قيد التشغيل. أوقفه ثم شغّله عند عدم وجود تسجيل للترقية.
Your playback device changed. Turn the recording input off and on to follow the new output.|تغيّر جهاز التشغيل. أوقف مدخل التسجيل ثم شغّله ليتبع جهاز الإخراج الجديد.
Your physical microphone is at {pct}% in Sound Settings, so speech may sound quieter than system audio.|مستوى الميكروفون الفعلي في إعدادات الصوت هو {pct}%، لذلك قد يبدو صوتك أهدأ من صوت الجهاز.
Stop Recording Input?|إيقاف مدخل التسجيل؟
The following app is currently recording from this input: {apps}. Turning it off may interrupt the recording.|التطبيق التالي يسجّل حاليًا من هذا المدخل: {apps}. قد يؤدي إيقافه إلى مقاطعة التسجيل.
pactl is missing. Install pulseaudio-utils.|أداة pactl مش موجودة. ثبّت حزمة pulseaudio-utils.
Select a microphone in Sound Settings before enabling the mix.|اختار مايك من إعدادات الصوت قبل تشغيل المزيج.
Select a playback device in Sound Settings before enabling the mix.|اختار جهاز تشغيل من إعدادات الصوت قبل تشغيل المزيج.
The audio server did not respond.|خدمة الصوت ما ردتش.
Show Floating Quick Controls|إظهار زر الاختصارات العائم
Toggle Shared Pointer Freeze|تبديل تثبيت المؤشر في مشاركة الشاشة
Toggle Focused Window|تبديل إخفاء النافذة النشطة
Toggle Teleprompter|إظهار أو إخفاء شريط التلقين
Shrink Teleprompter|تصغير شريط التلقين
Expand Teleprompter|تكبير شريط التلقين
Previous Teleprompter Page|صفحة التلقين السابقة
Next Teleprompter Page|صفحة التلقين التالية
Enable the Stealth HUD extension with its compiled GSettings schema to edit shortcuts.|فعّل إضافة Stealth HUD مع مخطط GSettings لتعديل الاختصارات.
Reset to Defaults|استعادة الافتراضي
Rebind…|تغيير الاختصار…
Disabled|معطّل
Set Shortcut|تعيين اختصار
Press a key combination. Escape cancels and Backspace clears it.|اضغط مفاتيح الاختصار. زر Escape يلغي وBackspace يمسح.
Already assigned to {name}. Choose another shortcut.|الاختصار مستخدم بالفعل في {name}. اختر اختصارًا آخر.
Choose a Folder|اختر مجلدًا
Share a Screen to Preview|شارك شاشة لمعاينتها
Choose a screen in the system sharing dialog.|اختر شاشة من نافذة مشاركة النظام.
Live Preview Unavailable|المعاينة المباشرة غير متاحة
GStreamer or its system GI bindings are missing.|GStreamer أو روابط GI الخاصة به غير متاحة.
Install the Fedora PipeWire and GStreamer playback plugins to use this preview.|المعاينة تحتاج إضافات PipeWire وGStreamer في Fedora.
The desktop ScreenCast portal is unavailable.|بوابة مشاركة الشاشة غير متاحة.
Screen sharing was cancelled or denied.|تم إلغاء مشاركة الشاشة أو رفضها.
The desktop ScreenCast portal could not start the preview.|تعذّر على بوابة مشاركة الشاشة بدء المعاينة.
The portal did not return a screen share session.|بوابة المشاركة لم تُرجع جلسة مشاركة.
The system ended this screen share.|النظام أنهى مشاركة الشاشة.
The portal did not provide a video stream.|بوابة المشاركة لم توفّر بث فيديو.
The PipeWire stream could not be opened.|تعذّر فتح بث PipeWire.
The selected screen could not be played.|تعذّر عرض الشاشة المختارة.
The selected stream ended.|انتهى البث المختار.
The PipeWire video pipeline could not start.|تعذّر تشغيل مسار فيديو PipeWire.
Waiting for frames from the selected screen.|في انتظار إطارات الشاشة المختارة.
The screen stream returned an unsupported video layout.|بث الشاشة رجّع تنسيق فيديو غير مدعوم.
The configuration file is not valid UTF-8 JSON.|ملف الإعدادات مش JSON صالح بترميز UTF-8.
The active profile does not exist.|ملف التعريف النشط غير موجود.
Invalid title regular expression.|التعبير النمطي للعنوان غير صالح.
Invalid teleprompter padding.|هوامش شريط التلقين غير صالحة.
A locked rule cannot be changed or removed.|لا يمكن تغيير قاعدة مقفلة أو حذفها.
Built-in profiles cannot be removed.|لا يمكن حذف ملفات التعريف المدمجة.
""".strip().splitlines())
