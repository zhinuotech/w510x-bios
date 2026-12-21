#!/usr/bin/env python3
"""Build the RSA public key from the BIOS FV key file (FFS a2d20ce3 raw
section: 0x18 header + 0x100 modulus, exponent 65537) and split the firmware
into signed body + trailing 0x100 signature. Writes PEM + parts for openssl."""
import hashlib, subprocess, sys, os

fw = open(sys.argv[1], 'rb').read()
key = open(sys.argv[2], 'rb').read()
outdir = sys.argv[3]
n = int.from_bytes(key[0x18:0x118], 'big')
e = int.from_bytes(key[0x118:0x11b], 'big') or 0x10001
print("key file hdr:", key[:0x18].hex(), " e field:", key[0x118:0x11e].hex(), "-> e =", e)

def der_len(l):
    if l < 0x80:
        return bytes([l])
    b = l.to_bytes((l.bit_length() + 7) // 8, 'big')
    return bytes([0x80 | len(b)]) + b

def der_int(x):
    b = x.to_bytes((x.bit_length() + 7) // 8 or 1, 'big')
    if b[0] & 0x80:
        b = b'\x00' + b
    return b'\x02' + der_len(len(b)) + b

def der_seq(*parts):
    body = b''.join(parts)
    return b'\x30' + der_len(len(body)) + body

rsa = der_seq(der_int(n), der_int(e))
alg = bytes.fromhex('300d06092a864886f70d0101010500')
spki = der_seq(alg, b'\x03' + der_len(len(rsa) + 1) + b'\x00' + rsa)
b64 = subprocess.run(['base64', '-w', '64'], input=spki, capture_output=True).stdout.decode()
open(os.path.join(outdir, 'pub.pem'), 'w').write("-----BEGIN PUBLIC KEY-----\n" + b64 + "-----END PUBLIC KEY-----\n")

body, sig = fw[:-0x100], fw[-0x100:]
open(os.path.join(outdir, 'signed_body.bin'), 'wb').write(body)
open(os.path.join(outdir, 'sig.bin'), 'wb').write(sig)
print("signed body len:", hex(len(body)), " sha256:", hashlib.sha256(body).hexdigest())
