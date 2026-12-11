# -*- coding: utf-8 -*-
from .lib import *
from . import g_2026_12 as _dec
from .g_release import build_side, capacity


def blocks():
    X = []; a = X.append
    a(h1('Purpose and map of this guide', 'هدف و نقشهٔ این راهنما'))
    a(p('This guide is for developers who build, change, test and ship Market Simulator: what is in the repository, which technology does what and why it was chosen, how to run it locally, how the code is organised, how the release is built and what is still open. Operators should read the Installation guide instead; security reviewers the Security guide.',
        'این راهنما برای توسعه‌دهندگانی است که شبیه‌ساز بازار را می‌سازند، تغییر می‌دهند، آزمون می‌کنند و منتشر می‌کنند: مخزن چه دارد، هر فناوری چه کاری می‌کند و چرا انتخاب شده، چگونه محلی اجرا می‌شود، کد چگونه سازمان‌یافته است، انتشار چگونه ساخته می‌شود و چه چیزی هنوز باز است. اپراتورها باید راهنمای نصب و بازبینان امنیتی راهنمای امنیت را بخوانند.'))
    X.extend(ch(8, 15))   # architecture
    X.extend(capacity())

    a(h1('Technology stack and why each piece was chosen', 'پشتهٔ فناوری و دلیل انتخاب هر بخش'))
    a(p('Versions are the ones pinned in `backend/requirements*.txt`, `frontend-src/package.json`, the Dockerfiles and `docker/docker-compose.yml` at the time of writing. The "why" column states the engineering reason as it follows from the code and the project\'s own design notes (for example `docs/ARCHITECTURE-DECISION.md`); it is rationale, not a benchmark claim.',
        'نسخه‌ها همان‌هایی است که هنگام نگارش در `backend/requirements*.txt`، `frontend-src/package.json`، Dockerfileها و `docker/docker-compose.yml` قفل شده‌اند. ستون «چرا» دلیل مهندسی را همان‌طور که از کد و یادداشت‌های طراحی خود پروژه (مثلاً `docs/ARCHITECTURE-DECISION.md`) برمی‌آید می‌گوید؛ استدلال است نه ادعای بنچمارک.'))
    a(h2('Backend', 'بک‌اند'))
    a(tbl(['Piece', 'Version', 'Why'], ['بخش', 'نسخه', 'چرا'], [
        row(['Python 3.11 (python:3.11-slim-bookworm)', '3.11', 'Fast to change for a test tool; numpy and the MMTP codec are quick to write; slim Debian keeps the image small and patchable.'], ['Python 3.11 (python:3.11-slim-bookworm)', '3.11', 'برای ابزار آزمون سریع تغییر می‌کند؛ numpy و کدک MMTP سریع نوشته می‌شوند؛ Debian سبک ایمیج را کوچک و قابل وصله نگه می‌دارد.']),
        row(['FastAPI + uvicorn', '0.142 / 0.54', 'Async I/O for thousands of WebSocket and HTTP calls per process, typed request models (pydantic 2) that double as validation and OpenAPI docs.'], ['FastAPI + uvicorn', '۰٫۱۴۲ / ۰٫۵۴', 'ورودی/خروجی ناهمگام برای هزاران WebSocket و فراخوانی HTTP در هر فرایند، مدل‌های درخواست تایپ‌دار (pydantic 2) که هم اعتبارسنجی‌اند و هم مستندات OpenAPI.']),
        row(['SQLAlchemy 2 (async) + asyncpg + PostgreSQL 15', '2.1 / 15', 'Relational integrity for users, configuration, scenarios and the audit log; async driver does not block the event loop; mature backup tooling (pg_dump, WAL).'], ['SQLAlchemy 2 (ناهمگام) + asyncpg + PostgreSQL 15', '۲٫۱ / ۱۵', 'یکپارچگی رابطه‌ای برای کاربران، پیکربندی، سناریوها و گزارش ممیزی؛ درایور ناهمگام حلقهٔ رویداد را مسدود نمی‌کند؛ ابزار پشتیبان‌گیری بالغ (pg_dump، WAL).']),
        row(['Redis 7 (redis-py 8 + hiredis)', '7', 'Sessions, one-time tickets, counters, placement heartbeats, chat push and spool state need sub-millisecond atomic operations and TTLs; GETDEL gives one-time tickets.'], ['Redis 7 (redis-py 8 + hiredis)', '۷', 'نشست‌ها، بلیت‌های یک‌بارمصرف، شمارنده‌ها، ضربان جایگذاری، push گفت‌وگو و وضعیت spool به عملیات اتمیک زیر میلی‌ثانیه و TTL نیاز دارند؛ GETDEL بلیت یک‌بارمصرف می‌دهد.']),
        row(['Redpanda (Kafka API) v22.3 + confluent-kafka', '22.3.25', 'Durable, replayable feed archive without ZooKeeper or a JVM; speaks the Kafka protocol so standard clients and AKHQ work.'], ['Redpanda (API کافکا) v22.3 + confluent-kafka', '۲۲٫۳٫۲۵', 'آرشیو فید ماندگار و قابل بازپخش بدون ZooKeeper و JVM؛ پروتکل کافکا را می‌فهمد پس کلاینت‌های استاندارد و AKHQ کار می‌کنند.']),
        row(['numpy', '1.26', 'Vectorised sampling of prices and quantities when generating very large order files.'], ['numpy', '۱٫۲۶', 'نمونه‌گیری برداری قیمت و حجم هنگام تولید فایل‌های بسیار بزرگ سفارش.']),
        row(['bcrypt (passlib), cryptography (Fernet)', '4.0 / 50', 'Password hashing with a per-password salt; Fernet (AES-128-CBC + HMAC-SHA256) for secrets stored in the database, so a database dump alone does not reveal hub credentials.'], ['bcrypt (passlib)، cryptography (Fernet)', '۴٫۰ / ۵۰', 'هش گذرواژه با نمک مجزا؛ Fernet (AES-128-CBC + HMAC-SHA256) برای رازهای ذخیره‌شده در پایگاه داده تا دامپ پایگاه داده به‌تنهایی اعتبارنامهٔ هاب را فاش نکند.']),
        row(['oracledb (thin mode)', '2.4', 'Reads reference data from the exchange Oracle database without an Oracle client installation.'], ['oracledb (حالت thin)', '۲٫۴', 'داده‌های مرجع را از پایگاه Oracle بورس بدون نصب کلاینت Oracle می‌خواند.']),
        row(['prometheus-client', '–', 'Exposes application metrics for Prometheus and the Monitoring tab.'], ['prometheus-client', '–', 'سنجه‌های برنامه را برای Prometheus و تب Monitoring در دسترس می‌گذارد.']),
    ]))
    a(h2('Go services', 'سرویس‌های Go'))
    a(tbl(['Piece', 'Why'], ['بخش', 'چرا'], [
        row(['Go 1.22 modules in `tools/` (build image golang:1.24-alpine)', 'Small static binaries, goroutines for thousands of sockets, no GIL: the hot paths live here.'], ['ماژول‌های Go 1.22 در `tools/` (ایمیج ساخت golang:1.24-alpine)', 'باینری‌های کوچک و ایستا، goroutine برای هزاران سوکت، بدون GIL: مسیرهای داغ اینجا هستند.']),
        row(['`hubd`, `respd`', 'Own the MMTP sockets and the decode/apply path of hub responses so a slow Python event loop cannot delay heartbeats or receives.'], ['`hubd`، `respd`', 'سوکت‌های MMTP و مسیر رمزگشایی/اعمال پاسخ‌های هاب را در اختیار دارند تا حلقهٔ رویداد کند Python ضربان و دریافت را به تأخیر نیندازد.']),
        row(['`genworker`', 'Byte-exact Go port of the order encoder: about 270 k orders/s/core versus about 20 k in Python in the project\'s own measurement; falls back to Python when no worker is alive.'], ['`genworker`', 'پورت بایت‌به‌بایت کدگذار سفارش به Go: حدود ۲۷۰ هزار سفارش در ثانیه برای هر هسته در برابر حدود ۲۰ هزار در Python (اندازه‌گیری خود پروژه)؛ اگر کارگری زنده نباشد به Python برمی‌گردد.']),
        row(['`dockerhealth`, `mockhub`, `loadtest`', 'Container health probe for the Monitoring tab, a fake exchange hub for tests, and a load generator.'], ['`dockerhealth`، `mockhub`، `loadtest`', 'پروب سلامت کانتینر برای تب Monitoring، هاب جعلی برای آزمون و مولد بار.']),
    ]))
    a(h2('Frontend', 'فرانت‌اند'))
    a(tbl(['Piece', 'Version', 'Why'], ['بخش', 'نسخه', 'چرا'], [
        row(['React + TypeScript', '18.3 / 5.7', 'Component model for a many-tabbed app; TypeScript catches API-shape drift at build time (`tsc -b` is part of CI).'], ['React + TypeScript', '۱۸٫۳ / ۵٫۷', 'مدل مؤلفه برای برنامه‌ای با تب‌های فراوان؛ TypeScript ناهمخوانی شکل API را در زمان ساخت می‌گیرد (`tsc -b` بخشی از CI است).']),
        row(['Vite', '6.4', 'Fast dev server and a static production bundle that nginx serves; no Node runtime in production.'], ['Vite', '۶٫۴', 'سرور توسعهٔ سریع و بستهٔ ایستای تولید که nginx سرو می‌کند؛ بدون Node در تولید.']),
        row(['Tailwind CSS + Radix UI + lucide + sonner', '3.4', 'Consistent design tokens (themes, accent colours, density), accessible primitives (dialogs, tabs, tooltips), icons and toasts without a heavy component framework.'], ['Tailwind CSS + Radix UI + lucide + sonner', '۳٫۴', 'توکن‌های طراحی یکدست (تم، رنگ تأکید، تراکم)، اجزای پایهٔ دسترس‌پذیر (دیالوگ، تب، راهنما)، آیکن و اعلان بدون چارچوب مؤلفهٔ سنگین.']),
        row(['zustand + TanStack Query', '4.5 / 5', 'Small client stores for session/UI state; Query for cached, refetched server data.'], ['zustand + TanStack Query', '۴٫۵ / ۵', 'ذخیره‌های کوچک سمت کلاینت برای وضعیت نشست/رابط؛ Query برای داده‌های سرور با کش و واکشی دوباره.']),
        row(['chart.js', '4.5', 'Canvas charts that stay fast with thousands of points (replay, monitoring).'], ['chart.js', '۴٫۵', 'نمودارهای canvas که با هزاران نقطه سریع می‌مانند (بازپخش، پایش).']),
        row(['three.js + react-three-fiber/drei/postprocessing, motion', '0.169 / 11', 'The optional 3-D dashboard scenes ("hub cosmos", "hub world") and animations; lazily loaded so they cost nothing when off.'], ['three.js + react-three-fiber/drei/postprocessing، motion', '۰٫۱۶۹ / ۱۱', 'صحنه‌های سه‌بعدی اختیاری داشبورد («کیهان هاب»، «دنیای هاب») و انیمیشن‌ها؛ تنبل بارگذاری می‌شوند و در حالت خاموش هزینه‌ای ندارند.']),
        row(['@fontsource (about 40 families)', '–', 'Fonts are bundled, not fetched from a CDN, so the app works on an isolated network and no font request leaks out.'], ['@fontsource (حدود ۴۰ خانواده)', '–', 'فونت‌ها همراه برنامه است نه از CDN، پس روی شبکهٔ ایزوله کار می‌کند و درخواست فونتی به بیرون نمی‌رود.']),
    ]))
    a(h2('Infrastructure and operations', 'زیرساخت و عملیات'))
    a(tbl(['Piece', 'Image', 'Why'], ['بخش', 'ایمیج', 'چرا'], [
        row(['Docker Compose', 'compose v2', 'One host, one file, reproducible; slot count is generated (`./manage.sh slots`), so scaling is a command not a rewrite. Kubernetes was not needed for a single-host test tool.'], ['Docker Compose', 'compose v2', 'یک میزبان، یک فایل، تکرارپذیر؛ تعداد اسلات تولید می‌شود (`./manage.sh slots`) پس مقیاس‌دهی یک دستور است نه بازنویسی. برای ابزار آزمون تک‌میزبان Kubernetes لازم نبود.']),
        row(['nginx', 'nginx:1.27-alpine', 'TLS termination, per-route body limits, rate limits, security headers/CSP and slot-pinned routing by a token prefix.'], ['nginx', 'nginx:1.27-alpine', 'پایان TLS، سقف بدنه برای هر مسیر، محدودیت نرخ، سرایند امنیتی/CSP و مسیردهی چسبیده به اسلات با پیشوند توکن.']),
        row(['PostgreSQL / Redis / Redpanda', 'postgres:15-alpine, redis:7-alpine, redpanda v22.3.25', 'See Backend. The Redpanda version is pinned and upgraded only through a guarded procedure (chapter on Redpanda).'], ['PostgreSQL / Redis / Redpanda', 'postgres:15-alpine، redis:7-alpine، redpanda v22.3.25', 'بخش بک‌اند را ببینید. نسخهٔ Redpanda قفل است و فقط با روش محافظت‌شده ارتقا می‌یابد (فصل Redpanda).']),
        row(['Prometheus, Alertmanager, Grafana, cAdvisor, exporters, AKHQ', 'prometheus v2.55.1, alertmanager v0.27.0, grafana 11.3.0, cadvisor v0.49.1, akhq 0.25.0', 'Standard, optional monitoring profile behind nginx with its own access control; the Monitoring tab reads the same data.'], ['Prometheus، Alertmanager، Grafana، cAdvisor، exporterها، AKHQ', 'prometheus v2.55.1، alertmanager v0.27.0، grafana 11.3.0، cadvisor v0.49.1، akhq 0.25.0', 'نمایهٔ پایش استاندارد و اختیاری پشت nginx با کنترل دسترسی خودش؛ تب Monitoring همان داده را می‌خواند.']),
        row(['docker-socket-proxy', 'tecnativa 0.2.0', 'Gives the health service read-only Docker API access instead of the raw socket.'], ['docker-socket-proxy', 'tecnativa 0.2.0', 'به سرویس سلامت دسترسی فقط‌خواندنی به API داکر می‌دهد به‌جای سوکت خام.']),
        row(['Bash tooling (`manage.sh`, `docker/*.sh`)', '–', 'Works on a bare Ubuntu host with no extra runtime; shellcheck runs in CI; shell test suites simulate the Docker daemon.'], ['ابزار Bash (`manage.sh`، `docker/*.sh`)', '–', 'روی میزبان Ubuntu خام بدون زمان‌اجرای اضافه کار می‌کند؛ shellcheck در CI اجرا می‌شود؛ مجموعه‌آزمون‌های shell دیمون داکر را شبیه‌سازی می‌کنند.']),
    ]))
    a(note('Alternatives were not benchmarked head to head in this project; the reasons above explain the fit, they are not proof that no other stack would work.',
           'گزینه‌های دیگر در این پروژه رودررو بنچمارک نشده‌اند؛ دلایل بالا تناسب را توضیح می‌دهند و اثبات نمی‌کنند پشتهٔ دیگری کار نمی‌کند.'))

    a(h2('Infrastructure Center (backend/app/infra, frontend features/infra)', 'مرکز زیرساخت (backend/app/infra و frontend features/infra)'))
    a(ul(['script.py: one POSIX sh script per collection cycle (fast: /proc/stat, meminfo, loadavg, net/dev, diskstats, vmstat; procs: /proc/[pid]/stat and owners; slow every 30 s: df, mounts, TCP states, listening ports, snmp, PSI, temperatures; inventory every 6 h). It runs from busybox to CentOS 5 and takes about 15 ms.',
          'parse.py: pure parsers and a Sampler per server that turns counters into rates (counter resets give no value, never a negative one); process CPU is keyed by (pid, start time) so a reused pid is a new process.',
          'transport.py: LocalTransport and SshTransport (asyncssh, imported only when used): one kept-open connection per server, a cycle is one exec channel; modern / legacy algorithm profiles; host key pinning; errors classified by stage.',
          'engine.py: the collector loop. A Redis lease (infra:leader) makes one backend process collect; adaptive rate (2 s while a server page is open, its interval otherwise); snapshots, a 1 h full-rate ring and 1-minute averages in Redis; Prometheus gauges without per-process labels; alerts with a for-duration and two-reading hysteresis.',
          'Frontend: canvas TimeChart and Spark (validated palette, light and dark steps, crosshair tooltip), a small VT100 screen model (vt.ts, checked by scripts/check-terminal.mjs) for the terminal.'],
         ['script.py: یک اسکریپت POSIX sh برای هر چرخهٔ گردآوری (سریع: /proc/stat، meminfo، loadavg، net/dev، diskstats، vmstat؛ پردازه‌ها: /proc/[pid]/stat و مالکان؛ کند هر ۳۰ ثانیه: df، mountها، وضعیت‌های TCP، درگاه‌های باز، snmp، PSI، دماها؛ مشخصات هر ۶ ساعت). از busybox تا CentOS 5 اجرا می‌شود و حدود ۱۵ میلی‌ثانیه طول می‌کشد.',
          'parse.py: تجزیه‌گرهای خالص و یک Sampler برای هر سرور که شمارنده‌ها را به نرخ تبدیل می‌کند (بازنشانی شمارنده مقداری نمی‌دهد و هرگز منفی نمی‌شود)؛ پردازندهٔ پردازه با کلید (pid، زمان شروع) نگه داشته می‌شود تا pid تکراری پردازهٔ تازه شمرده شود.',
          'transport.py: LocalTransport و SshTransport (asyncssh که فقط هنگام نیاز import می‌شود): یک اتصال باز برای هر سرور و هر چرخه یک کانال exec؛ نیم‌رخ‌های الگوریتم modern / legacy؛ سنجاق کلید میزبان؛ دسته‌بندی خطا بر اساس مرحله.',
          'engine.py: حلقهٔ گردآورنده. اجارهٔ Redis (infra:leader) باعث می‌شود فقط یک فرایند بک‌اند گردآوری کند؛ نرخ تطبیقی (۲ ثانیه وقتی صفحهٔ یک سرور باز است، در غیر این صورت فاصلهٔ خودش)؛ snapshotها، حلقهٔ یک‌ساعتهٔ نرخ کامل و میانگین‌های یک‌دقیقه‌ای در Redis؛ سنجه‌های Prometheus بدون برچسب هر پردازه؛ هشدارها با مدت ماندگاری و پسماند دوخوانشی.',
          'فرانت‌اند: TimeChart و Spark روی canvas (پالت اعتبارسنجی‌شده، گام‌های روشن و تیره، راهنمای نشانگر متقاطع) و یک مدل صفحهٔ VT100 کوچک (vt.ts که با scripts/check-terminal.mjs بررسی می‌شود) برای ترمینال.']))
    a(h2('Remote Access (backend/app/infra/remote.py, frontend features/remote)', 'دسترسی از راه دور (backend/app/infra/remote.py و frontend features/remote)'))
    a(ul(['remote.py: /api/remote (servers, ticket, files list / download / upload / op), /api/infra/access (grant matrix, per-person and global networks) and the WebSockets /ws/remote/{sid} (and the legacy /ws/infra/{sid}). _require() checks the master switch, the grant and the networks; _network_check() returns the vetted address that guac_params() pins desktops to.',
          'SSH terminal: an asyncssh shell channel relayed as JSON frames. Files: one pooled SFTP client per server (closed after 2 minutes idle), streamed uploads (2 GB) and downloads.',
          'Desktops: the backend speaks the Guacamole protocol to guacd (GUACD_ADDR, default guacd:4822): it sends select / size / audio / video / image / connect with values from the server record, then relays; the browser may send only CLIENT_OK instructions (key, mouse, size, sync, clipboard, blob, end, ack, nop, disconnect, file, touch).',
          'Frontend: guac.ts is a small Guacamole client (parser, layers drawn on canvas, input queue, sync ack, uploads with ack, X11 keysyms); Desktop.tsx, Files.tsx and RemoteTab.tsx build the page; infra/AccessView.tsx is the grant matrix.',
          'Tests: backend/tests/test_infra.py (parser, params, pinning, networks, jump host) and an end-to-end script against a stand-in guacd.'],
         ['remote.py: ‏/api/remote (سرورها، بلیت، فهرست / دانلود / بارگذاری / عملیات فایل)، ‏/api/infra/access (ماتریس مجوز، شبکه‌های هر فرد و سراسری) و WebSocketهای ‏/ws/remote/{sid} (و ‏/ws/infra/{sid} قدیمی). ‏_require() کلید اصلی، مجوز و شبکه‌ها را بررسی می‌کند؛ ‏_network_check() نشانیِ بررسی‌شده را برمی‌گرداند که guac_params() دسکتاپ‌ها را به آن سنجاق می‌کند.',
          'ترمینال SSH: یک کانال shell از asyncssh که به‌صورت قاب‌های JSON رله می‌شود. فایل‌ها: یک کلاینت SFTP مشترک برای هر سرور (پس از ۲ دقیقه بیکاری بسته می‌شود)، بارگذاری (۲ گیگابایت) و دانلود جریانی.',
          'دسکتاپ‌ها: بک‌اند با پروتکل Guacamole با guacd ‏(GUACD_ADDR، پیش‌فرض guacd:4822) صحبت می‌کند: select / size / audio / video / image / connect را با مقادیر رکورد سرور می‌فرستد و سپس رله می‌کند؛ مرورگر فقط دستورهای CLIENT_OK را می‌تواند بفرستد (key، mouse، size، sync، clipboard، blob، end، ack، nop، disconnect، file، touch).',
          'فرانت‌اند: guac.ts یک کلاینت کوچک Guacamole است (تجزیه‌گر، لایه‌های رسم‌شده روی canvas، صف ورودی، تأیید sync، بارگذاری با تأیید، keysymهای X11)؛ Desktop.tsx، Files.tsx و RemoteTab.tsx صفحه را می‌سازند؛ infra/AccessView.tsx ماتریس مجوز است.',
          'آزمون‌ها: backend/tests/test_infra.py (تجزیه‌گر، پارامترها، سنجاق کردن، شبکه‌ها، میزبان واسط) و یک اسکریپت سرتاسری در برابر یک guacd جایگزین.']))
    a(h2('Tabs, Oracle modes and logs', 'تب‌ها، حالت‌های Oracle و لاگ‌ها'))
    a(ul(['Every tab row is components/ui/SlidingTabs (SubTabs and VerticalTabs wrap it): one row, one gliding highlight; lib/hoverSwitch opens a tab after the rest time set in Personalise (182 ms on sub-tabs, 286 ms on the main rail), mouse only.',
          'Oracle: oracle_refdata.ensure_oracle_client() decides Thick or Thin once per process at startup (Instant Client searched in ORACLE_INSTANT_CLIENT_DIR, /opt/oracle, the usual Windows / macOS folders and the system path). python-oracledb asyncio is Thin-only, so Database Compare runs the synchronous Thick driver in threads behind the same async API (_ThreadConn).',
          'Logs: the optional `logs` compose profile adds Loki and Promtail (docker/monitoring/loki, promtail); Promtail reads container logs through the read-only docker proxy.'],
         ['هر ردیف تب components/ui/SlidingTabs است (SubTabs و VerticalTabs آن را در بر می‌گیرند): یک ردیف و یک برجسته‌سازی لغزان؛ lib/hoverSwitch پس از ۱۴۰ میلی‌ثانیه ماندن نشانگر (۲۲۰ میلی‌ثانیه روی نوار اصلی) تب را باز می‌کند، فقط برای موس.',
          'Oracle: oracle_refdata.ensure_oracle_client() یک بار در هر فرایند هنگام شروع Thick یا Thin را تعیین می‌کند (Instant Client در ORACLE_INSTANT_CLIENT_DIR، /opt/oracle، پوشه‌های معمول Windows / macOS و مسیر سیستم جست‌وجو می‌شود). asyncio در python-oracledb فقط در Thin است، پس Database Compare درایور همگام Thick را در نخ‌ها پشت همان API ناهمگام (_ThreadConn) اجرا می‌کند.',
          'لاگ‌ها: پروفایل اختیاری `logs` در compose، Loki و Promtail را می‌افزاید (docker/monitoring/loki، promtail)؛ Promtail لاگ کانتینرها را از طریق پروکسی فقط‌خواندنی docker می‌خواند.']))

    a(h2('Added in 2026-12', 'افزوده‌شده در ۲۰۲۶-۱۲'))
    a(ul(['tab_access.py: per-person hidden tabs (table user_tab_access, created on first use); GET/PUT /api/admin/tab-access, `hidden_tabs` in /api/auth/me, a `tabs_changed` push applies a change in open sessions (AppShell).',
          'GET /api/market/holders: resting quantity (QTOT - NVL(QNGOM, 0)) per NCPTEOMSB over the whole book, both sides, cached 5 s. The order book rows carry `quantity` = what rests and `total` = QTOT when QNGOM exists; each extra column falls back on ORA-00904.',
          'trades_history.candles reads the whole kept history (MARKET_HISTORY_DAYS) for the newest `limit` periods with trades; the chart\'s volume is the traded quantity only (indicators.volumeOf).',
          'search_accounts without a search returns a random sample (ORDER BY DBMS_RANDOM.VALUE with ROWNUM); plan_accounts deals the pool out evenly.',
          'infra/transport.py: TIMEOUTS per profile, RETRIES and TRANSIENT (timeout, reset); env INFRA_SSH_CONNECT_S, INFRA_SSH_LOGIN_S, INFRA_SSH_LEGACY_CONNECT_S, INFRA_SSH_LEGACY_LOGIN_S, INFRA_SSH_RETRIES.',
          'Scenarios: REQ_TYPES includes 0065 (MIN_LEN per type); /outcomes?only=judged and the report\'s order-by-order section judge answer, response fields and database values per order and run.',
          'Frontend: components/ui/hint.tsx InfoTip (the one kept kind of help); SlidingTabs titles only on disabled tabs; Personalise tabDelay / subTabDelay drive useHoverSwitch; hover never moves an element (no translate on :hover).',
          'Tests: tests/test_book_holders.py, test_infra (slow links), testkit/e2e/scenario_report_check.py, tab_access_check.py, motion.py; tests/test_deploy_flow.sh section M (FAKE_SLOW, FAKE_GUACD_STATE).'],
         ['tab_access.py: زبانه‌های پنهان هر نفر (جدول user_tab_access، در نخستین استفاده ساخته می‌شود)؛ GET/PUT /api/admin/tab-access، فیلد `hidden_tabs` در /api/auth/me و پیام `tabs_changed` که تغییر را در نشست‌های باز اعمال می‌کند (AppShell).',
          'GET /api/market/holders: مقدار باقی‌مانده (QTOT - NVL(QNGOM, 0)) برای هر NCPTEOMSB در کل دفتر، هر دو طرف، با کش ۵ ثانیه. ردیف‌های دفتر سفارش `quantity` = مقدار باقی و `total` = QTOT را دارند وقتی QNGOM هست؛ هر ستون اضافی با ORA-00904 کنار گذاشته می‌شود.',
          'trades_history.candles کل تاریخچهٔ نگه‌داشته (MARKET_HISTORY_DAYS) را برای تازه‌ترین `limit` دوره‌های دارای معامله می‌خواند؛ حجم نمودار فقط مقدار معامله‌شده است (indicators.volumeOf).',
          'search_accounts بدون جست‌وجو نمونه‌ای تصادفی برمی‌گرداند (ORDER BY DBMS_RANDOM.VALUE با ROWNUM)؛ plan_accounts مجموعه را یکنواخت پخش می‌کند.',
          'infra/transport.py: ‏TIMEOUTS برای هر نمایه، RETRIES و TRANSIENT (timeout، reset)؛ متغیرهای INFRA_SSH_CONNECT_S، INFRA_SSH_LOGIN_S، INFRA_SSH_LEGACY_CONNECT_S، INFRA_SSH_LEGACY_LOGIN_S، INFRA_SSH_RETRIES.',
          'سناریوها: REQ_TYPES شامل ۰۰۶۵ است (MIN_LEN برای هر نوع)؛ /outcomes?only=judged و بخش سفارش‌به‌سفارش گزارش پاسخ، فیلدهای پاسخ و مقادیر پایگاه داده را برای هر سفارش و اجرا داوری می‌کنند.',
          'فرانت‌اند: InfoTip در components/ui/hint.tsx (تنها نوع راهنمای باقی‌مانده)؛ SlidingTabs عنوان را فقط روی زبانهٔ غیرفعال دارد؛ tabDelay / subTabDelay در Personalise به useHoverSwitch می‌رسند؛ hover هیچ عنصری را جابه‌جا نمی‌کند (بدون translate در :hover).',
          'آزمون‌ها: tests/test_book_holders.py، test_infra (پیوند کند)، testkit/e2e/scenario_report_check.py، tab_access_check.py، motion.py؛ بخش M در tests/test_deploy_flow.sh ‏(FAKE_SLOW، FAKE_GUACD_STATE).']))

    a(h1('Repository layout and code map', 'چیدمان مخزن و نقشهٔ کد'))
    a(tbl(['Path', 'What lives there'], ['مسیر', 'چه چیزی آنجاست'], [
        row(['`backend/app/`', 'FastAPI app: `main.py`, `routers/` (auth, admin, orders, scenarios …), `auth.py` (sessions), `security_utils.py` (password and lockout rules), `audit_log.py`, `app_config.py` (settings with Fernet-encrypted secrets), `mmtp_service/`, `scenarios/`, `workspace/` (team features)'],
            ['`backend/app/`', 'برنامهٔ FastAPI: `main.py`، `routers/` (auth، admin، orders، scenarios …)، `auth.py` (نشست‌ها)، `security_utils.py` (قواعد گذرواژه و قفل)، `audit_log.py`، `app_config.py` (تنظیمات با رازهای رمزنگاری‌شده Fernet)، `mmtp_service/`، `scenarios/`، `workspace/` (قابلیت‌های تیمی)']),
        row(['`backend/tests/`, `backend/scripts/migrations`', 'pytest suite (about 80 files) and SQL migrations applied by `backend/scripts/migrate.py`'], ['`backend/tests/`، `backend/scripts/migrations`', 'مجموعهٔ pytest (حدود ۸۰ فایل) و مهاجرت‌های SQL که `backend/scripts/migrate.py` اعمال می‌کند']),
        row(['`frontend-src/src/`', '`features/<tab>/` one folder per tab (dashboard, orders, marketview, generateorders, scenarios, team, monitoring, config, admin, logs), `components/` shared UI (layout, personalize, ui), `stores/` zustand, `i18n/` (en.json, fa.json), `lib/` (api client, wsManager)'],
            ['`frontend-src/src/`', '`features/<tab>/` یک پوشه برای هر تب (dashboard، orders، marketview، generateorders، scenarios، team، monitoring، config، admin، logs)، `components/` رابط مشترک (layout، personalize، ui)، `stores/` ‏zustand، `i18n/` (en.json، fa.json)، `lib/` (کلاینت API، wsManager)']),
        row(['`tools/`', 'Go services and benchmark helpers'], ['`tools/`', 'سرویس‌های Go و ابزار بنچمارک']),
        row(['`docker/`', 'compose file, nginx.conf, monitoring/backup configs, host helper scripts'], ['`docker/`', 'فایل compose، nginx.conf، پیکربندی پایش/پشتیبان، اسکریپت‌های میزبان']),
        row(['`docs/`, `scripts/docs/`', 'Markdown guides, release notes (`docs/release-notes/`) and the generator of these Word/PDF books (single source: `scripts/docs/content.py` and `scripts/docs/guides/`)'],
            ['`docs/`، `scripts/docs/`', 'راهنماهای Markdown، یادداشت‌های انتشار (`docs/release-notes/`) و مولد همین کتاب‌های Word/PDF (منبع واحد: `scripts/docs/content.py` و `scripts/docs/guides/`)']),
        row(['`ci/`, `Jenkinsfile`, `.gitlab-ci.yml`, `Makefile`', 'Pipeline scripts and developer commands (`make help`)'], ['`ci/`، `Jenkinsfile`، `.gitlab-ci.yml`، `Makefile`', 'اسکریپت‌های خط لوله و دستورهای توسعه‌دهنده (`make help`)']),
        row(['Root scripts', '`make-release.sh`, `release-install.sh`, `INSTALL.sh`, `export-for-offline.sh`, `import-on-offline.sh`, `manage.sh` … kept at the root because they are packaged and installed as siblings of `docker/`'],
            ['اسکریپت‌های ریشه', '`make-release.sh`، `release-install.sh`، `INSTALL.sh`، `export-for-offline.sh`، `import-on-offline.sh`، `manage.sh` … در ریشه مانده‌اند چون بسته و در کنار `docker/` نصب می‌شوند']),
    ]))

    X.extend(_dec.dev_layout_note())
    a(h1('Run it locally', 'اجرا روی ماشین توسعه'))
    a(code('# infrastructure (Redis + PostgreSQL are enough for most work)\nredis-server --port 6379 --daemonize yes\n# backend\ncd backend/app && ENVIRONMENT=development python -m uvicorn main:app --port 8000\n# frontend (dev server proxies /api and /ws to the backend)\ncd frontend-src && npm ci && npx vite --port 5173\n# open http://127.0.0.1:5173/static/'))
    a(ul(['The first admin is created with `backend/scripts/reset_admin_password.py` or by the installer; there is no default password.',
          'Without a hub the app runs; sending orders needs a hub or `tools/mockhub`.',
          'Docker is not required for backend or frontend work; it is required to test compose, nginx and the installers for real.'],
         ['نخستین مدیر با `backend/scripts/reset_admin_password.py` یا نصب‌کننده ساخته می‌شود؛ گذرواژهٔ پیش‌فرض وجود ندارد.',
          'بدون هاب برنامه اجرا می‌شود؛ ارسال سفارش به هاب یا `tools/mockhub` نیاز دارد.',
          'برای کار روی بک‌اند یا فرانت‌اند Docker لازم نیست؛ برای آزمون واقعی compose، nginx و نصب‌کننده‌ها لازم است.']))
    a(h2('Trying the app without a hub or Oracle', 'اجرای برنامه بدون هاب یا Oracle'))
    a(ul(['`tools/fakehub/fakehub.py` is a stand-in exchange hub that speaks the MMTP wire format (connect, start, data, sync). Start it with `python3 tools/fakehub/fakehub.py` (options `--host`, `--sender-port 20010`, `--receiver-port 20020`, `--latency-ms`, `--variant`), save a hub configuration that points at it in the Configuration tab and connect: orders are accepted with ACC answers, so the Orders tab and scenario runs can be exercised end to end.',
          '`backend/app/fake_oracle.py` is a stand-in Oracle database. It is active ONLY when the environment variable `FAKE_ORACLE=1` is set for the backend; without it the real driver is used and nothing changes. It is an in-memory SQLite database seeded with instruments, brokers, accounts, positions and an order book that moves by itself, and it understands only the statement shapes this application sends (ROWNUM wrappers, ROWIDTOCHAR(ROWID), CHARTOROWID, NULLS LAST, SYS_CONTEXT ... FROM DUAL, the ALL_* dictionary views, USER). It is read-only.',
          'With the stand-in active, save any Database configuration with a non-loopback address (for example 192.0.2.10; the connection test refuses loopback and the stack\'s own hosts on purpose) and make it active: Market View (summary, order book, Charts), instrument and position search in Generate Orders, the table / column search and the "database value after order N" checks of Design Scenarios all work against it.',
          'Never set `FAKE_ORACLE` in a deployment.'],
         ['`tools/fakehub/fakehub.py` یک هاب بورس جایگزین است که قالب سیمی MMTP (اتصال، شروع، داده، همگام‌سازی) را می‌فهمد. با `python3 tools/fakehub/fakehub.py` اجرا کنید (گزینه‌ها: `--host`، `--sender-port 20010`، `--receiver-port 20020`، `--latency-ms`، `--variant`)، در تب Configuration یک پیکربندی هاب که به آن اشاره می‌کند ذخیره و وصل شوید: سفارش‌ها با پاسخ ACC پذیرفته می‌شوند و تب Orders و اجراهای سناریو از ابتدا تا انتها آزمایش‌پذیرند.',
          '`backend/app/fake_oracle.py` یک پایگاه داده Oracle جایگزین است. فقط وقتی فعال است که متغیر محیطی `FAKE_ORACLE=1` برای بک‌اند تنظیم شده باشد؛ بدون آن درایور واقعی استفاده می‌شود و چیزی تغییر نمی‌کند. یک SQLite درون‌حافظه‌ای است که با نمادها، کارگزارها، حساب‌ها، موقعیت‌ها و دفتر سفارشی که خودش حرکت می‌کند پر شده و فقط قالب‌های دستوری را می‌فهمد که همین برنامه می‌فرستد (پوشش ROWNUM، ‏ROWIDTOCHAR(ROWID)، ‏CHARTOROWID، ‏NULLS LAST، ‏SYS_CONTEXT ... FROM DUAL، نماهای ALL_* و USER). فقط‌خواندنی است.',
          'با فعال بودن جایگزین، هر پیکربندی پایگاه داده با آدرس غیر loopback (مثلاً 192.0.2.10؛ آزمون اتصال عمداً loopback و میزبان‌های خود پشته را رد می‌کند) ذخیره و فعال کنید: Market View (خلاصه، دفتر سفارش، Charts)، جست‌وجوی نماد و موقعیت در Generate Orders، جست‌وجوی جدول / ستون و بررسی «مقدار پایگاه داده بعد از سفارش N» در Design Scenarios روی آن کار می‌کنند.',
          '`FAKE_ORACLE` را هرگز در محیط استقرار تنظیم نکنید.']))
    a(note('Both stand-ins are test tools. They prove the application\'s own paths (wire format, SQL shapes, screens); they do not prove behaviour of a real exchange hub or a real Oracle.',
           'هر دو جایگزین ابزار آزمون‌اند. مسیرهای خود برنامه (قالب سیمی، قالب‌های SQL، صفحه‌ها) را ثابت می‌کنند؛ رفتار هاب واقعی بورس یا Oracle واقعی را ثابت نمی‌کنند.'))
    X.extend(_dec.dev_testkit())
    a(h2('Conventions that matter', 'قراردادهای مهم'))
    a(ul(['Every user-visible string goes through the i18n files (`en.json`, `fa.json`); the Persian brand name is «شبیه‌ساز بازار» with a zero-width non-joiner.',
          'Authorisation is decided on the server from the session; the UI only hides what a role cannot use. Role and session state live in Redis (`session:<token>`).',
          'Secrets never go in source: `.env` and `docker/secrets/` are generated on the server; `app_config` stores secrets Fernet-encrypted and masks them on read-back.',
          'Schema changes are SQL files in `backend/scripts/migrations`, applied by the updater before the new containers start.'],
         ['هر متن قابل‌مشاهده برای کاربر از فایل‌های i18n (`en.json`، `fa.json`) می‌گذرد؛ نام فارسی برند «شبیه‌ساز بازار» با نیم‌فاصله است.',
          'مجوزدهی روی سرور از روی نشست تصمیم‌گیری می‌شود؛ رابط فقط آنچه نقش نمی‌تواند استفاده کند را پنهان می‌کند. وضعیت نقش و نشست در Redis است (`session:<token>`).',
          'رازها هرگز در سورس نیستند: `.env` و `docker/secrets/` روی سرور تولید می‌شوند؛ `app_config` رازها را رمزنگاری‌شده با Fernet نگه می‌دارد و هنگام بازخوانی پنهان می‌کند.',
          'تغییر طرحواره فایل SQL در `backend/scripts/migrations` است که به‌روزرسانی‌کننده پیش از شروع کانتینرهای جدید اعمال می‌کند.']))

    X.extend(ch(98, 101))   # testing and quality
    a(h2('Checks that run in CI', 'بررسی‌هایی که در CI اجرا می‌شود'))
    a(ul(['Backend: `ruff check backend`, pytest with a throw-away Redis, `pip-audit` on `requirements.txt`.',
          'Frontend: `npm ci`, `tsc -b`, `vite build`, a contrast check, the Persian coverage check (`scripts/check-i18n.mjs`), `npm audit --omit=dev`.',
          'End to end: `ci/test-e2e.sh` runs the browser kit against the simulated stack (testkit/e2e).',
          'Infrastructure: shellcheck, hadolint, yamllint, `docker compose config`, `nginx -t` against the real config, `promtool check rules`, trivy filesystem scan.',
          'Shell suites in `tests/` simulate Docker to exercise the installers, exporters and backup tooling.'],
         ['بک‌اند: `ruff check backend`، pytest با Redis موقت، `pip-audit` روی `requirements.txt`.',
          'فرانت‌اند: `npm ci`، `tsc -b`، `vite build`، بررسی کنتراست، بررسی پوشش فارسی (`scripts/check-i18n.mjs`)، `npm audit --omit=dev`.',
          'سرتاسری: `ci/test-e2e.sh` کیت مرورگر را روی پشتهٔ شبیه‌سازی‌شده اجرا می‌کند (testkit/e2e).',
          'زیرساخت: shellcheck، hadolint، yamllint، `docker compose config`، ‏`nginx -t` روی پیکربندی واقعی، `promtool check rules`، پویش trivy روی فایل‌ها.',
          'مجموعه‌های shell در `tests/` داکر را شبیه‌سازی می‌کنند تا نصب‌کننده‌ها، صادرکننده‌ها و ابزار پشتیبان را بیازمایند.']))

    X.extend(build_side())
    X.extend(ch(86, 88))    # updates and rollback
    X.extend(ch(121, 126))  # review and benchmarks
    X.extend(ch(101, 103))  # limitations
    return X
