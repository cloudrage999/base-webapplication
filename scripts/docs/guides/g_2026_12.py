# -*- coding: utf-8 -*-
"""December 2026 additions, inserted into the guides where they belong: multi-factor sign-in, transfers between servers,
task results with shared assets, the test stack and end-to-end kit, the translation checker, measured performance."""
from .lib import *


# ------------------------------------------------------------------------------------------------------------- user manual
def manual_mfa():
    X = []; a = X.append
    a(h2('Multi-factor sign-in (authenticator app)', 'ورود چندمرحله‌ای (برنامهٔ احراز هویت)'))
    a(p('With multi-factor sign-in, a code from an authenticator app on your phone is asked after the password, so a stolen password alone is not enough. Any app that shows 6-digit codes works: Google Authenticator, Microsoft Authenticator, Authy, 1Password and similar.',
        'با ورود چندمرحله‌ای، پس از گذرواژه کدی از برنامهٔ احراز هویت گوشی خواسته می‌شود، پس گذرواژهٔ دزدیده‌شده به‌تنهایی کافی نیست. هر برنامه‌ای که کد ۶ رقمی نشان دهد کار می‌کند: Google Authenticator، Microsoft Authenticator، Authy، 1Password و مانند آن‌ها.'))
    a(ul(['Turn it on: Team Workspace › Me & settings › Profile › Sign-in security › Set up. Scan the QR code with the app (or type the key shown under it), enter the 6-digit code the app shows and press Turn on.',
          'You then get 10 recovery codes, shown once. Copy or download them and keep them away from the phone. Each one signs you in once instead of the app, if the phone is lost.',
          'Signing in: after the password, type the current code from the app (or a recovery code) and press Verify and sign in. Five wrong codes end the attempt and count as failed sign-ins.',
          'New recovery codes: the same card, with a code from the app; the old recovery codes stop working.',
          'Turning it off needs your password and a code. When your administrator requires multi-factor sign-in for your account, it cannot be turned off; ask the administrator to reset it if you lost your phone.',
          'If the administrator requires it and you have not set it up yet, the set-up appears right after your next sign-in, before the application opens.'],
         ['روشن کردن: Team Workspace › Me & settings › Profile › امنیت ورود › راه‌اندازی. کد QR را با برنامه اسکن کنید (یا کلید زیر آن را تایپ کنید)، کد ۶ رقمی برنامه را وارد کنید و «فعال‌سازی» را بزنید.',
          'سپس ۱۰ کد بازیابی می‌گیرید که فقط یک بار نمایش داده می‌شوند. آن‌ها را کپی یا دانلود کنید و دور از گوشی نگه دارید. اگر گوشی گم شود، هر کد یک بار به‌جای برنامه شما را وارد می‌کند.',
          'ورود: پس از گذرواژه، کد فعلی برنامه (یا یک کد بازیابی) را تایپ کنید و «بررسی و ورود» را بزنید. پنج کد نادرست تلاش را پایان می‌دهد و به‌عنوان ورود ناموفق شمرده می‌شود.',
          'کدهای بازیابی جدید: از همان کارت، با یک کد از برنامه؛ کدهای قبلی از کار می‌افتند.',
          'خاموش کردن، گذرواژه و یک کد می‌خواهد. وقتی مدیر ورود چندمرحله‌ای را برای حساب شما الزامی کرده، قابل خاموش کردن نیست؛ اگر گوشی را گم کرده‌اید از مدیر بخواهید آن را بازنشانی کند.',
          'اگر مدیر آن را الزامی کرده و هنوز راه‌اندازی نکرده‌اید، راه‌اندازی بلافاصله پس از ورود بعدی و پیش از باز شدن برنامه نمایش داده می‌شود.']))
    return X


def manual_tasks():
    X = []; a = X.append
    a(h2('The task cycle: hand out, do, hand in, review', 'چرخهٔ وظیفه: سپردن، انجام، تحویل، بازبینی'))
    a(p('The workspace is about the testing done with this application, so test tasks stay here, next to the scenarios, runs and comparisons they are about.',
        'فضای کار دربارهٔ آزمون‌هایی است که با همین برنامه انجام می‌شود، پس وظایف آزمون همین‌جا، کنار سناریوها، اجراها و مقایسه‌هایی که به آن‌ها مربوط‌اند، می‌مانند.'))
    a(ul(['An administrator or group owner creates a task for a member, optionally pointing at a scenario, a run or a comparison; the member is notified.',
          'The member does the work and submits a result with evidence: a scenario, a run, a comparison run, or a shared asset from the group library (a file, a report, a configuration). Only items of that group\'s library can be attached.',
          'Every evidence chip opens what it points at: a scenario or run opens in Design Scenarios, a comparison in Database Compare, an asset downloads.',
          'The reviewer approves the result or sends it back with a comment; each step is in the group activity and the audit log.'],
         ['مدیر یا مالک گروه برای یک عضو وظیفه می‌سازد و در صورت نیاز به یک سناریو، اجرا یا مقایسه اشاره می‌کند؛ به عضو اطلاع داده می‌شود.',
          'عضو کار را انجام می‌دهد و نتیجه را با شواهد ارسال می‌کند: یک سناریو، یک اجرا، یک اجرای مقایسه یا یک دارایی اشتراکی از کتابخانهٔ گروه (فایل، گزارش، پیکربندی). فقط موارد کتابخانهٔ همان گروه قابل پیوست‌اند.',
          'هر نشانهٔ شاهد، چیزی را که به آن اشاره می‌کند باز می‌کند: سناریو یا اجرا در طراحی سناریو، مقایسه در مقایسهٔ پایگاه داده، و دارایی دانلود می‌شود.',
          'بازبین نتیجه را تأیید می‌کند یا با نظر برمی‌گرداند؛ هر مرحله در فعالیت گروه و لاگ ممیزی ثبت می‌شود.']))
    return X


def manual_transfer():
    X = []; a = X.append
    a(h2('Moving files: drag and drop', 'جابه‌جایی فایل‌ها: کشیدن و رها کردن'))
    a(ul(['From your computer to a server: drag files onto a Files panel, a terminal, or a Windows desktop (it lands in the session drive).',
          'From a server to your computer: drag a file out of the Files panel onto your desktop or a folder (Chrome and Edge), or double-click it to download.',
          'Between two servers: drag a file from the Files panel of one server onto the Files panel of another, or open Transfer files (two panes side by side, a server in each). The file goes straight from server to server; the browser only shows the progress.',
          'Within one server: drop a file on a folder to move it there. A file with the same name is never replaced without asking.',
          'You need the Files right on both servers. Every copy and move is written to the audit log with its size and speed.'],
         ['از رایانهٔ شما به سرور: فایل‌ها را روی پنل فایل‌ها، ترمینال یا دسکتاپ ویندوز بکشید (در درایو نشست قرار می‌گیرد).',
          'از سرور به رایانهٔ شما: فایل را از پنل فایل‌ها روی دسکتاپ یا یک پوشه بکشید (Chrome و Edge)، یا برای دانلود دوبار کلیک کنید.',
          'بین دو سرور: فایلی را از پنل فایل‌های یک سرور روی پنل فایل‌های سرور دیگر بکشید، یا «انتقال فایل‌ها» را باز کنید (دو پنل کنار هم، در هر کدام یک سرور). فایل مستقیم از سرور به سرور می‌رود؛ مرورگر فقط پیشرفت را نشان می‌دهد.',
          'درون یک سرور: فایل را روی یک پوشه رها کنید تا به آن منتقل شود. فایل هم‌نام هرگز بدون پرسش جایگزین نمی‌شود.',
          'به مجوز فایل‌ها روی هر دو سرور نیاز دارید. هر کپی و انتقال با اندازه و سرعتش در لاگ ممیزی ثبت می‌شود.']))
    return X


# ------------------------------------------------------------------------------------------------------------ security guide
def security_mfa():
    X = []; a = X.append
    a(h2('Multi-factor sign-in (TOTP)', 'ورود چندمرحله‌ای (TOTP)'))
    a(tbl(['Control', 'Behaviour', 'Where / setting'], ['کنترل', 'رفتار', 'کجا / تنظیم'], [
        row(['Second factor', 'RFC 6238 time-based codes (SHA-1, 6 digits, 30 s, one step of clock drift either way). Verified against the RFC test vectors.', '`backend/app/mfa.py`'],
            ['عامل دوم', 'کدهای زمان‌محور RFC 6238 ‏(SHA-1، ۶ رقم، ۳۰ ثانیه، یک گام اختلاف ساعت در هر جهت). با بردارهای آزمون RFC راستی‌آزمایی شده.', '`backend/app/mfa.py`']),
        row(['Two-step sign-in', 'A right password returns only a single-use token valid 5 minutes and bound to the IP; no session exists until the code is checked. Five wrong codes end the attempt and count toward the normal login lockout.', '`/api/auth/login`, `/api/auth/mfa/verify`'],
            ['ورود دومرحله‌ای', 'گذرواژهٔ درست فقط یک توکن یک‌بارمصرف ۵ دقیقه‌ای و وابسته به IP برمی‌گرداند؛ تا بررسی کد هیچ نشستی وجود ندارد. پنج کد نادرست تلاش را پایان می‌دهد و در قفل عادی ورود شمرده می‌شود.', '`/api/auth/login`، `/api/auth/mfa/verify`']),
        row(['Replay', 'A code is accepted once (Redis SET NX for the life of the code).', 'mfa.not_replayed'],
            ['تکرار', 'هر کد یک بار پذیرفته می‌شود (Redis SET NX در طول عمر کد).', 'mfa.not_replayed']),
        row(['Secret storage', 'Fernet-encrypted with `ENCRYPTION_KEY`; the pending secret of a set-up lives 10 minutes in Redis; the QR code is drawn by the server (no third-party service sees the secret).', '`users.mfa_secret`, `backend/app/qr.py`'],
            ['نگهداری راز', 'رمزنگاری Fernet با `ENCRYPTION_KEY`؛ راز در حال راه‌اندازی ۱۰ دقیقه در Redis می‌ماند؛ کد QR را خود سرور رسم می‌کند (هیچ سرویس بیرونی راز را نمی‌بیند).', '`users.mfa_secret`، `backend/app/qr.py`']),
        row(['Recovery codes', '10 single-use codes, stored as SHA-256 hashes, shown once; regenerating needs a valid code.', '`users.mfa_recovery`'],
            ['کدهای بازیابی', '۱۰ کد یک‌بارمصرف، ذخیره به‌صورت هش SHA-256، فقط یک بار نمایش؛ ساخت دوباره کد معتبر می‌خواهد.', '`users.mfa_recovery`']),
        row(['Policy', 'Administration › Users: required for nobody, administrators or everyone (`MFA_REQUIRED` = off | admins | all). A covered account without an app can only enrol: every other endpoint and the WebSocket answer 403 `mfa_enrollment_required`, also after a forced password change or a remembered-device sign-in.', '`auth.get_current_user`'],
            ['سیاست', 'Administration › Users: الزامی برای هیچ‌کس، مدیران یا همه (`MFA_REQUIRED` = off | admins | all). حساب مشمول بدون برنامه فقط می‌تواند راه‌اندازی کند: هر نقطهٔ دیگر و WebSocket پاسخ 403 `mfa_enrollment_required` می‌دهند، حتی پس از تغییر اجباری گذرواژه یا ورود با دستگاه به‌خاطرسپرده.', '`auth.get_current_user`']),
        row(['Reset', 'An administrator can remove a user\'s app (lost phone): the user\'s sessions and remembered devices end. Turning it on also ends remembered devices, so none skips the new factor.', '`/api/admin/users/{id}/mfa/reset`'],
            ['بازنشانی', 'مدیر می‌تواند برنامهٔ یک کاربر را حذف کند (گوشی گم‌شده): نشست‌ها و دستگاه‌های به‌خاطرسپردهٔ کاربر پایان می‌یابند. روشن کردن هم دستگاه‌های به‌خاطرسپرده را پایان می‌دهد تا هیچ‌کدام عامل جدید را دور نزند.', '`/api/admin/users/{id}/mfa/reset`']),
        row(['Audit', '`login_mfa_challenge`, `mfa_enabled`, `mfa_disabled`, `mfa_recovery_regenerated`, `mfa_reset_by_admin`, `mfa_policy_changed`; a sign-in with a recovery code is a warning.', 'Logs tab'],
            ['ممیزی', '`login_mfa_challenge`، `mfa_enabled`، `mfa_disabled`، `mfa_recovery_regenerated`، `mfa_reset_by_admin`، `mfa_policy_changed`؛ ورود با کد بازیابی هشدار است.', 'تب Logs']),
    ]))
    a(note('Tested: unit tests (RFC vectors, recovery codes, QR decoding), the full HTTP flow against PostgreSQL and Redis (`backend/tests/test_mfa.py`) and 26 browser checks (`testkit/mfa_ui_check.py`). Not provided: SSO / LDAP, WebAuthn keys.',
           'آزموده: آزمون‌های واحد (بردارهای RFC، کدهای بازیابی، رمزگشایی QR)، کل جریان HTTP روی PostgreSQL و Redis ‏(`backend/tests/test_mfa.py`) و ۲۶ بررسی مرورگر (`testkit/mfa_ui_check.py`). ارائه نشده: SSO / LDAP و کلیدهای WebAuthn.'))
    return X


# ----------------------------------------------------------------------------------------------------------- developer guide
def dev_testkit():
    X = []; a = X.append
    a(h2('The test stack: everything simulated on one machine', 'پشتهٔ آزمون: همه‌چیز شبیه‌سازی‌شده روی یک ماشین'))
    a(p('`testkit/stack.sh up` starts PostgreSQL, Redis, the fake hub, a desktop-gateway stand-in, the backend with the simulators switched on and the Vite dev server, then signs in and connects a hub session. `status`, `restart-backend`, `logs` and `down` do what they say. No Docker, real hub, Oracle or remote servers are needed.',
        '`testkit/stack.sh up` ‏PostgreSQL، Redis، هاب جعلی، جایگزین دروازهٔ دسکتاپ، بک‌اند با شبیه‌سازهای روشن و سرور توسعهٔ Vite را راه می‌اندازد، سپس وارد می‌شود و یک نشست هاب متصل می‌کند. `status`، `restart-backend`، `logs` و `down` همان کاری را می‌کنند که نامشان می‌گوید. به Docker، هاب واقعی، Oracle یا سرور راه دور نیازی نیست.'))
    a(tbl(['Simulator', 'What it stands in for', 'Switch'], ['شبیه‌ساز', 'جایگزین چه چیزی', 'کلید'], [
        row(['`tools/fakehub/fakehub.py`', 'The exchange hub (MMTP framing, accept/reject, answers at speed)', 'run it; `--band-low/--band-high` price band'], ['`tools/fakehub/fakehub.py`', 'هاب بورس (قاب‌بندی MMTP، پذیرش/رد، پاسخ با سرعت)', 'اجرای آن؛ بازهٔ قیمت با `--band-low/--band-high`']),
        row(['`backend/app/fake_oracle.py`', 'The Oracle reference database (instruments, positions, order book)', '`FAKE_ORACLE=1`'], ['`backend/app/fake_oracle.py`', 'پایگاه دادهٔ مرجع Oracle (نمادها، موقعیت‌ها، دفتر سفارش)', '`FAKE_ORACLE=1`']),
        row(['`backend/app/infra/sim.py`', 'Linux servers over SSH/SFTP: a real shell on a pty and a sandboxed file tree per server and user; host keys, wrong passwords', '`REMOTE_SIM=1` (refused in production)'], ['`backend/app/infra/sim.py`', 'سرورهای لینوکس از طریق SSH/SFTP: پوستهٔ واقعی روی pty و درخت فایل جداگانه برای هر سرور و کاربر؛ کلید میزبان، گذرواژهٔ نادرست', '`REMOTE_SIM=1` (در تولید رد می‌شود)']),
        row(['`testkit/sim/fakeguacd.py`', 'guacd with a drawn Windows desktop: typing, Start menu, clipboard both ways, resize, file drop', '`GUACD_ADDR=127.0.0.1:4822`'], ['`testkit/sim/fakeguacd.py`', 'guacd با یک دسکتاپ ویندوز رسم‌شده: تایپ، منوی Start، کلیپ‌بورد دوطرفه، تغییر اندازه، رها کردن فایل', '`GUACD_ADDR=127.0.0.1:4822`']),
        row(['PostgreSQL schemas `shop_src` / `shop_tgt`', 'Two databases to reconcile, with known differences', '`testkit/e2e/dbcompare_seed.py`'], ['طرح‌واره‌های PostgreSQL ‏`shop_src` / `shop_tgt`', 'دو پایگاه داده برای تطبیق، با تفاوت‌های معلوم', '`testkit/e2e/dbcompare_seed.py`']),
    ]))
    a(h2('End-to-end kit', 'کیت آزمون سرتاسری'))
    a(code('bash testkit/e2e/run_all.sh        # or ci/test-e2e.sh; logs in /tmp/e2e/logs'))
    a(tbl(['Suite', 'What it proves'], ['مجموعه', 'آنچه ثابت می‌کند'], [
        row(['crawl.py', 'Every tab and nested sub-tab (57 screens) in English and Persian: no console or page error, no failed request, no page wider than the window; lists English left on Persian screens; a screenshot of each'], ['crawl.py', 'هر تب و زیرتب تودرتو (۵۷ صفحه) به انگلیسی و فارسی: بدون خطای کنسول یا صفحه، بدون درخواست ناموفق، بدون صفحهٔ پهن‌تر از پنجره؛ فهرست متن انگلیسی باقی‌مانده در صفحه‌های فارسی؛ تصویر هر صفحه']),
        row(['flows.py', 'Chained work in the browser: generate orders, send one while recording, open the recording, market view, team chat, audit export, configuration, monitored servers'], ['flows.py', 'کار زنجیره‌ای در مرورگر: تولید سفارش، ارسال یکی هنگام ضبط، باز کردن ضبط، نمای بازار، گفتگوی تیمی، خروجی ممیزی، پیکربندی، سرورهای پایش‌شده']),
        row(['dbcompare_check.py', 'A real comparison of 25,000 rows: exact counts per class (modified, missing, duplicate and NULL keys), paging, field level, review'], ['dbcompare_check.py', 'یک مقایسهٔ واقعی ۲۵٬۰۰۰ ردیف: شمارش دقیق هر دسته (تغییرکرده، مفقود، کلید تکراری و NULL)، صفحه‌بندی، سطح فیلد، بازبینی']),
        row(['sim_ssh_check.py, remote_access_check.py, live_session_check.py', 'Terminal, files, transfers and moves between servers, grants, networks, tickets, the desktop stream, ending live sessions'], ['sim_ssh_check.py، remote_access_check.py، live_session_check.py', 'ترمینال، فایل‌ها، انتقال و جابه‌جایی بین سرورها، مجوزها، شبکه‌ها، بلیت‌ها، جریان دسکتاپ، پایان دادن نشست‌های زنده']),
        row(['task_cycle_check.py, mfa_ui_check.py', 'The task cycle with assets as evidence; multi-factor sign-in end to end'], ['task_cycle_check.py، mfa_ui_check.py', 'چرخهٔ وظیفه با دارایی به‌عنوان شاهد؛ ورود چندمرحله‌ای سرتاسری']),
    ]))
    a(h2('Persian coverage', 'پوشش فارسی'))
    a(p('`node frontend-src/scripts/check-i18n.mjs` parses every TSX file with the TypeScript compiler, finds the English a person can see (JSX text, titles, placeholders, labels, toasts and dialogs, through conditionals) and fails when a string has no Persian entry in `src/i18n/fa.json`. It also checks the file itself (valid, no key twice, `{n}` kept, Persian in every value). It runs in CI. Text built at run time (server activity sentences, numbers inside labels) is handled by patterns in `src/lib/i18n.ts` and checked by the crawler.',
        '`node frontend-src/scripts/check-i18n.mjs` همهٔ فایل‌های TSX را با کامپایلر TypeScript تجزیه می‌کند، متن انگلیسی قابل‌مشاهده را (متن JSX، عنوان‌ها، placeholderها، برچسب‌ها، اعلان‌ها و گفتگوها، حتی درون شرط‌ها) پیدا می‌کند و اگر رشته‌ای در `src/i18n/fa.json` معادل فارسی نداشته باشد شکست می‌خورد. خود فایل را هم بررسی می‌کند (معتبر، بدون کلید تکراری، حفظ `{n}`، فارسی در هر مقدار). در CI اجرا می‌شود. متن ساخته‌شده در زمان اجرا (جمله‌های فعالیت سرور، عدد درون برچسب‌ها) با الگوهای `src/lib/i18n.ts` ترجمه و با crawler بررسی می‌شود.'))
    a(h2('Load tools and measured performance', 'ابزار بار و کارایی اندازه‌گیری‌شده'))
    a(p('`tools/loadtest/goload` (Go, standard library) signs in thousands of users, opens a WebSocket for each and mixes the requests the screens make; `tools/loadtest/orders_bench.py` measures order generation, bulk sending and the answers through the fake hub. Figures below are from one 2-CPU machine that also ran the load generator, PostgreSQL, Redis and the fake hub, so a real server does better.',
        '`tools/loadtest/goload` ‏(Go، کتابخانهٔ استاندارد) هزاران کاربر را وارد می‌کند، برای هر کدام یک WebSocket باز می‌کند و درخواست‌های صفحه‌ها را ترکیب می‌کند؛ `tools/loadtest/orders_bench.py` تولید سفارش، ارسال انبوه و پاسخ‌ها از طریق هاب جعلی را اندازه می‌گیرد. ارقام زیر از یک ماشین ۲ هسته‌ای است که مولد بار، PostgreSQL، Redis و هاب جعلی را هم اجرا می‌کرد، پس سرور واقعی بهتر عمل می‌کند.'))
    a(tbl(['Measure', 'Result'], ['سنجه', 'نتیجه'], [
        row(['1,000 users, each with a WebSocket, mixed screen requests', 'p50 ≈ 2–4 ms, p95 ≈ 15–20 ms, 0 errors'], ['۱٬۰۰۰ کاربر، هر کدام با WebSocket، درخواست‌های ترکیبی', 'p50 ≈ ۲ تا ۴ میلی‌ثانیه، p95 ≈ ۱۵ تا ۲۰ میلی‌ثانیه، بدون خطا']),
        row(['2,000 users', 'all 2,000 WebSockets open, 0 errors; CPU-bound (p95 ≈ 0.7 s on 2 CPUs)'], ['۲٬۰۰۰ کاربر', 'همهٔ ۲٬۰۰۰ WebSocket باز، بدون خطا؛ محدود به CPU (p95 ≈ ۰٫۷ ثانیه روی ۲ هسته)']),
        row(['Peak request rate', '≈ 450–1,000 requests/s depending on the mix'], ['بیشینهٔ نرخ درخواست', '≈ ۴۵۰ تا ۱٬۰۰۰ درخواست در ثانیه بسته به ترکیب']),
        row(['Orders', 'generation ≈ 18–21 k/s; bulk sending ≈ 10–12 k/s; 100,000 cross orders in about 10 s with 140,000 answers processed'], ['سفارش‌ها', 'تولید ≈ ۱۸ تا ۲۱ هزار در ثانیه؛ ارسال انبوه ≈ ۱۰ تا ۱۲ هزار در ثانیه؛ ۱۰۰٬۰۰۰ سفارش متقاطع در حدود ۱۰ ثانیه با پردازش ۱۴۰٬۰۰۰ پاسخ']),
    ]))
    a(note('What made the difference: a pure-ASGI edge layer instead of two middleware layers, an exact route cache, blocking Redis connection pools (no 503 at peak) and SQL echo off by default. `ROUTE_CACHE=0` turns the cache off.',
           'آنچه تفاوت ایجاد کرد: یک لایهٔ لبهٔ ASGI خالص به‌جای دو لایهٔ میان‌افزار، حافظهٔ پنهان دقیق مسیرها، استخرهای اتصال Redis با انتظار (بدون 503 در اوج) و خاموش بودن پیش‌فرض SQL echo. ‏`ROUTE_CACHE=0` حافظهٔ پنهان را خاموش می‌کند.'))
    return X


def dev_layout_note():
    return [note('`backend/app/main.py` keeps the application set-up, the WebSocket endpoint and start-up. The endpoint groups that used to live in it are in `routers/messages.py`, `bulk.py`, `batch.py`, `dashboard.py` and `market.py`, included at the same place in the route order; they reach runtime objects owned by main through a late-bound `_main` proxy.',
                 '`backend/app/main.py` راه‌اندازی برنامه، نقطهٔ WebSocket و شروع را نگه می‌دارد. گروه‌های نقطه‌ای که قبلاً در آن بودند اکنون در `routers/messages.py`، `bulk.py`، `batch.py`، `dashboard.py` و `market.py` هستند و در همان جای ترتیب مسیرها افزوده می‌شوند؛ به اشیای زمان اجرای main از طریق پراکسی دیرهنگام `_main` دسترسی دارند.')]


# ---------------------------------------------------------------------------------------------------------- install guide
def install_mfa():
    return [note('Multi-factor sign-in: after the install, decide whether to require it (Administration › Users › "Multi-factor sign-in required for", or `MFA_REQUIRED` in Configuration › System). Set it up for your own admin account first. The database columns come with migration 0003, applied automatically on install and update.',
                 'ورود چندمرحله‌ای: پس از نصب تصمیم بگیرید آیا الزامی باشد (Administration › Users › «ورود چندمرحله‌ای الزامی برای»، یا `MFA_REQUIRED` در Configuration › System). ابتدا آن را برای حساب مدیر خودتان راه‌اندازی کنید. ستون‌های پایگاه داده با مهاجرت 0003 می‌آیند که هنگام نصب و به‌روزرسانی خودکار اعمال می‌شود.')]
