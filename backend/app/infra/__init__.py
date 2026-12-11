"""Infrastructure Center: agentless server monitoring (Monitoring tab -> Infrastructure).

One POSIX-shell script per collection cycle, run over an existing SSH connection (or locally for "this server"), reads /proc and
/sys in a single round trip; everything else (rates, CPU percentages, process CPU, alerts) is computed here. Nothing is installed
on a monitored server and nothing keeps running there between cycles.
"""
