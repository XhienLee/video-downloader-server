import os

# Starlette's TestClient sends "Host: testserver"; the host guard only answers to localhost, IPs and this list.
os.environ.setdefault("STASHD_ALLOWED_HOSTS", "testserver")
