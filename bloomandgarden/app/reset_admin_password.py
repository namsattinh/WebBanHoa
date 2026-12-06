"""Reset the main Bloom & Garden admin password from the server console.

Run on the VM (the password is typed at a hidden prompt, never on the command line):

    sudo BLOOM_DB_PATH=/opt/bloomandgarden/data/store.db \
        /opt/bloomandgarden/venv/bin/python -m app.reset_admin_password

(from /opt/bloomandgarden). It writes data/admin_auth.json, which takes precedence over
ADMIN_PASSWORD in /etc/bloomandgarden.env, and keeps the file owned by the service user.
Products, orders, photos and other admin accounts are not touched.
"""
import getpass
import os
import sys


def main() -> int:
    os.environ.setdefault("BLOOM_DB_PATH", "/opt/bloomandgarden/data/store.db")
    os.environ.setdefault("BLOOM_UPLOAD_DIR", "/opt/bloomandgarden/uploads")
    from app.main import ADMIN_AUTH_PATH, write_main_admin_password

    username = os.getenv("ADMIN_USERNAME", "admin")
    print(f"Set a new password for the main admin account '{username}'.")
    first = getpass.getpass("New password: ")
    if not first or len(first) > 128:
        print("Password must be 1-128 characters. Nothing changed.")
        return 1
    if getpass.getpass("Repeat new password: ") != first:
        print("Passwords do not match. Nothing changed.")
        return 1
    write_main_admin_password(first)
    try:  # keep the file readable by the service user that owns the data folder
        st = os.stat(ADMIN_AUTH_PATH.parent)
        os.chown(ADMIN_AUTH_PATH, st.st_uid, st.st_gid)
    except OSError:
        pass
    print(f"Done. Sign in at /admin with username '{username}' and the new password.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
