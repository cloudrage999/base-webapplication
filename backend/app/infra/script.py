"""The scripts a collection cycle runs on a server: plain POSIX sh + /proc (+ awk / df / ls, present on every Linux since 2.6),
so the same text works on Ubuntu 24.04, CentOS 5 and busybox. Each section starts with a marker line "@@name"; a section that
cannot be read is simply empty (never an error that stops the cycle). Nothing here takes user input: the text is constant,
built from fixed pieces, so no command can be injected through it."""
from __future__ import annotations

from typing import Iterable

HEAD = "LC_ALL=C; export LC_ALL; PATH=/usr/sbin:/usr/bin:/sbin:/bin:$PATH; export PATH\n"

FAST = """echo @@t; date +%s
echo @@stat; cat /proc/stat 2>/dev/null
echo @@mem; cat /proc/meminfo 2>/dev/null
echo @@load; cat /proc/loadavg 2>/dev/null
echo @@up; cat /proc/uptime 2>/dev/null
echo @@net; cat /proc/net/dev 2>/dev/null
echo @@disk; cat /proc/diskstats 2>/dev/null
echo @@vm; grep -E '^(pswpin|pswpout|pgmajfault) ' /proc/vmstat 2>/dev/null
"""

# processes: one cat for every /proc/<pid>/stat, one ls for their owners (the uid of each /proc/<pid> directory)
PROCS = """echo @@pstat; cat /proc/[0-9]*/stat 2>/dev/null
echo @@powner; ls -ln /proc 2>/dev/null | awk '$NF ~ /^[0-9]+$/ {print $NF, $3}'
"""

SLOW = """echo @@mounts; cat /proc/mounts 2>/dev/null
echo @@df; df -P -k 2>/dev/null
echo @@dfi; df -P -i 2>/dev/null
echo @@tcp; awk 'NR>1 {print $4}' /proc/net/tcp /proc/net/tcp6 2>/dev/null | sort | uniq -c
echo @@listen; awk 'NR>1 && $4=="0A" {print $2}' /proc/net/tcp /proc/net/tcp6 2>/dev/null; awk 'NR>1 && $4=="07" {print "u" $2}' /proc/net/udp /proc/net/udp6 2>/dev/null
echo @@snmp; grep -E '^(Tcp|Udp):' /proc/net/snmp 2>/dev/null
echo @@psi; for f in cpu memory io; do [ -r /proc/pressure/$f ] && { printf '%s ' $f; head -n 1 /proc/pressure/$f; }; done
echo @@mhz; grep -i '^cpu MHz' /proc/cpuinfo 2>/dev/null | head -n 256
echo @@speed; for d in /sys/class/net/*; do [ -r $d/speed ] && printf '%s %s %s\\n' ${d##*/} "$(cat $d/speed 2>/dev/null)" "$(cat $d/operstate 2>/dev/null)"; done
echo @@addr; ip -o addr 2>/dev/null || ifconfig -a 2>/dev/null || { echo '#hostname'; hostname -I 2>/dev/null; }
echo @@temp; for z in /sys/class/thermal/thermal_zone*; do [ -r $z/temp ] && printf '%s %s\\n' "$(cat $z/type 2>/dev/null)" "$(cat $z/temp 2>/dev/null)"; done; for h in /sys/class/hwmon/hwmon*; do for t in $h/temp*_input; do [ -r $t ] && printf 'hw:%s %s\\n' "$(cat $h/name 2>/dev/null)" "$(cat $t 2>/dev/null)"; done; for f in $h/fan*_input; do [ -r $f ] && printf 'fan:%s %s\\n' "$(cat $h/name 2>/dev/null)" "$(cat $f 2>/dev/null)"; done; done 2>/dev/null
"""

INVENTORY = """echo @@host; hostname 2>/dev/null || cat /proc/sys/kernel/hostname
echo @@uname; uname -srmo 2>/dev/null || uname -a
echo @@osrel; cat /etc/os-release 2>/dev/null || cat /etc/redhat-release 2>/dev/null || cat /etc/debian_version 2>/dev/null || cat /etc/issue 2>/dev/null
echo @@cpuinfo; grep -E '^(model name|physical id|core id|processor|Hardware|cpu cores)' /proc/cpuinfo 2>/dev/null
echo @@clk; getconf CLK_TCK 2>/dev/null || echo 100
echo @@page; getconf PAGESIZE 2>/dev/null || getconf PAGE_SIZE 2>/dev/null || echo 4096
echo @@users; cut -d: -f1,3 /etc/passwd 2>/dev/null
echo @@init; if [ -d /run/systemd/system ]; then echo systemd; elif command -v initctl >/dev/null 2>&1 && initctl version 2>/dev/null | grep -q upstart; then echo upstart; else echo sysv; fi
echo @@tools; for c in systemctl service chkconfig ss netstat ip ps df awk sudo journalctl; do command -v $c >/dev/null 2>&1 && printf '%s ' $c; done; echo
echo @@ssh; ssh -V 2>&1 | head -n 1
echo @@virt; cat /sys/class/dmi/id/sys_vendor /sys/class/dmi/id/product_name 2>/dev/null; grep -qa -E 'docker|kubepods|lxc|containerd' /proc/1/cgroup 2>/dev/null && echo container; [ -f /.dockerenv ] && echo container
echo @@tz; date +%Z%z 2>/dev/null
echo @@boot; grep '^btime' /proc/stat 2>/dev/null
echo @@logs; for f in /var/log/syslog /var/log/messages /var/log/auth.log /var/log/secure /var/log/kern.log /var/log/dmesg /var/log/nginx/error.log /var/log/nginx/access.log /var/log/httpd/error_log /var/log/apache2/error.log /var/log/postgresql/*.log /var/log/mysql/error.log /var/log/cron /var/log/boot.log; do [ -r "$f" ] && echo "$f"; done 2>/dev/null
"""

SERVICES_SYSTEMD = """echo @@svc; systemctl list-units --type=service --all --no-legend --no-pager --plain 2>/dev/null
echo @@svcfile; systemctl list-unit-files --type=service --no-legend --no-pager 2>/dev/null
"""
SERVICES_SYSV = """echo @@sysv; for s in /etc/init.d/*; do [ -x "$s" ] || continue; n=${s##*/}; case $n in functions|halt|killall|single|rc*|README|skeleton) continue;; esac; "$s" status >/dev/null 2>&1; echo "$n $?"; done
echo @@chk; chkconfig --list 2>/dev/null
"""
FAILED_SYSTEMD = "echo @@failed; systemctl list-units --type=service --state=failed --no-legend --no-pager --plain 2>/dev/null | wc -l\n"


def build(sections: Iterable[str]) -> str:
    """The script for one cycle: HEAD plus the requested parts, in a fixed order."""
    parts = {"fast": FAST, "procs": PROCS, "slow": SLOW, "inventory": INVENTORY, "failed": FAILED_SYSTEMD}
    want = set(sections)
    return HEAD + "".join(parts[k] for k in ("inventory", "fast", "procs", "slow", "failed") if k in want)


def split(out: str) -> dict:
    """Script output -> {section: text}."""
    res, cur, buf = {}, None, []
    for line in out.splitlines():
        if line.startswith("@@") and " " not in line and len(line) < 24:
            if cur is not None:
                res[cur] = "\n".join(buf)
            cur, buf = line[2:], []
        elif cur is not None:
            buf.append(line)
    if cur is not None:
        res[cur] = "\n".join(buf)
    return res


# ---- on demand (one request, never in the collection cycle). Every argument is validated here: a pid is an int, a service name
# matches NAME_RE, a path is quoted and must already be on the server's allowed list (checked by the caller).
import re as _re
import shlex as _shlex

NAME_RE = _re.compile(r"^[A-Za-z0-9][A-Za-z0-9@._:+-]{0,127}$")
SIGNALS = ("TERM", "KILL", "HUP", "INT", "STOP", "CONT")
SERVICE_ACTIONS = ("start", "stop", "restart", "reload")
AS_ROOT = 'if [ "$(id -u)" = 0 ]; then {cmd}; else sudo -n {cmd}; fi 2>&1'


def _pid(pid: int) -> int:
    pid = int(pid)
    if not 1 <= pid <= 4194304:
        raise ValueError("bad pid")
    return pid


def proc_detail(pid: int) -> str:
    p = _pid(pid)
    return HEAD + f"""echo @@cmd; tr '\\000' ' ' < /proc/{p}/cmdline 2>/dev/null; echo
echo @@status; grep -E '^(Name|State|PPid|Uid|VmPeak|VmRSS|VmSwap|Threads|voluntary_ctxt_switches|nonvoluntary_ctxt_switches)' /proc/{p}/status 2>/dev/null
echo @@fds; ls /proc/{p}/fd 2>/dev/null | wc -l
echo @@cwd; readlink /proc/{p}/cwd 2>/dev/null
echo @@exe; readlink /proc/{p}/exe 2>/dev/null
echo @@io; cat /proc/{p}/io 2>/dev/null
echo @@limits; grep -E '^Max (open files|processes)' /proc/{p}/limits 2>/dev/null
echo @@children; cat /proc/{p}/task/*/children 2>/dev/null
"""


def signal(pid: int, sig: str) -> str:
    if sig not in SIGNALS:
        raise ValueError("bad signal")
    p = _pid(pid)
    return HEAD + "echo @@out; " + AS_ROOT.format(cmd=f"kill -{sig} {p}") + "\nrc=$?; echo @@rc; echo $rc\n"


def services(init: str) -> str:
    return HEAD + (SERVICES_SYSTEMD if init == "systemd" else SERVICES_SYSV)


def service_action(init: str, name: str, action: str) -> str:
    if action not in SERVICE_ACTIONS or not NAME_RE.match(name):
        raise ValueError("bad service action")
    q = _shlex.quote(name)
    cmd = f"systemctl {action} {q}" if init == "systemd" else f"service {q} {action}"
    return HEAD + "echo @@out; " + AS_ROOT.format(cmd=cmd) + "\nrc=$?; echo @@rc; echo $rc\n"


def service_status(init: str, name: str) -> str:
    if not NAME_RE.match(name):
        raise ValueError("bad service name")
    q = _shlex.quote(name)
    cmd = f"systemctl status --no-pager -n 30 {q}" if init == "systemd" else f"service {q} status"
    return HEAD + f"echo @@out; {cmd} 2>&1 | head -n 80\n"


def log_tail(source: str, lines: int) -> str:
    n = max(10, min(int(lines), 2000))
    if source == "journal":
        body = f"journalctl -n {n} --no-pager -o short-iso 2>&1"
    elif source == "dmesg":
        body = f"dmesg 2>&1 | tail -n {n}"
    else:
        if not source.startswith("/") or "\n" in source or "\x00" in source or len(source) > 255:
            raise ValueError("bad log path")
        body = f"tail -n {n} {_shlex.quote(source)} 2>&1"
    return HEAD + f"echo @@out; {body}\n"
