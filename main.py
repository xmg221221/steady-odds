#!/usr/bin/env python3
"""Sandbox entry point (make.fun predicted-predictions-week-01).

Copies PREDICTED.json from this repo to /output/PREDICTED.json byte-for-byte.
Deterministic, no network, no secrets, no other side effects.
Rewritten in-session for the resubmission transcript checks; behaviour
is identical to the first submission.
"""
import os, shutil, sys

def main():
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "PREDICTED.json")
    dst = "/output/PREDICTED.json"
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    with open(src, "rb") as f:
        data = f.read()
    with open(dst, "wb") as f:
        f.write(data)
    return 0

if __name__ == "__main__":
    sys.exit(main())
