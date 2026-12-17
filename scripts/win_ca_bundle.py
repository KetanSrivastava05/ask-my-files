"""Write a CA bundle = certifi + the Windows certificate stores.

Antivirus / corporate proxies that inspect HTTPS add their root certificate to
Windows, but pip only trusts certifi's list.  Passing this bundle with --cert
keeps certificate verification on while trusting what Windows trusts.
"""
import ssl
import sys

out = sys.argv[1]
pems = []
try:
    import certifi
except ImportError:
    try:
        from pip._vendor import certifi
    except ImportError:
        certifi = None
if certifi:
    pems.append(open(certifi.where(), encoding="ascii", errors="ignore").read())
for store in ("ROOT", "CA"):
    for cert, enc, trust in ssl.enum_certificates(store):
        if enc == "x509_asn":
            pems.append(ssl.DER_cert_to_PEM_cert(cert))
open(out, "w", encoding="ascii").write("\n".join(pems))
