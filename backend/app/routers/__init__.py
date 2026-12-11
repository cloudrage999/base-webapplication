"""HTTP routers split out of main.py, one module per area. They reach runtime objects owned by main.py
through a late-bound proxy, so there is no import cycle and no behaviour change."""
