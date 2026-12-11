# -*- coding: utf-8 -*-
from .lib import *


def server_side():
    """Chapter used by the installation guide: the single release package and what install.sh decides."""
    X = []; a = X.append
    a(h1('The single release package (Jenkins / GitLab output)', 'بستهٔ یکپارچهٔ انتشار (خروجی Jenkins / GitLab)'))
    a(p('The CI pipeline produces ONE file, `marketsim-release_<version>.tar.gz` (plus a `.sha256`). It is the only thing you carry to a server. On the server the same two commands are used in every situation; the script `install.sh` inside the package looks at the server, prints what it found and what it will do, and then does it.',
        'خط لولهٔ CI فقط یک فایل می‌سازد: `marketsim-release_<version>.tar.gz` (به‌همراه `.sha256`). همین تنها چیزی است که به سرور می‌برید. روی سرور در هر وضعیتی همان دو دستور به کار می‌رود؛ اسکریپت `install.sh` داخل بسته سرور را بررسی می‌کند، آنچه یافته و آنچه خواهد کرد را چاپ می‌کند و سپس انجام می‌دهد.'))
    a(code('sha256sum -c marketsim-release_<version>.tar.gz.sha256\ntar xzf marketsim-release_<version>.tar.gz && cd marketsim-release_<version>\n./install.sh --plan                       # only prints the plan, changes nothing\nsudo ./install.sh --dir /opt/marketsim --host <ip-or-dns>'))
    a(tbl(['What install.sh finds on the server', 'What it does'], ['آنچه install.sh روی سرور می‌یابد', 'کاری که انجام می‌دهد'], [
        row(['A: no Docker (raw Ubuntu 24.04)', 'Installs Docker Engine + Compose from the packages carried in the release, then performs a FIRST install (new secrets, certificate for `--host`, you create the first admin).'],
            ['الف: بدون Docker (Ubuntu 24.04 خام)', 'Docker Engine و Compose را از بسته‌های همراه انتشار نصب می‌کند و سپس نصب تازه انجام می‌دهد (رازهای جدید، گواهی برای `--host`، ساخت نخستین مدیر توسط شما).']),
        row(['B: Docker and Compose present, no Market Simulator', 'FIRST install: loads all images from the package, generates secrets, certificate, creates the admin interactively.'],
            ['ب: Docker و Compose هست ولی شبیه‌ساز بازار نه', 'نصب تازه: همهٔ ایمیج‌ها از بسته بارگذاری می‌شود، رازها و گواهی ساخته می‌شود، مدیر به‌صورت تعاملی ساخته می‌شود.']),
        row(['C: Market Simulator already installed', 'UPDATE: verified backup first, database migrations, only changed containers are recreated. `.env`, secrets, certificate and all data volumes are kept; `down -v` is never used.'],
            ['ج: شبیه‌ساز بازار از قبل نصب است', 'به‌روزرسانی: ابتدا پشتیبان راستی‌آزمایی‌شده، مهاجرت‌های پایگاه داده، فقط کانتینرهای تغییریافته دوباره ساخته می‌شوند. `.env`، رازها، گواهی و همهٔ حجم‌های داده حفظ می‌شود؛ `down -v` هرگز استفاده نمی‌شود.']),
        row(['Same version again', 'Asks before redeploying.'], ['همان نسخه دوباره', 'پیش از استقرار دوباره می‌پرسد.']),
        row(['Older version than the installed one', 'Refuses unless `--allow-downgrade`; use `./manage.sh rollback` instead (it restores the pre-update backup).'],
            ['نسخهٔ قدیمی‌تر از نسخهٔ نصب‌شده', 'رد می‌کند مگر با `--allow-downgrade`؛ به‌جای آن `./manage.sh rollback` را بزنید (پشتیبان پیش از به‌روزرسانی را بازیابی می‌کند).']),
        row(['Interrupted run', 'Safe to run again; it re-detects the state and continues.'], ['اجرای نیمه‌کاره', 'اجرای دوباره بی‌خطر است؛ وضعیت را دوباره تشخیص می‌دهد و ادامه می‌دهد.']),
        row(['Target is not Ubuntu 24.04 and has no Docker', 'Cannot install Docker from the package. Install Docker yourself (or use the native route), then run the same command: it becomes scenario B or C.'],
            ['مقصد Ubuntu 24.04 نیست و Docker ندارد', 'نمی‌تواند Docker را از بسته نصب کند. خودتان Docker را نصب کنید (یا مسیر بومی)، سپس همان دستور را بزنید: به سناریوی ب یا ج تبدیل می‌شود.']),
    ]))
    a(h2('Full or lite package', 'بستهٔ کامل یا سبک'))
    a(ul(['FULL (default): all application and third-party images plus the Docker packages for Ubuntu 24.04. Works for A, B and C, and also when a third-party image version changed. Large (several GB).',
          'LITE (`--lite` / Jenkins parameter PACKAGE=lite): application images and release files only. Small. For updates of servers that already have Docker and the third-party images.'],
         ['کامل (پیش‌فرض): همهٔ ایمیج‌های برنامه و شخص ثالث به‌علاوهٔ بسته‌های Docker برای Ubuntu 24.04. برای الف، ب و ج کار می‌کند و وقتی نسخهٔ ایمیج شخص ثالث عوض شده هم. حجیم (چند گیگابایت).',
          'سبک (`--lite` / پارامتر Jenkins برابر PACKAGE=lite): فقط ایمیج‌های برنامه و فایل‌های انتشار. کوچک. برای به‌روزرسانی سرورهایی که Docker و ایمیج‌های شخص ثالث را دارند.']))
    a(note('Not verified: the A and C branches of `install.sh` and `make-release.sh` itself were never run against a real Docker or Podman daemon in the development environment; scenario B was exercised with `--plan`, and the older importer/exporter scripts they call were exercised by the shell test suites against a simulated Docker daemon. Do the first real run on a test server.',
           'راستی‌آزمایی نشده: شاخه‌های الف و ج در `install.sh` و خود `make-release.sh` در محیط توسعه هرگز روی Docker یا Podman واقعی اجرا نشده‌اند؛ سناریوی ب با `--plan` اجرا شد و اسکریپت‌های قدیمی‌تر import و export که این‌ها صدا می‌زنند با مجموعه‌آزمون‌های shell روی Docker شبیه‌سازی‌شده آزموده شده‌اند. نخستین اجرای واقعی را روی یک سرور آزمایشی انجام دهید.'))
    return X


def build_side():
    """Chapter used by the developer guide: Git, GitLab, Jenkins on Oracle Linux 10 + Podman."""
    X = []; a = X.append
    a(h1('Build and release pipeline (GitLab + Jenkins)', 'خط لولهٔ ساخت و انتشار (GitLab + Jenkins)'))
    a(p('Source lives in GitLab. Jenkins (Oracle Linux 10, Podman instead of Docker) checks out a branch that you pick, tests it and runs `make-release.sh`, which writes one `build/marketsim-release_<version>.tar.gz`. The `Jenkinsfile` at the repository root defines this; `.gitlab-ci.yml` provides the same checks and the same package for runners that have Docker.',
        'سورس در GitLab است. Jenkins (Oracle Linux 10 و Podman به‌جای Docker) شاخه‌ای را که انتخاب می‌کنید می‌گیرد، آزمون می‌کند و `make-release.sh` را اجرا می‌کند که یک فایل `build/marketsim-release_<version>.tar.gz` می‌نویسد. `Jenkinsfile` در ریشهٔ مخزن این را تعریف می‌کند؛ `.gitlab-ci.yml` همان بررسی‌ها و همان بسته را برای رانرهای دارای Docker می‌دهد.'))
    a(tbl(['Jenkinsfile stage', 'What it does'], ['مرحلهٔ Jenkinsfile', 'کاری که می‌کند'], [
        row(['Environment', '`ci/env-report.sh`: prints OS, podman and compose provider versions, rootless setup, free disk, registry reachability. Attach this output when something fails.'],
            ['Environment', '`ci/env-report.sh`: نسخهٔ سیستم‌عامل، podman و ارائه‌دهندهٔ compose، تنظیم rootless، دیسک آزاد و دسترسی به رجیستری‌ها را چاپ می‌کند. هنگام خطا این خروجی را ضمیمه کنید.']),
        row(['Tests (parallel)', '`ci/test-backend.sh` (ruff, pytest with a throw-away Redis), `ci/test-frontend.sh` (tsc, lint, build), the shell suites in `tests/`. Skip with RUN_TESTS=false.'],
            ['Tests (موازی)', '`ci/test-backend.sh` (ruff و pytest با Redis موقت)، `ci/test-frontend.sh` (tsc، lint، build)، مجموعه‌های shell در `tests/`. با RUN_TESTS=false رد می‌شود.']),
        row(['Build release', '`./make-release.sh` with PACKAGE (full/lite), PREREQS_SOURCE (docker/ubuntu) and an optional VERSION. Default version: date-branch-commit-build.'],
            ['Build release', '`./make-release.sh` با PACKAGE (کامل/سبک)، PREREQS_SOURCE (docker/ubuntu) و VERSION اختیاری. نسخهٔ پیش‌فرض: تاریخ-شاخه-کامیت-شمارهٔ ساخت.']),
        row(['Verify package', '`ci/verify-release.sh`: checks the tarball layout, the checksum and that `install.sh --plan` runs.'],
            ['Verify package', '`ci/verify-release.sh`: چیدمان tarball، جمع کنترلی و اجرای `install.sh --plan` را بررسی می‌کند.']),
        row(['Archive', 'Stores the tar.gz and .sha256 as Jenkins artifacts (last 5 builds kept).'], ['Archive', 'tar.gz و .sha256 را به‌عنوان artifact ذخیره می‌کند (۵ ساخت آخر).']),
    ]))
    a(h2('Podman on Oracle Linux 10', 'Podman روی Oracle Linux 10'))
    a(p('`make-release.sh` detects that `docker` is missing (or is Podman) and puts a temporary `docker` shim on PATH for that run only; nothing is installed system-wide. The agent needs `podman` plus a compose provider (`dnf install podman podman-docker docker-compose`, or `podman-compose`), enough disk for the images (plan for 20 GB free), and network access to the registries below. The Docker packages for Ubuntu servers are built inside an Ubuntu container image (PREREQS_SOURCE=docker) or taken from Ubuntu mirrors (PREREQS_SOURCE=ubuntu).',
        '`make-release.sh` متوجه می‌شود `docker` نیست (یا Podman است) و فقط برای همان اجرا یک shim به نام `docker` در PATH می‌گذارد؛ چیزی در سطح سیستم نصب نمی‌شود. عامل ساخت به `podman` و یک ارائه‌دهندهٔ compose نیاز دارد (`dnf install podman podman-docker docker-compose` یا `podman-compose`)، دیسک کافی برای ایمیج‌ها (۲۰ گیگابایت آزاد در نظر بگیرید) و دسترسی شبکه به رجیستری‌های زیر. بسته‌های Docker برای سرورهای Ubuntu داخل یک ایمیج Ubuntu ساخته می‌شود (PREREQS_SOURCE=docker) یا از آینه‌های Ubuntu گرفته می‌شود (PREREQS_SOURCE=ubuntu).'))
    a(tbl(['Needed from the Jenkins side', 'Why'], ['آنچه از سمت Jenkins لازم است', 'چرا'], [
        row(['Output of `ci/env-report.sh` from the real agent', 'Shows OS, podman, compose provider, rootless setup, subuid/subgid, disk and reachability in one paste.'], ['خروجی `ci/env-report.sh` از عامل واقعی', 'سیستم‌عامل، podman، ارائه‌دهندهٔ compose، rootless، subuid/subgid، دیسک و دسترسی را یک‌جا نشان می‌دهد.']),
        row(['Reachability: docker.io, docker.redpanda.com, quay.io, gcr.io, download.docker.com, pypi.org, registry.npmjs.org', 'Images, Python and npm packages are pulled during the build. Behind a proxy, give the proxy URL and any corporate CA.'], ['دسترسی به: docker.io، docker.redpanda.com، quay.io، gcr.io، download.docker.com، pypi.org، registry.npmjs.org', 'ایمیج‌ها و بسته‌های Python و npm در زمان ساخت دریافت می‌شوند. پشت پراکسی، نشانی پراکسی و CA سازمانی را بدهید.']),
        row(['How Jenkins gets the branch (GitLab plugin, credentials id, URL) and the agent label', 'To set the branch selector and AGENT_LABEL correctly.'], ['Jenkins شاخه را چطور می‌گیرد (افزونهٔ GitLab، شناسهٔ credential، نشانی) و برچسب عامل', 'برای تنظیم درست انتخاب شاخه و AGENT_LABEL.']),
        row(['Free disk on the workspace and artifact retention policy', 'A FULL package is several GB.'], ['دیسک آزاد workspace و سیاست نگهداری artifact', 'بستهٔ کامل چند گیگابایت است.']),
    ]))
    a(note('Not verified: no Jenkins, Podman or Oracle Linux 10 machine was available while this was written. The pipeline files were syntax-checked and the scripts they call were run in a Docker-less sandbox, so expect to fix small environment details on the first real build.',
           'راستی‌آزمایی نشده: هنگام نوشتن این بخش هیچ ماشین Jenkins، Podman یا Oracle Linux 10 در دسترس نبود. فایل‌های خط لوله بررسی نحوی شدند و اسکریپت‌های صدا زده‌شده در محیط بدون Docker اجرا شدند؛ پس انتظار داشته باشید در نخستین ساخت واقعی جزئیات کوچک محیطی را اصلاح کنید.'))
    return X


def capacity():
    """Chapter shared by the installation and developer guides: how many backends, who decides, how many users."""
    X = []; a = X.append
    a(h1('Backend slots, sizing and capacity', 'اسلات‌های بک‌اند، اندازه‌گیری و ظرفیت'))
    a(p('Each `marketsim-backend-N` container is one "slot": one copy of the application with its own event loop. A user\'s hub (MMTP) sockets live inside one slot, so every request of that user must reach the same slot. At login the backend picks the least-loaded live slot and writes it into the session token (`<slot>.<user_id>.<random>`); nginx reads the slot from the token and routes without any lookup. Heartbeats in Redis (every 5 s, 15 s TTL) tell the placement which slots are alive. All slots share Redis and PostgreSQL. Adding users does not add containers; it spreads more users over the slots that exist.',
        'هر کانتینر `marketsim-backend-N` یک «اسلات» است: یک نسخه از برنامه با حلقهٔ رویداد خودش. سوکت‌های هاب (MMTP) هر کاربر داخل یک اسلات است، پس همهٔ درخواست‌های آن کاربر باید به همان اسلات برسد. هنگام ورود، بک‌اند کم‌بارترین اسلات زنده را برمی‌گزیند و در توکن نشست می‌نویسد (`<slot>.<user_id>.<random>`)؛ nginx اسلات را از توکن می‌خواند و بدون هیچ جستجویی مسیردهی می‌کند. ضربان‌ها در Redis (هر ۵ ثانیه، TTL ۱۵ ثانیه) به جایگذاری می‌گویند کدام اسلات‌ها زنده‌اند. همهٔ اسلات‌ها Redis و PostgreSQL را مشترک دارند. افزایش کاربر کانتینر اضافه نمی‌کند؛ کاربران بیشتر را روی اسلات‌های موجود پخش می‌کند.'))
    a(h2('Who decides the number', 'تعداد را چه کسی تعیین می‌کند'))
    a(ul(['Install and update size it for the server: `min(max(cores - 2, 4), (RAM - 6.8 GB) / 1.5 GB)`, limited to 2..32. Two cores and about 6.8 GB stay for PostgreSQL, Redis, Redpanda, nginx and monitoring; one slot needs about one core and 1.5 GB. The 4 is the shipped count: a small server is never reduced below it by CPU alone (RAM still limits).',
          'Policy in `docker/.env`: `SLOTS=auto` (default), `SLOTS=8` (pin a number) or `SLOTS=keep` (do not touch the shipped files).',
          'An update always applies the policy again; without that an update would put back the shipped 4. The line "backend slots: A -> B" is printed in the update output.',
          'After adding cores or RAM to a running server: `./manage.sh slots sync --apply` (slots that go away are drained first). `./manage.sh slots status` shows the count, the recommendation and the policy.',
          'The Monitoring tab (Live) shows slots running against slots that fit the server and turns amber when there is room for more.',
          'The live autoscaler (`./manage.sh slots autoscale --apply`) still exists but is off by default: the count is set once per server and changed when the hardware changes.'],
         ['نصب و به‌روزرسانی آن را برای سرور تنظیم می‌کنند: `min(max(cores - 2, 4), (RAM - 6.8 GB) / 1.5 GB)` در بازهٔ ۲ تا ۳۲. دو هسته و حدود ۶٫۸ گیگابایت برای PostgreSQL، Redis، Redpanda، nginx و پایش می‌ماند؛ هر اسلات حدود یک هسته و ۱٫۵ گیگابایت می‌خواهد. عدد ۴ همان تعداد ارسالی است: سرور کوچک فقط به‌خاطر CPU کمتر از آن نمی‌شود (حافظه همچنان محدود می‌کند).',
          'سیاست در `docker/.env`: ‏`SLOTS=auto` (پیش‌فرض)، ‏`SLOTS=8` (قفل یک عدد) یا `SLOTS=keep` (فایل‌های ارسالی را دست نزن).',
          'هر به‌روزرسانی سیاست را دوباره اعمال می‌کند؛ بدون آن به‌روزرسانی عدد ارسالی ۴ را برمی‌گرداند. خط «backend slots: A -> B» در خروجی به‌روزرسانی چاپ می‌شود.',
          'پس از افزودن هسته یا حافظه به سرور در حال اجرا: `./manage.sh slots sync --apply` (اسلات‌هایی که حذف می‌شوند ابتدا تخلیه می‌شوند). `./manage.sh slots status` تعداد، توصیه و سیاست را نشان می‌دهد.',
          'تب Monitoring (Live) اسلات‌های در حال اجرا را در برابر اسلات‌هایی که با سرور جور هستند نشان می‌دهد و اگر جا برای بیشتر باشد زرد می‌شود.',
          'خودکارمقیاس زنده (`./manage.sh slots autoscale --apply`) هنوز هست ولی به‌طور پیش‌فرض خاموش است: تعداد یک بار برای هر سرور تنظیم می‌شود و با تغییر سخت‌افزار عوض می‌شود.']))
    a(tbl(['Server', 'Slots (auto)', 'Limited by'], ['سرور', 'اسلات (خودکار)', 'محدودشده با'], [
        row(['2 cores, 8 GB', '2', 'RAM (and the 2-slot minimum)'], ['۲ هسته، ۸ گیگابایت', '۲', 'حافظه (و کمینهٔ ۲ اسلات)']),
        row(['4 cores, 16 GB', '4', 'the shipped count'], ['۴ هسته، ۱۶ گیگابایت', '۴', 'تعداد ارسالی']),
        row(['8 cores, 32 GB', '6', 'cores (cores - 2)'], ['۸ هسته، ۳۲ گیگابایت', '۶', 'هسته (هسته منهای ۲)']),
        row(['16 cores, 16 GB', '6', 'RAM'], ['۱۶ هسته، ۱۶ گیگابایت', '۶', 'حافظه']),
        row(['16 cores, 64 GB', '14', 'cores'], ['۱۶ هسته، ۶۴ گیگابایت', '۱۴', 'هسته']),
    ]))
    a(h2('How many users: an estimate for 8 cores and 32 GB', 'چند کاربر: برآورد برای ۸ هسته و ۳۲ گیگابایت'))
    a(p('This is an engineering estimate, NOT a measurement on such a server. Basis: six slots; the project\'s own autoscaler treats about six live hub sessions per slot as "busy"; a single slot measured about 520 database-backed requests per second in the 2-vCPU development sandbox; Redis holds sessions and order state in memory (capped at 6.4 GB). Treat the figures as the order of magnitude to plan with.',
        'این یک برآورد مهندسی است، نه اندازه‌گیری روی چنین سروری. مبنا: شش اسلات؛ خودکارمقیاس خود پروژه حدود شش نشست هاب زنده برای هر اسلات را «شلوغ» می‌داند؛ یک اسلات در سندباکس توسعهٔ ۲ vCPU حدود ۵۲۰ درخواست پایگاه‌داده‌ای در ثانیه اندازه گرفته شد؛ Redis نشست‌ها و وضعیت سفارش را در حافظه نگه می‌دارد (سقف ۶٫۴ گیگابایت). ارقام را به‌عنوان مرتبهٔ بزرگی برای برنامه‌ریزی بگیرید.'))
    a(tbl(['Kind of use', 'Estimated users at the same time'], ['نوع استفاده', 'تعداد کاربر هم‌زمان (برآورد)'], [
        row(['Heavy: each has a live hub session and sends or generates orders continuously', 'about 30 to 40 (about 5 to 6 per slot) comfortably; more starts to show as slower acknowledgements on the busiest slot'],
            ['سنگین: هرکدام نشست هاب زنده دارد و پیوسته سفارش می‌فرستد یا تولید می‌کند', 'حدود ۳۰ تا ۴۰ (حدود ۵ تا ۶ برای هر اسلات) به‌راحتی؛ بیشتر از آن به‌شکل تأخیر بیشتر تأییدیه روی شلوغ‌ترین اسلات دیده می‌شود']),
        row(['Mixed: mostly browsing, charts and setup, occasional sending', 'about 100 to 200 logged in'], ['ترکیبی: بیشتر مرور، نمودار و تنظیم، گاهی ارسال', 'حدود ۱۰۰ تا ۲۰۰ کاربر واردشده']),
        row(['Logged in but idle (a browser tab left open)', 'several hundred; a session costs little (Redis keys and a light WebSocket)'], ['واردشده ولی بیکار (تب باز رها شده)', 'چند صد؛ هر نشست هزینهٔ کمی دارد (کلیدهای Redis و یک WebSocket سبک)']),
    ]))
    a(ul(['The first limit you will probably meet is the exchange hub, the Oracle reference database or the generated order volume, not the web application: one user generating a million orders loads the Go workers and the hub far more than ten users clicking around.',
          'Users are not moved between slots after login, so an unlucky mix of heavy users on one slot can slow that slot while others idle. All slots running from the start (the point of sizing once) keeps this unlikely.',
          'To replace the estimate with a measurement on your server: run `tools/loadtest` against a test hub with your typical user profile, watch Monitoring (slot event-loop lag and acknowledgement p99), and stop when the lag of the busiest slot passes about 60 ms.'],
         ['نخستین محدودیتی که احتمالاً می‌بینید هاب بورس، پایگاه داده مرجع Oracle یا حجم سفارش تولیدی است نه برنامهٔ وب: یک کاربر که یک میلیون سفارش تولید می‌کند کارگرهای Go و هاب را بسیار بیشتر از ده کاربر که فقط کلیک می‌کنند درگیر می‌کند.',
          'کاربران بعد از ورود بین اسلات‌ها جابه‌جا نمی‌شوند، پس ترکیب بدشانسانهٔ کاربران سنگین روی یک اسلات می‌تواند آن را کند کند در حالی که بقیه بیکارند. روشن بودن همهٔ اسلات‌ها از ابتدا (هدف تنظیم یک‌باره) این را بعید می‌کند.',
          'برای جایگزین کردن برآورد با اندازه‌گیری روی سرور خودتان: `tools/loadtest` را با نمایهٔ کاربر معمول خود روی یک هاب آزمایشی اجرا کنید، Monitoring (تأخیر حلقهٔ رویداد اسلات و p99 تأییدیه) را ببینید و وقتی تأخیر شلوغ‌ترین اسلات از حدود ۶۰ میلی‌ثانیه گذشت بایستید.']))
    a(note('Not verified: nothing here was load-tested on a real 8-core server, and the install and update step was exercised with a simulated host and the shell test suites, not on a real Docker host.',
           'راستی‌آزمایی نشده: هیچ‌یک از این‌ها روی سرور واقعی ۸ هسته‌ای آزمون بار نشده و گام نصب و به‌روزرسانی با میزبان شبیه‌سازی‌شده و مجموعه‌آزمون‌های shell امتحان شده نه روی میزبان واقعی Docker.'))
    return X
