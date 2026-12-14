#!/usr/bin/env python3
"""Request and decode the campaign configuration of the "box project" landing kit.

The protocol was recovered by static analysis of the kit's app.js (never executed):
    GET <origin>/v1/api/?appid=<random>&functionId=<random>
    user-signature: <random 8-16 alnum>:<encoded>
        encoded = shift(base64url_nopad(utf8(XOR(plaintext, "box_project_secret_key_2025" + random))))
    response body: <random>:<encoded>   decoded with XOR key = pjkey + random
    plaintext = JSON {"project": <3 char id>, "pjkey": <4 random alnum>, "ts": <ms>}

One read-only GET, no form data, nothing stored server side by us.
Usage:
    python -I fetch_config.py <origin> <project_id> <variant_name> <user_agent> <accept_language> <out_dir>
"""
import base64
import json
import os
import random
import re
import string
import sys
import time
import urllib.error
import urllib.request

DEFAULT_KEY = "box_project_secret_key_2025"
ALNUM = string.ascii_letters + string.digits


def shift_encode(text):
    raw = text.encode("utf-8", "surrogatepass")
    b64 = base64.b64encode(raw).decode("ascii").replace("=", "").replace("+", "-").replace("/", "_")
    delta = (-1, -3, -7)
    return "".join(chr(ord(ch) + delta[i % 3]) for i, ch in enumerate(b64))


def shift_decode(text):
    delta = (1, 3, 7)
    b64 = "".join(chr(ord(ch) + delta[i % 3]) for i, ch in enumerate(text))
    b64 = b64.replace("-", "+").replace("_", "/")
    b64 += "=" * (-len(b64) % 4)
    return base64.b64decode(b64).decode("utf-8", "surrogatepass")


def xor(text, key):
    return "".join(chr(ord(ch) ^ ord(key[i % len(key)])) for i, ch in enumerate(text))


def encrypt(plain, key=DEFAULT_KEY):
    salt = "".join(random.choice(ALNUM) for _ in range(8 + int(9 * random.random())))
    return salt + ":" + shift_encode(xor(plain, key + salt))


def decrypt(cipher, key=DEFAULT_KEY):
    m = re.search(r"[:\-]", cipher)
    if not m:
        raise ValueError("no separator in ciphertext")
    salt, body = cipher[:m.start()], cipher[m.end():]
    return xor(shift_decode(body), key + salt)


def main():
    origin, project, variant, ua, lang, out_dir = sys.argv[1:7]
    os.makedirs(out_dir, exist_ok=True)
    pjkey = "".join(random.choice(ALNUM) for _ in range(4))
    payload = json.dumps({"project": project, "pjkey": pjkey, "ts": int(time.time() * 1000)}, separators=(",", ":"))
    signature = encrypt(payload)
    appid = "".join(random.choice(ALNUM) for _ in range(8 + int(13 * random.random())))
    fid = "".join(random.choice(ALNUM) for _ in range(18))
    url = "%s/v1/api/?appid=%s&functionId=%s" % (origin, appid, fid)
    headers = {
        "User-Agent": ua,
        "Accept": "*/*",
        "Accept-Language": lang,
        "Accept-Encoding": "identity",
        "Referer": origin + "/" + project,
        "user-signature": signature,
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }
    req = urllib.request.Request(url, headers=headers)
    status = None
    body = b""
    resp_headers = ""
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            status = resp.status
            resp_headers = str(resp.headers)
            body = resp.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        resp_headers = str(exc.headers)
        body = exc.read()
    except Exception as exc:  # network / TLS / timeout
        print("REQUEST FAILED: %r" % (exc,))
        sys.exit(2)
    base = os.path.join(out_dir, variant)
    with open(base + ".response-headers.txt", "w", encoding="utf-8", newline="\n") as fh:
        fh.write("GET %s\n%s\n" % (url, resp_headers))
    with open(base + ".response-body.raw", "wb") as fh:
        fh.write(body)
    print("HTTP %s  bytes=%d  project=%s pjkey=%s" % (status, len(body), project, pjkey))
    text = body.decode("utf-8", "replace").strip()
    if not text:
        print("EMPTY BODY")
        sys.exit(3)
    print("body starts with: %r" % text[:60])
    try:
        plain = decrypt(text, pjkey)
    except Exception as exc:
        print("DECODE FAILED: %r" % (exc,))
        sys.exit(4)
    with open(base + ".decoded.json", "w", encoding="utf-8", newline="\n") as fh:
        try:
            fh.write(json.dumps(json.loads(plain), ensure_ascii=False, indent=2) + "\n")
        except ValueError:
            fh.write(plain + "\n")
            print("DECODED BUT NOT JSON")
            sys.exit(5)
    print("DECODED OK -> %s.decoded.json (%d chars)" % (base, len(plain)))


if __name__ == "__main__":
    main()
