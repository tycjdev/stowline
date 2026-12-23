"""Container start-up: migrate the database, add the demo data if asked, then serve."""

import os
import subprocess
import sys


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "web"
    subprocess.run(["alembic", "upgrade", "head"], check=True)
    if cmd == "demo" or os.environ.get("STOWLINE_DEMO", "").lower() in ("1", "true", "yes"):
        subprocess.run([sys.executable, "-m", "stowline.demo"], check=True)
        if cmd == "demo":
            return
    os.execvp("uvicorn", ["uvicorn", "stowline.main:app", "--host", "0.0.0.0", "--port", "8080",
                          "--proxy-headers", "--forwarded-allow-ips", os.environ.get("STOWLINE_TRUSTED_PROXIES", "127.0.0.1"), "--workers", os.environ.get("STOWLINE_WORKERS", "2")])


if __name__ == "__main__":
    main()
