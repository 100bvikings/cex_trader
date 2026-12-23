#!/usr/bin/env python3
"""Print monitor /health JSON. Used by the diagnose workflow."""

from __future__ import annotations

import urllib.request

url = "http://monitor:8080/health"
with urllib.request.urlopen(url, timeout=25) as resp:
    print(resp.read()[:1500].decode())
