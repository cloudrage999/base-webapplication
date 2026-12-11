# -*- coding: utf-8 -*-
from .lib import *
from . import g_2026_12 as _dec


def blocks():
    X = []; a = X.append
    a(h1('Purpose, scope and how to use this guide', 'هدف، دامنه و روش استفاده از این راهنما'))
    a(p('This guide describes what Market Simulator does to protect itself and its data, so that a security team can assess it. Every control is tied to the place where it lives (file, setting or command) so it can be checked. Each section separates what the code does from what was tested and from what could not be verified in the development environment. It is a description of the application, not a certification.',
        'این راهنما توضیح می‌دهد شبیه‌ساز بازار برای محافظت از خود و داده‌هایش چه می‌کند تا تیم امنیت بتواند آن را ارزیابی کند. هر کنترل به جایی که در آن قرار دارد (فایل، تنظیم یا دستور) پیوند خورده تا قابل وارسی باشد. هر بخش آنچه کد انجام می‌دهد را از آنچه آزموده شده و آنچه در محیط توسعه قابل راستی‌آزمایی نبوده جدا می‌کند. این توصیف برنامه است نه گواهی‌نامه.'))
    a(h2('What the application is', 'برنامه چیست'))
    a(p('A multi-user web application that sends test order traffic to an exchange hub. It is meant for an internal or lab network. It stores user accounts, configuration (including hub and database credentials), scenarios, run results and an audit log. It does not process payments or personal data beyond usernames, and it does not need internet access at run time.',
        'برنامه‌ای وب و چندکاربره که ترافیک سفارش آزمایشی را به یک هاب بورس می‌فرستد. برای شبکهٔ داخلی یا آزمایشگاهی در نظر گرفته شده است. حساب کاربران، پیکربندی (از جمله اعتبارنامهٔ هاب و پایگاه داده)، سناریوها، نتایج اجرا و گزارش ممیزی را نگه می‌دارد. پرداخت یا داده‌های شخصی فراتر از نام کاربری پردازش نمی‌کند و در زمان اجرا به اینترنت نیاز ندارد.'))
    a(h2('Assets and trust boundaries', 'دارایی‌ها و مرزهای اعتماد'))
    a(tbl(['Asset', 'Where it lives', 'Protection'], ['دارایی', 'کجاست', 'محافظت'], [
        row(['User accounts and password hashes', 'PostgreSQL', 'bcrypt hashes, no plaintext; password history of 5'], ['حساب کاربران و هش گذرواژه', 'PostgreSQL', 'هش bcrypt، بدون متن ساده؛ تاریخچهٔ ۵ گذرواژه']),
        row(['Hub / Oracle / Redis credentials entered in the UI', 'PostgreSQL', 'Fernet-encrypted with `ENCRYPTION_KEY`; masked when read back to the browser'], ['اعتبارنامهٔ هاب / Oracle / Redis واردشده در رابط', 'PostgreSQL', 'رمزنگاری Fernet با `ENCRYPTION_KEY`؛ هنگام بازخوانی به مرورگر پنهان می‌شود']),
        row(['Sessions, one-time tickets, lockout counters', 'Redis', 'Random opaque tokens, TTLs, bound to IP'], ['نشست‌ها، بلیت‌های یک‌بارمصرف، شمارندهٔ قفل', 'Redis', 'توکن‌های تصادفی مات، TTL، وابسته به IP']),
        row(['Infrastructure secrets (DB, Redis, Grafana passwords, encryption key)', '`docker/secrets/`, `.env` on the server', 'Generated on the server at install, never shipped by default, file mode restricted, `./manage.sh secrets-check` fails if a shipped default is still in use'], ['رازهای زیرساخت (گذرواژهٔ DB، Redis، Grafana، کلید رمزنگاری)', '`docker/secrets/` و `.env` روی سرور', 'هنگام نصب روی سرور تولید می‌شوند، به‌طور پیش‌فرض همراه بسته نیستند، مجوز فایل محدود است، `./manage.sh secrets-check` اگر پیش‌فرض ارسالی هنوز استفاده شود شکست می‌خورد']),
        row(['Backups', '`backups/` and any off-server copy', 'AES-256 encrypted, checksummed and signed; passphrase kept off the server'], ['پشتیبان‌ها', '`backups/` و هر نسخهٔ بیرون از سرور', 'رمزنگاری AES-256، جمع کنترلی و امضا؛ گذرواژه بیرون از سرور نگه داشته می‌شود']),
        row(['Browser to server', 'network', 'TLS 1.2/1.3 only, via nginx on 443'], ['مرورگر تا سرور', 'شبکه', 'فقط TLS 1.2/1.3 از طریق nginx روی ۴۴۳']),
    ]))

    a(h1('Authentication and sessions', 'احراز هویت و نشست‌ها'))
    a(tbl(['Control', 'Behaviour', 'Where / setting'], ['کنترل', 'رفتار', 'کجا / تنظیم'], [
        row(['No default account', 'The installer asks you to create the first admin; there is no default password. Break-glass reset: `./manage.sh reset-admin` (works on the admin account only, types RESET, hidden prompt, audit entry `admin_password_reset_cli`).'],
            ['بدون حساب پیش‌فرض', 'نصب‌کننده از شما می‌خواهد نخستین مدیر را بسازید؛ گذرواژهٔ پیش‌فرض وجود ندارد. بازنشانی اضطراری: `./manage.sh reset-admin` (فقط حساب مدیر، تایپ RESET، ورودی پنهان، ثبت ممیزی `admin_password_reset_cli`).']),
        row(['Password policy', 'At least 10 and at most 24 characters; lowercase, uppercase, digit and symbol required; must not contain the username; common-password list rejected; last 5 passwords cannot be reused. One function serves signup, admin create/reset and self-service change.'],
            ['سیاست گذرواژه', 'دست‌کم ۱۰ و حداکثر ۲۴ نویسه؛ حرف کوچک، بزرگ، رقم و نماد الزامی؛ نباید نام کاربری را داشته باشد؛ فهرست گذرواژه‌های رایج رد می‌شود؛ ۵ گذرواژهٔ آخر قابل استفادهٔ دوباره نیست. یک تابع برای ثبت‌نام، ساخت/بازنشانی مدیر و تغییر شخصی.']),
        row(['Username rule', '3 to 16 characters, lowercase English letters and digits only.'], ['قاعدهٔ نام کاربری', '۳ تا ۱۶ نویسه، فقط حروف کوچک انگلیسی و رقم.']),
        row(['Brute-force defence', 'Captcha after the first wrong password; 3 failures in 15 minutes lock the account/IP pair for an escalating time (10 s, 30 s, 90 s … up to 15 min); a second counter per IP (10 failures, 60 s) stops username spraying; nginx limits the auth routes to 120 requests/min per IP.'],
            ['دفاع در برابر حدس‌زدن', 'کپچا پس از نخستین گذرواژهٔ غلط؛ ۳ شکست در ۱۵ دقیقه جفت حساب/IP را با زمان فزاینده قفل می‌کند (۱۰ ثانیه، ۳۰، ۹۰ … تا ۱۵ دقیقه)؛ شمارندهٔ دوم برای هر IP (۱۰ شکست، ۶۰ ثانیه) از حدس نام کاربری جلوگیری می‌کند؛ nginx مسیرهای احراز هویت را به ۱۲۰ درخواست در دقیقه برای هر IP محدود می‌کند.']),
        row(['Session token', 'Opaque 256-bit random bearer token stored in Redis (`session:<token>`), 24 h sliding expiry, not a JWT: it can be revoked instantly. The browser keeps it in page memory/storage of the app origin.'],
            ['توکن نشست', 'توکن bearer تصادفی ۲۵۶ بیتی و مات در Redis (`session:<token>`)، انقضای لغزان ۲۴ ساعته، JWT نیست پس فوراً قابل ابطال است. مرورگر آن را در حافظه/ذخیره‌سازی مبدأ برنامه نگه می‌دارد.']),
        row(['IP binding', 'A session is tied to the IP it was created from; use from another IP is rejected (`SESSION_BIND_IP=0` switches it off, default on).'], ['وابستگی به IP', 'نشست به IP ساخته‌شدن آن وابسته است؛ استفاده از IP دیگر رد می‌شود (`SESSION_BIND_IP=0` خاموشش می‌کند، پیش‌فرض روشن).']),
        row(['Several systems at once', 'Since this release a user (admins included) may be signed in from many systems. `SESSION_SINGLE=0` is the default; `SESSION_SINGLE=1` restores "a new sign-in ends the older ones". Every sign-in while another session is alive writes the audit event `login_other_system` with the new IP and the IPs already active, and the user sees it in their own Logs.'],
            ['چند سامانه هم‌زمان', 'از این نسخه یک کاربر (از جمله مدیر) می‌تواند از چندین سامانه وارد شده باشد. `SESSION_SINGLE=0` پیش‌فرض است؛ `SESSION_SINGLE=1` قاعدهٔ «ورود جدید قدیمی‌ها را پایان می‌دهد» را برمی‌گرداند. هر ورود در حالی که نشست دیگری زنده است رویداد ممیزی `login_other_system` را با IP جدید و IPهای فعال می‌نویسد و کاربر آن را در Logs خودش می‌بیند.']),
        row(['Role change takes effect at once', 'When an admin changes a user\'s role (promote or demote) the role inside every live session of that user is rewritten (keeping its TTL), the browser gets a `role_changed` WebSocket message and re-reads its permissions, and the audit event `user_role_changed` is written. A demoted admin loses admin API access on the next request (tested: 200 to 403).'],
            ['تغییر نقش بلافاصله اثر می‌کند', 'وقتی مدیر نقش کاربری را تغییر می‌دهد (ارتقا یا تنزل) نقش داخل همهٔ نشست‌های زندهٔ او بازنویسی می‌شود (با حفظ TTL)، مرورگر پیام WebSocket ‏`role_changed` می‌گیرد و دسترسی‌هایش را دوباره می‌خواند و رویداد ممیزی `user_role_changed` نوشته می‌شود. مدیر تنزل‌یافته در درخواست بعد دسترسی API مدیر را از دست می‌دهد (آزموده شد: ۲۰۰ به ۴۰۳).']),
        row(['Remember this device', 'Optional, only after a real password login: 256-bit token, only its SHA-256 is stored, rotates on every use, dies on password change/reset or user disable, at most 8 devices, 30 days.'],
            ['مرا در این دستگاه به خاطر بسپار', 'اختیاری و فقط پس از ورود واقعی با گذرواژه: توکن ۲۵۶ بیتی، فقط SHA-256 آن ذخیره می‌شود، با هر استفاده می‌چرخد، با تغییر/بازنشانی گذرواژه یا غیرفعال‌شدن کاربر از بین می‌رود، حداکثر ۸ دستگاه، ۳۰ روز.']),
        row(['WebSocket tickets', 'The browser asks for a one-time ticket (30 s, redeemed once with GETDEL) instead of putting the session token in the URL; a ticket found in a log is already dead and cannot call HTTP endpoints. `WS_REQUIRE_TICKET=1` also refuses the old `?token=` form.'],
            ['بلیت‌های WebSocket', 'مرورگر به‌جای گذاشتن توکن نشست در نشانی یک بلیت یک‌بارمصرف می‌گیرد (۳۰ ثانیه، با GETDEL فقط یک بار)؛ بلیت یافت‌شده در لاگ از قبل مرده است و نمی‌تواند نقطهٔ HTTP صدا بزند. `WS_REQUIRE_TICKET=1` شکل قدیمی `?token=` را هم رد می‌کند.']),
    ]))
    a(note('Not provided: single sign-on/LDAP and password expiry. Multi-factor sign-in is described in its own section below.',
           'ارائه نشده: ورود یکپارچه/LDAP و انقضای گذرواژه. ورود چندمرحله‌ای در بخش جداگانهٔ خود در ادامه آمده است.'))
    X.extend(_dec.security_mfa())

    a(ul(['Captcha: a picture of 5 characters drawn as distorted strokes and sent as a PNG made on the server (pixels only: no text and no shapes in the file for a script to parse; an off-the-shelf OCR engine read 1 code in 150 in our test), one-shot, bound to the requesting IP and stored only as a hash; at most 30 pictures per IP per minute. hCaptcha is used instead when both its keys are configured, and the login falls back to the picture captcha by itself while hCaptcha is unreachable.',
          'Failed logins answer the same "Invalid username or password" whatever was wrong; a lock answers 429 with Retry-After, and the sign-in page counts the seconds down. Password changes are limited to 5 wrong current passwords per minute, and each failure is audited.'],
         ['کپچا: تصویری از ۵ نویسه که به‌صورت خطوط کج‌شده کشیده شده و به‌صورت PNG ساخته‌شده روی سرور فرستاده می‌شود (فقط پیکسل: نه متنی و نه شکلی در فایل که اسکریپتی تجزیه کند؛ یک موتور OCR آماده در آزمون ما ۱ کد از ۱۵۰ را خواند)، یک‌بارمصرف، وابسته به IP درخواست‌کننده و فقط به‌صورت hash ذخیره‌شده؛ حداکثر ۳۰ تصویر برای هر IP در دقیقه. وقتی هر دو کلید hCaptcha پیکربندی شده باشد به‌جای آن hCaptcha به کار می‌رود و هنگام در دسترس نبودن hCaptcha، ورود خودبه‌خود به کپچای تصویری برمی‌گردد.',
          'ورودهای ناموفق، هر چه اشتباه بوده باشد، یک پاسخ «Invalid username or password» می‌گیرند؛ قفل با 429 و Retry-After پاسخ می‌دهد و صفحهٔ ورود ثانیه‌ها را معکوس می‌شمارد. تغییر گذرواژه به ۵ گذرواژهٔ فعلی اشتباه در دقیقه محدود است و هر شکست ممیزی می‌شود.']))
    a(h1('Authorisation', 'مجوزدهی'))
    a(ul(['Two roles: `user` and `admin`. The Monitoring, Admin Panel and system Configuration endpoints require admin; this is checked on the server in the route dependencies, the UI merely hides the tabs.',
          'A user only sees and controls their own hub sessions, files, scenarios and runs; sharing in the Team workspace is explicit (groups, library publishing) and recorded.',
          'Users are placed on a backend slot; a slot can only act on sessions it owns.',
          'Admin actions on accounts (create, edit, role change, reset password, deactivate, delete) each write an audit event.',
          'Tab access (Admin Panel) decides which main tabs a person is offered; it is a visibility setting, not a permission: what a person may do stays governed by the role and per-feature rights (Remote Access grants, project roles). Changes are audited (user_tabs_changed); administrators cannot be restricted.'],
         ['دو نقش: `user` و `admin`. نقطه‌های Monitoring، Admin Panel و پیکربندی سامانه مدیر می‌خواهند؛ این در وابستگی‌های مسیر روی سرور بررسی می‌شود و رابط فقط تب‌ها را پنهان می‌کند.',
          'کاربر فقط نشست‌های هاب، فایل‌ها، سناریوها و اجراهای خودش را می‌بیند و کنترل می‌کند؛ اشتراک‌گذاری در فضای کار تیمی صریح است (گروه‌ها، انتشار در کتابخانه) و ثبت می‌شود.',
          'کاربران روی یک اسلات بک‌اند قرار می‌گیرند؛ یک اسلات فقط روی نشست‌هایی که دارد عمل می‌کند.',
          'اقدامات مدیر روی حساب‌ها (ساخت، ویرایش، تغییر نقش، بازنشانی گذرواژه، غیرفعال‌سازی، حذف) هرکدام یک رویداد ممیزی می‌نویسند.',
          'Tab access (Admin Panel) تعیین می‌کند کدام زبانه‌های اصلی به یک نفر نشان داده شود؛ این یک تنظیم نمایش است، نه مجوز: آنچه فرد اجازه دارد انجام دهد همچنان با نقش و حق‌های هر قابلیت (مجوزهای دسترسی از راه دور، نقش‌های پروژه) تعیین می‌شود. تغییرات ثبت ممیزی می‌شوند (user_tabs_changed)؛ مدیران محدودشدنی نیستند.']))

    a(h1('Network, TLS and web protections', 'شبکه، TLS و محافظت‌های وب'))
    a(tbl(['Control', 'Detail (docker/nginx.conf)'], ['کنترل', 'جزئیات (docker/nginx.conf)'], [
        row(['TLS', 'Only TLS 1.2 and 1.3, ECDHE AEAD ciphers, session tickets off, `server_tokens` off. Self-signed certificate generated at install (`./manage.sh certs <ip-or-name>` regenerates it); replace with your own CA-issued certificate if you have one.'],
            ['TLS', 'فقط TLS 1.2 و 1.3، رمزهای AEAD با ECDHE، بلیت نشست خاموش، `server_tokens` خاموش. گواهی خودامضا هنگام نصب ساخته می‌شود (`./manage.sh certs <ip-or-name>` دوباره می‌سازد)؛ اگر دارید با گواهی صادرشده از CA خودتان جایگزین کنید.']),
        row(['Headers', '`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy` (camera, microphone, geolocation, payment, USB off), COOP/CORP same-origin, and a Content-Security-Policy: `default-src \'self\'`, no inline script except one hashed bootstrap, `object-src \'none\'`, `frame-ancestors \'none\'`.'],
            ['سرایندها', '`X-Content-Type-Options: nosniff`، `X-Frame-Options: DENY`، `Referrer-Policy: no-referrer`، `Permissions-Policy` (دوربین، میکروفون، موقعیت، پرداخت، USB خاموش)، COOP/CORP همان‌مبدأ و Content-Security-Policy: ‏`default-src \'self\'`، بدون اسکریپت درون‌خطی جز یک راه‌انداز هش‌شده، `object-src \'none\'`، `frame-ancestors \'none\'`.']),
        row(['HSTS', 'OFF by default (a self-signed certificate plus HSTS locks browsers out). Turn on with `./manage.sh hsts on` after the CA certificate is trusted on every client.'], ['HSTS', 'به‌طور پیش‌فرض خاموش (گواهی خودامضا همراه HSTS مرورگرها را قفل می‌کند). پس از معتمد شدن گواهی CA روی همهٔ کلاینت‌ها با `./manage.sh hsts on` روشن کنید.']),
        row(['Methods and limits', 'Method allow-list (GET, HEAD, POST, PUT, PATCH, DELETE, OPTIONS); default request body 1 MB, raised only on the upload routes (3 MB, 4 MB, 256 MB, 1 GB) per route; per-IP rate limits (auth routes, AKHQ).'],
            ['متدها و سقف‌ها', 'فهرست مجاز متد (GET، HEAD، POST، PUT، PATCH، DELETE، OPTIONS)؛ بدنهٔ پیش‌فرض ۱ مگابایت و فقط روی مسیرهای بارگذاری برای هر مسیر بالا می‌رود (۳ و ۴ و ۲۵۶ مگابایت و ۱ گیگابایت)؛ محدودیت نرخ برای هر IP (مسیرهای احراز هویت، AKHQ).']),
        row(['CORS', 'In production no `Access-Control-Allow-Origin` header is sent at all (same-origin SPA). The permissive form exists only in development mode.'], ['CORS', 'در تولید هیچ سرایند `Access-Control-Allow-Origin` فرستاده نمی‌شود (SPA همان‌مبدأ). شکل آزاد فقط در حالت توسعه است.']),
        row(['Exposed ports', 'Only 80 (redirect) and 443. Redis, PostgreSQL, Redpanda, backends and monitoring are on the internal Docker network; Grafana and AKHQ are reachable only through nginx with their own access control.'], ['درگاه‌های باز', 'فقط ۸۰ (تغییر مسیر) و ۴۴۳. Redis، PostgreSQL، Redpanda، بک‌اندها و پایش روی شبکهٔ داخلی Docker هستند؛ Grafana و AKHQ فقط از طریق nginx با کنترل دسترسی خودشان در دسترس‌اند.']),
        row(['Docker socket', 'Containers that need container status get a read-only docker-socket-proxy, not the raw socket.'], ['سوکت Docker', 'کانتینرهایی که وضعیت کانتینر لازم دارند docker-socket-proxy فقط‌خواندنی می‌گیرند نه سوکت خام.']),
    ]))

    a(h1('Data protection and secrets', 'حفاظت از داده و رازها'))
    a(ul(['At rest: passwords are bcrypt hashes; stored credentials are Fernet-encrypted with `ENCRYPTION_KEY`; backups are AES-256 encrypted (PBKDF2, 600,000 iterations) with a signed manifest. The database volume and Redis data are not encrypted by the application; use disk encryption on the host if the policy requires it.',
          'In transit: TLS to nginx. Traffic inside the Docker network (nginx to backends, backends to Redis/PostgreSQL) is not TLS-wrapped; it never leaves the host.',
          'Secrets handling: generated on the server (`bootstrap-secrets.sh`), kept as Docker secrets and `.env` with restricted mode, never in the release package unless `--with-state` was chosen explicitly (the bundle is then mode 600); `./manage.sh secrets-check` audits them; `docker/secretsctl.sh` backs up, restores and re-renders them.',
          'Losing `ENCRYPTION_KEY` makes stored hub and database credentials unrecoverable; losing `BACKUP_PASSPHRASE` makes backups unreadable. Keep both off the server (see the Backup guide).'],
         ['در حالت ذخیره: گذرواژه‌ها هش bcrypt هستند؛ اعتبارنامه‌های ذخیره‌شده با `ENCRYPTION_KEY` رمزنگاری Fernet می‌شوند؛ پشتیبان‌ها با AES-256 (PBKDF2 با ۶۰۰٬۰۰۰ تکرار) و مانیفست امضاشده رمزنگاری می‌شوند. حجم پایگاه داده و داده‌های Redis را برنامه رمزنگاری نمی‌کند؛ اگر سیاست می‌خواهد از رمزنگاری دیسک میزبان استفاده کنید.',
          'در حال انتقال: TLS تا nginx. ترافیک داخل شبکهٔ Docker (nginx به بک‌اندها، بک‌اندها به Redis/PostgreSQL) با TLS پوشانده نشده و از میزبان بیرون نمی‌رود.',
          'مدیریت رازها: روی سرور تولید می‌شوند (`bootstrap-secrets.sh`)، به‌صورت Docker secret و `.env` با مجوز محدود نگه داشته می‌شوند، هرگز در بستهٔ انتشار نیستند مگر `--with-state` صریحاً انتخاب شود (بسته آنگاه mode 600 است)؛ `./manage.sh secrets-check` آن‌ها را ممیزی می‌کند؛ `docker/secretsctl.sh` پشتیبان می‌گیرد، بازیابی و دوباره‌تولید می‌کند.',
          'از دست رفتن `ENCRYPTION_KEY` اعتبارنامه‌های ذخیره‌شدهٔ هاب و پایگاه داده را بازیابی‌ناپذیر می‌کند؛ از دست رفتن `BACKUP_PASSPHRASE` پشتیبان‌ها را ناخوانا می‌کند. هر دو را بیرون از سرور نگه دارید (راهنمای پشتیبان‌گیری را ببینید).']))

    a(h1('Audit logging and monitoring', 'ثبت ممیزی و پایش'))
    a(p('Security-relevant events are written to the `audit_log` table in PostgreSQL with user, event type, detail, source IP, severity and time. Admins see all events of all users, including other admins; an ordinary user sees only their own events of a fixed list (for example successful sign-ins, sign-ins from another system, password changes, hub configuration changes) and never sees failed-login or lockout events, so a stolen token cannot be used to probe the lockout timing. Entries older than 90 days are removed by a cleanup job; export them elsewhere if your policy needs a longer history.',
        'رویدادهای مرتبط با امنیت در جدول `audit_log` در PostgreSQL با کاربر، نوع رویداد، جزئیات، IP مبدأ، شدت و زمان نوشته می‌شوند. مدیران همهٔ رویدادهای همهٔ کاربران از جمله مدیران دیگر را می‌بینند؛ کاربر عادی فقط رویدادهای خودش از یک فهرست ثابت را می‌بیند (مثلاً ورود موفق، ورود از سامانهٔ دیگر، تغییر گذرواژه، تغییر پیکربندی هاب) و هرگز رویدادهای ورود ناموفق یا قفل را نمی‌بیند تا با توکن دزدیده‌شده نتوان زمان‌بندی قفل را کاوید. ورودی‌های قدیمی‌تر از ۹۰ روز با کار پاک‌سازی حذف می‌شوند؛ اگر سیاست شما تاریخچهٔ بلندتر می‌خواهد جای دیگری صادر کنید.'))
    a(p('Besides these named events, every change request (POST, PUT, PATCH or DELETE under /api) by a signed-in person is recorded as `api_change` with the method, path, result code and duration, unless the endpoint already wrote its own, more detailed event. Refused requests are recorded too (severity warning). Left out: individual order sends (they are in the order history), message parse / build / preview helpers, and session tickets (the sessions themselves are audited).',
        'افزون بر این رویدادهای نام‌دار، هر درخواست تغییر (POST، PUT، PATCH یا DELETE زیر /api) از سوی فرد واردشده با روش، مسیر، کد نتیجه و مدت به‌صورت `api_change` ثبت می‌شود، مگر اینکه همان endpoint رویداد مفصل‌تر خودش را نوشته باشد. درخواست‌های ردشده هم ثبت می‌شوند (شدت warning). مستثنا: ارسال تک‌سفارش‌ها (در تاریخچهٔ سفارش‌ها هستند)، ابزارهای تجزیه / ساخت / پیش‌نمایش پیام و بلیت‌های نشست (خود نشست‌ها ممیزی می‌شوند).'))
    a(tbl(['Event', 'Written when', 'Visible to'], ['رویداد', 'زمان نوشته شدن', 'قابل مشاهده برای'], [
        row(['`login_success`', 'Successful sign-in (with IP)', 'the user, admins'], ['`login_success`', 'ورود موفق (با IP)', 'کاربر، مدیران']),
        row(['`login_other_system`', 'Sign-in while another session of the same user is alive', 'the user, admins'], ['`login_other_system`', 'ورود در حالی که نشست دیگری از همان کاربر زنده است', 'کاربر، مدیران']),
        row(['`login_failed`, `login_locked_out`', 'Wrong password, lockout', 'admins only'], ['`login_failed`، `login_locked_out`', 'گذرواژهٔ غلط، قفل', 'فقط مدیران']),
        row(['`password_changed`, `password_reset_by_admin`, `admin_password_reset_cli`', 'Password changes and resets', 'user (own change), admins'], ['`password_changed`، `password_reset_by_admin`، `admin_password_reset_cli`', 'تغییر و بازنشانی گذرواژه', 'کاربر (تغییر خودش)، مدیران']),
        row(['`user_created`, `user_updated`, `user_role_changed`, `user_deactivated`, `user_deleted`', 'Account administration', 'admins only'], ['`user_created`، `user_updated`، `user_role_changed`، `user_deactivated`، `user_deleted`', 'مدیریت حساب', 'فقط مدیران']),
        row(['`config_changed`, `hub_config_*`, `db_config_*`', 'System configuration, hub and database settings', 'admins (system), the user (own hub/DB)'], ['`config_changed`، `hub_config_*`، `db_config_*`', 'پیکربندی سامانه، تنظیمات هاب و پایگاه داده', 'مدیران (سامانه)، کاربر (هاب/DB خودش)']),
        row(['`session_connect`, `session_disconnect`, `logout`', 'Hub session and sign-out events', 'the user, admins'], ['`session_connect`، `session_disconnect`، `logout`', 'رویدادهای نشست هاب و خروج', 'کاربر، مدیران']),
    ]))
    a(note('The audit table is ordinary PostgreSQL data: an administrator with database access could change it. There is no hash chain or write-once storage. For stronger evidence forward the events to a separate log system.',
           'جدول ممیزی داده‌ای معمولی در PostgreSQL است: مدیری که به پایگاه داده دسترسی دارد می‌تواند آن را تغییر دهد. زنجیرهٔ هش یا ذخیره‌سازی یک‌بارنویس وجود ندارد. برای شواهد قوی‌تر رویدادها را به یک سامانهٔ لاگ جدا بفرستید.'))
    a(p('Monitoring (optional profile): Prometheus, Alertmanager and Grafana with provisioned dashboards and alerts; crash, OOM and restart records under `logs/crash/`; `./manage.sh dr-status` summarises backup health.',
        'پایش (نمایهٔ اختیاری): Prometheus، Alertmanager و Grafana با داشبوردها و هشدارهای از پیش تعریف‌شده؛ رکوردهای خرابی، OOM و راه‌اندازی دوباره زیر `logs/crash/`؛ `./manage.sh dr-status` سلامت پشتیبان را خلاصه می‌کند.'))

    a(h1('Input handling and application hardening', 'مدیریت ورودی و سخت‌سازی برنامه'))
    a(ul(['Request bodies are validated with pydantic models; usernames and passwords have explicit minimum and maximum lengths (bcrypt silently ignores bytes beyond 72, so the cap is 24).',
          'SQL goes through SQLAlchemy with bound parameters; the static scan found only SQL text built from fixed fragments with allow-listed table names (see findings below).',
          'File uploads: per-route size limits in nginx; file names are sanitised (non-ASCII names in downloads were fixed in this review); uploaded order files are parsed, not executed.',
          'API responses are sent with `Cache-Control: no-store`; the single-page app is built without inline scripts.',
          'Captcha: a self-hosted simple captcha by default; hCaptcha can be configured (its hosts are the only external ones in the CSP).'],
         ['بدنهٔ درخواست‌ها با مدل‌های pydantic اعتبارسنجی می‌شود؛ نام کاربری و گذرواژه حداقل و حداکثر طول صریح دارند (bcrypt بایت‌های بعد از ۷۲ را بی‌صدا نادیده می‌گیرد پس سقف ۲۴ است).',
          'SQL از SQLAlchemy با پارامتر بسته می‌گذرد؛ پویش ایستا فقط متن SQL ساخته‌شده از تکه‌های ثابت با نام جدول مجاز را یافت (یافته‌ها را در ادامه ببینید).',
          'بارگذاری فایل: سقف اندازه برای هر مسیر در nginx؛ نام فایل پاک‌سازی می‌شود (نام‌های غیر ASCII در دانلودها در این بازبینی اصلاح شد)؛ فایل‌های سفارش بارگذاری‌شده تجزیه می‌شوند نه اجرا.',
          'پاسخ‌های API با `Cache-Control: no-store` فرستاده می‌شود؛ برنامهٔ تک‌صفحه‌ای بدون اسکریپت درون‌خطی ساخته می‌شود.',
          'کپچا: به‌طور پیش‌فرض کپچای ساده و خودمیزبان؛ hCaptcha قابل پیکربندی است (میزبان‌های آن تنها میزبان‌های بیرونی در CSP هستند).']))

    a(h2('Infrastructure Center (SSH monitoring)', 'مرکز زیرساخت (پایش با SSH)'))
    a(ul(['Administrators only, like the Monitoring tab. Reading never runs anything but fixed read-only commands; every argument of an on-demand command (pid, service name, log path) is validated, quoted and checked against an allow-list (log paths: those found on the server and those an administrator added).',
          'SSH host keys are pinned: nothing is sent to a server, not even a password, until an administrator approves its key fingerprint; a changed key stops collection until approved again.',
          'Weak algorithms (SHA-1 key exchange, ssh-rsa, CBC, hmac-sha1) are offered only to servers marked Legacy, for that connection alone, after the modern ones.',
          'Slow links: logging in has its own time limit (30 s; 60 s for Legacy servers) and a connection that gets no answer or is reset is tried again with more time (twice; a connection test once). A refusal (password, algorithm, host key, address) is never retried, and nothing about the modern algorithm set changes.',
          'Passwords and private keys are encrypted with ENCRYPTION_KEY, decrypted only in the backend at connect time, and never returned to the browser.',
          'Process signals, service actions and the terminal are off by default; when an administrator turns them on, each action and each terminal session (open and close) is audited. The terminal uses a one-time 30-second ticket over the WebSocket, and only for SSH servers.',
          'Only one backend process collects (a Redis lease); output per collection is capped at 8 MB and commands have timeouts.'],
         ['فقط مدیران، مانند تب Monitoring. خواندن هرگز چیزی جز فرمان‌های ثابت فقط‌خواندنی اجرا نمی‌کند؛ هر آرگومان فرمان‌های موردی (pid، نام سرویس، مسیر لاگ) اعتبارسنجی، نقل‌قول و با یک فهرست مجاز مقایسه می‌شود (مسیرهای لاگ: آن‌هایی که روی سرور یافت شده و آن‌هایی که مدیر افزوده).',
          'کلیدهای میزبان SSH سنجاق می‌شوند: تا مدیر اثر انگشت کلید سروری را تأیید نکند هیچ چیزی، حتی گذرواژه، به آن فرستاده نمی‌شود؛ کلید تغییرکرده گردآوری را تا تأیید دوباره متوقف می‌کند.',
          'الگوریتم‌های ضعیف (تبادل کلید SHA-1، ssh-rsa، CBC، hmac-sha1) فقط به سرورهای علامت‌خورده با Legacy و فقط برای همان اتصال، پس از الگوریتم‌های امروزی پیشنهاد می‌شوند.',
          'پیوندهای کند: ورود محدودیت زمانی خودش را دارد (۳۰ ثانیه؛ ۶۰ ثانیه برای سرورهای Legacy) و اتصالی که پاسخی نمی‌گیرد یا قطع می‌شود با زمان بیشتر دوباره امتحان می‌شود (دو بار؛ آزمون اتصال یک بار). ردشدن (گذرواژه، الگوریتم، کلید میزبان، نشانی) هرگز تکرار نمی‌شود و مجموعهٔ الگوریتم‌های جدید تغییری نمی‌کند.',
          'گذرواژه‌ها و کلیدهای خصوصی با ENCRYPTION_KEY رمز می‌شوند، فقط در بک‌اند و هنگام اتصال رمزگشایی می‌شوند و هرگز به مرورگر برگردانده نمی‌شوند.',
          'سیگنال به پردازه‌ها، عملیات سرویس و ترمینال به‌طور پیش‌فرض خاموش‌اند؛ وقتی مدیر آن‌ها را روشن کند، هر عملیات و هر نشست ترمینال (باز و بسته شدن) ممیزی می‌شود. ترمینال از یک بلیت یک‌بارمصرف ۳۰ ثانیه‌ای روی WebSocket و فقط برای سرورهای SSH استفاده می‌کند.',
          'فقط یک فرایند بک‌اند گردآوری می‌کند (اجارهٔ Redis)؛ خروجی هر گردآوری به ۸ مگابایت محدود است و فرمان‌ها مهلت زمانی دارند.']))

    a(h2('Remote Access (terminal, files, desktops)', 'دسترسی از راه دور (ترمینال، فایل‌ها، دسکتاپ‌ها)'))
    a(ul(['Who may open what is a per-person, per-server grant (Terminal, Desktop, Files, optional end date) set by an administrator; the grant is checked when the ticket is issued and again when the WebSocket connects. Remote sessions as a whole are off until an administrator turns them on.',
          'No free addressing: a session can only go to a server record an administrator created, with its stored credentials, which never reach the browser. There is no SSH port forwarding, agent forwarding or tunnel, so the application cannot be used to get around firewall rules.',
          'Network limits: a global list (allowed_networks, binding administrators too) and a per-person list. Every address the server name resolves to must be inside both, checked at each connection; desktop connections are pinned to the vetted address (a later DNS answer cannot redirect them), and a jump host must be inside the global list as well.',
          'Desktops go through guacd on the internal network. The browser never talks to guacd directly: the backend performs the handshake with values from the server record and forwards only an allow-list of instructions (keys, mouse, size, clipboard, file upload, sync), so a browser cannot change the target, the credentials or the drive settings. Copying files out of the RDP drive is disabled.',
          'Open sessions are re-checked: any administrator change to access (grant, networks, the master switch, the server) re-checks every live session on every worker at once, and a periodic check every 15 seconds covers end dates; a session that is no longer allowed is closed and the person is told why. Administrators see all live sessions and can end any of them (within about 2 seconds).',
          'Tickets are random, single-use (Redis GETDEL) and expire after 30 seconds. SSH host keys are pinned as for monitoring.',
          'Audit: session open and close (with duration), uploads, downloads, file operations, grant and network changes. Optional desktop session recording keeps a copy of every Windows / VNC session in the gateway volume.'],
         ['اینکه چه کسی چه چیزی را باز کند یک مجوز برای هر فرد و هر سرور است (ترمینال، دسکتاپ، فایل‌ها، تاریخ پایان اختیاری) که مدیر تعیین می‌کند؛ مجوز هنگام صدور بلیت و دوباره هنگام اتصال WebSocket بررسی می‌شود. نشست‌های راه دور تا وقتی مدیر روشنشان نکند خاموش‌اند.',
          'بدون نشانی‌دهی آزاد: نشست فقط می‌تواند به رکورد سروری برود که مدیر ساخته، با اعتبارنامه‌های ذخیره‌شده‌اش که هرگز به مرورگر نمی‌رسند. port forwarding، agent forwarding یا تونل SSH وجود ندارد، پس از برنامه نمی‌توان برای دور زدن قواعد فایروال استفاده کرد.',
          'محدودیت شبکه: یک فهرست سراسری (allowed_networks، که مدیران را هم مقید می‌کند) و یک فهرست برای هر فرد. هر نشانی‌ای که نام سرور به آن ترجمه می‌شود باید درون هر دو باشد و در هر اتصال بررسی می‌شود؛ اتصال‌های دسکتاپ به نشانیِ بررسی‌شده سنجاق می‌شوند (پاسخ DNS بعدی نمی‌تواند تغییر مسیرشان دهد) و میزبان واسط (jump host) هم باید درون فهرست سراسری باشد.',
          'دسکتاپ‌ها از guacd روی شبکهٔ داخلی می‌گذرند. مرورگر هرگز مستقیم با guacd صحبت نمی‌کند: بک‌اند دست‌دهی را با مقادیر رکورد سرور انجام می‌دهد و فقط فهرست مجازی از دستورها (کلید، ماوس، اندازه، کلیپ‌بورد، بارگذاری فایل، همگام‌سازی) را عبور می‌دهد، پس مرورگر نمی‌تواند مقصد، اعتبارنامه‌ها یا تنظیمات درایو را تغییر دهد. کپی فایل از درایو RDP به بیرون غیرفعال است.',
          'نشست‌های باز دوباره بررسی می‌شوند: هر تغییر مدیر در دسترسی (مجوز، شبکه‌ها، کلید اصلی، سرور) همهٔ نشست‌های زنده را روی همهٔ workerها فوراً دوباره بررسی می‌کند و یک بررسی دوره‌ای هر ۱۵ ثانیه تاریخ‌های پایان را پوشش می‌دهد؛ نشستی که دیگر مجاز نیست بسته می‌شود و دلیلش به فرد گفته می‌شود. مدیران همهٔ نشست‌های زنده را می‌بینند و می‌توانند هر کدام را پایان دهند (در حدود ۲ ثانیه).',
          'بلیت‌ها تصادفی، یک‌بارمصرف (Redis GETDEL) و با انقضای ۳۰ ثانیه‌اند. کلیدهای میزبان SSH مانند پایش سنجاق می‌شوند.',
          'ممیزی: باز و بسته شدن نشست (با مدت)، بارگذاری‌ها، دانلودها، عملیات فایل، تغییرات مجوز و شبکه. ضبط اختیاری نشست دسکتاپ از هر نشست Windows / VNC در volume دروازه یک نسخه نگه می‌دارد.']))

    a(h1('Supply chain, build and deployment security', 'امنیت زنجیرهٔ تأمین، ساخت و استقرار'))
    a(ul(['Dependencies are pinned (`requirements.txt`, `package-lock.json`, image tags); CI runs `pip-audit`, `npm audit --omit=dev --audit-level=high` and a trivy filesystem scan (HIGH/CRITICAL, fail on findings); release builds scan the backend image.',
          'The release is one tarball with a `.sha256`; verify it before use. Nothing is downloaded on the server during installation.',
          'Containers: application images are built from `python:3.11-slim-bookworm` and `golang` build stages; third-party images are pinned to a version (see the Developer guide). Whether every container runs as non-root, read-only or with dropped capabilities was not audited in this review; check the compose file for your policy.',
          'Update safety: a verified backup is taken first, `down -v` is never used, rollback is `./manage.sh rollback`.'],
         ['وابستگی‌ها قفل شده‌اند (`requirements.txt`، `package-lock.json`، برچسب ایمیج‌ها)؛ CI ‏`pip-audit`، ‏`npm audit --omit=dev --audit-level=high` و پویش trivy روی فایل‌ها را اجرا می‌کند (HIGH/CRITICAL، شکست در صورت یافته)؛ ساخت انتشار ایمیج بک‌اند را پویش می‌کند.',
          'انتشار یک tarball با `.sha256` است؛ پیش از استفاده بررسی کنید. هنگام نصب هیچ چیزی روی سرور دانلود نمی‌شود.',
          'کانتینرها: ایمیج‌های برنامه از `python:3.11-slim-bookworm` و مراحل ساخت `golang` ساخته می‌شوند؛ ایمیج‌های شخص ثالث به یک نسخه قفل‌اند (راهنمای توسعه‌دهنده را ببینید). اینکه هر کانتینر غیر root، فقط‌خواندنی یا با قابلیت‌های حذف‌شده اجرا شود در این بازبینی ممیزی نشد؛ فایل compose را با سیاست خود بسنجید.',
          'ایمنی به‌روزرسانی: ابتدا پشتیبان راستی‌آزمایی‌شده گرفته می‌شود، `down -v` هرگز استفاده نمی‌شود، بازگشت با `./manage.sh rollback` است.']))

    a(h1('Test evidence and review findings', 'شواهد آزمون و یافته‌های بازبینی'))
    a(ul(['Automated: about 80 backend test files (pytest), including tests for the session rules in this release (many sessions by default, `SESSION_SINGLE=1` still works, role rewrite keeps the TTL).',
          'End-to-end check in the development sandbox: two sign-ins of the same user both stay alive; a third writes the `login_other_system` row with the IPs; promoting and demoting a user changed the result of `/api/admin/users` at once (403, 200, 403).',
          'Frontend: TypeScript type-check and ESLint clean.'],
         ['خودکار: حدود ۸۰ فایل آزمون بک‌اند (pytest) از جمله آزمون قواعد نشست در این نسخه (نشست‌های چندگانه به‌طور پیش‌فرض، `SESSION_SINGLE=1` هنوز کار می‌کند، بازنویسی نقش TTL را حفظ می‌کند).',
          'آزمون سرتاسری در سندباکس توسعه: دو ورود از یک کاربر هر دو زنده ماندند؛ سومی ردیف `login_other_system` را با IPها نوشت؛ ارتقا و تنزل کاربر نتیجهٔ `/api/admin/users` را فوراً عوض کرد (۴۰۳، ۲۰۰، ۴۰۳).',
          'فرانت‌اند: بررسی نوع TypeScript و ESLint پاک.']))
    X.extend(ch(124, 126))
    a(h2('Not verified and open items', 'راستی‌آزمایی‌نشده‌ها و موارد باز'))
    a(tbl(['Item', 'Status'], ['مورد', 'وضعیت'], [
        row(['Penetration test by an independent party', 'Not done. Static scan and dependency audit only.'], ['آزمون نفوذ توسط طرف مستقل', 'انجام نشده. فقط پویش ایستا و ممیزی وابستگی.']),
        row(['Behaviour with real Docker, nginx and TLS on a server', 'Config files were syntax-checked and tested by script; a real deployment was not available in the development environment.'], ['رفتار با Docker، nginx و TLS واقعی روی سرور', 'فایل‌های پیکربندی بررسی نحوی و با اسکریپت آزموده شدند؛ استقرار واقعی در محیط توسعه در دسترس نبود.']),
        row(['SSH/SFTP and RDP against real servers', 'The protocol paths were tested against a stand-in gateway and the parsers by unit tests; real SSH servers and Windows machines were not available in the development environment.'], ['SSH/SFTP و RDP روی سرورهای واقعی', 'مسیرهای پروتکل در برابر یک دروازهٔ جایگزین و تجزیه‌گرها با آزمون واحد آزموده شدند؛ سرورهای SSH و ماشین‌های Windows واقعی در محیط توسعه در دسترس نبودند.']),
        row(['SSO / LDAP, password expiry', 'Not implemented (multi-factor sign-in is: see Authentication).'], ['SSO / LDAP، انقضای گذرواژه', 'پیاده‌سازی نشده (ورود چندمرحله‌ای پیاده شده است: احراز هویت را ببینید).']),
        row(['Encryption of PostgreSQL/Redis data at rest', 'Not done by the application; use host disk encryption.'], ['رمزنگاری داده‌های PostgreSQL/Redis در حالت ذخیره', 'برنامه انجام نمی‌دهد؛ از رمزنگاری دیسک میزبان استفاده کنید.']),
        row(['Tamper-evident audit log', 'Not implemented; forward events to a separate system if needed.'], ['ممیزی ضددست‌کاری', 'پیاده‌سازی نشده؛ در صورت نیاز رویدادها را به سامانهٔ جدا بفرستید.']),
        row(['HSTS', 'Off by default on purpose (self-signed certificate); enable with `./manage.sh hsts on` once the CA is trusted.'], ['HSTS', 'عمداً به‌طور پیش‌فرض خاموش (گواهی خودامضا)؛ پس از معتمد شدن CA با `./manage.sh hsts on` روشن کنید.']),
        row(['Container privileges (non-root, read-only filesystem, capabilities)', 'Not audited in this review.'], ['امتیازات کانتینر (غیر root، فایل‌سیستم فقط‌خواندنی، قابلیت‌ها)', 'در این بازبینی ممیزی نشد.']),
        row(['Rate limits are per backend process for chat and share actions', 'Known limit noted in the review; the nginx auth limits are per IP across all backends.'], ['محدودیت نرخ گفت‌وگو و اشتراک برای هر فرایند بک‌اند است', 'محدودیت شناخته‌شده در بازبینی؛ محدودیت‌های nginx برای احراز هویت برای هر IP روی همهٔ بک‌اندهاست.']),
    ]))
    a(h2('Checklist for the security team', 'فهرست وارسی برای تیم امنیت'))
    a(ul(['Run `./manage.sh secrets-check` and confirm it passes.',
          'Check `curl -skI https://<host>/` shows the headers listed above, and `nmap` shows only 80 and 443.',
          'Create a test user and an admin, sign in twice, confirm `login_other_system` appears in the user\'s Logs and that failed logins appear only to admins.',
          'Change a test user to admin and back, and confirm access changes without signing out.',
          'Run `./manage.sh backup-now`, `backup-verify` and `dr-drill`; confirm `BACKUP_PASSPHRASE` is stored off the server.',
          'Decide on HSTS, disk encryption, off-server log forwarding and a trusted certificate.'],
         ['`./manage.sh secrets-check` را اجرا کنید و موفقیت آن را تأیید کنید.',
          'با `curl -skI https://<host>/` وجود سرایندهای بالا را بررسی کنید و با `nmap` ببینید فقط ۸۰ و ۴۴۳ باز است.',
          'یک کاربر آزمایشی و یک مدیر بسازید، دو بار وارد شوید، ظاهر شدن `login_other_system` را در Logs کاربر و فقط‌مدیریِ ورودهای ناموفق را تأیید کنید.',
          'نقش یک کاربر آزمایشی را به مدیر و برگشت عوض کنید و تغییر دسترسی بدون خروج را تأیید کنید.',
          '`./manage.sh backup-now`، `backup-verify` و `dr-drill` را اجرا کنید؛ ذخیرهٔ `BACKUP_PASSPHRASE` بیرون از سرور را تأیید کنید.',
          'دربارهٔ HSTS، رمزنگاری دیسک، ارسال لاگ به بیرون و گواهی معتبر تصمیم بگیرید.']))
    return X
